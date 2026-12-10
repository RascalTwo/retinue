"""The HTTP API: a thin adapter over the same library calls the CLI makes.

Needs the `ui` extra (fastapi, uvicorn). Nothing outside `steno ui` imports this, so
the daemon's stdlib-only path never loads it.

Every route declares the CLI subcommand it mirrors as `openapi_extra={"x-cli": ...}`.
That one declaration is the parity mapping: tests/test_api.py checks it against the
CLI's parser, `ui-gaps.txt` and `cli-only.txt`, and it ships in the OpenAPI document.
"""

import threading
import time
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import (FORMATS, REPO, actions, browse, catalog, clips, report, review, speakers, state,
               sweeper, voices)


class Failure(BaseModel):
    path: str
    error: str


class Processing(BaseModel):
    path: str
    since: float


class Pace(BaseModel):
    seconds_per_file: float
    files: int


class Power(BaseModel):
    """`charging` and `percent` are None where there is no battery to ask."""
    battery: bool
    charging: bool | None
    percent: int | None


StageName = Literal["transcribe", "embed-transcript", "embed-frames", "speaker-diarization"]
Gear = Literal["off", "normal", "turbo"]


class Stage(BaseModel):
    """`enabled` is false where config leaves the stage out ("recall", "diarizen")."""
    stage: StageName
    gear: Gear
    enabled: bool


class GearSet(BaseModel):
    stage: StageName
    gear: Gear


class Status(BaseModel):
    machine: str
    records: int
    absent: int
    queued: int
    next: list[str]
    processing: Processing | None
    pace: Pace | None
    waiting: int
    max_attempts: int
    failed: list[Failure]
    stages: list[Stage]
    on_battery: bool
    power: Power
    last_sweep: float | None
    sync: str


class ProgressRow(BaseModel):
    machine: str
    done: int
    queued: int
    live: bool
    as_of: str | None


class Recent(BaseModel):
    recorded_at: float
    media: str
    record: str


class Absent(BaseModel):
    record: str
    chars: int


class Holder(BaseModel):
    record: str
    media: str | None


class Duplicate(BaseModel):
    sha256: str
    pending_move: bool
    records: list[Holder]


class Event(BaseModel):
    date: str
    machine: str
    subject: str


class Speaker(BaseModel):
    """A segment's speaker, as docs/DESIGN.md#speaker-provenance stores it: always a
    person's decision. `verdict` instead of a name: several people, not a person, or a person
    nobody could name (`unknown`)."""
    name: str | None
    source: Literal["human"]
    score: float | None
    verdict: Literal["several", "reject", "unknown"] | None = Field(default=None,
                                                         exclude_if=lambda v: v is None)


class RecordCapture(BaseModel):
    """What the call-audio track and the screen carried: capture.assess, as the sweep stored
    it on the record. Informational: the user switches those OBS sources off on purpose. The
    fractions are how much was silent or black; None when not measured."""
    remote: Literal["silent", "partial", "ok", "absent-track"]
    video: Literal["black", "partial", "ok", "none"]
    checked: str
    remote_silent: float | None
    video_black: float | None


class Recording(BaseModel):
    """A record in the catalog listing: any machine's. `capture` is None for a record
    swept before steno measured it."""
    record: str
    machine: str
    name: str
    media_path: str
    recorded: str | None
    media: str | None
    language: str | None
    duration: float | None
    segments: int
    chars: int
    speakers: bool
    capture: RecordCapture | None


class Recordings(BaseModel):
    total: int
    offset: int
    machines: list[str]
    records: list[Recording]


class SegmentHit(BaseModel):
    index: int
    start: float
    end: float
    text: str
    marks: list[tuple[int, int]]


class SearchResult(Recording):
    hits: int
    matches: list[SegmentHit]


class SearchResults(BaseModel):
    query: str
    total: int
    offset: int
    results: list[SearchResult]


class Suggestion(BaseModel):
    """The voice library's guess for a voice group: pre-filled in review, never a label."""
    name: str
    score: float
    margin: float | None


class Line(BaseModel):
    index: int
    start: float
    end: float
    text: str
    speaker: Speaker | None
    probable: str | None = None   # the voice library's or the screen's guess, shown marked; never a label


class Transcript(Recording):
    lines: list[Line]


# A person's name, or a segment's number or `<record>#<index>` id: generous, but bounded.
NAME_MAX = 200
ITEM_MAX = 2000


class ReviewDecision(BaseModel):
    action: Literal["confirm", "rename", "several", "reject", "unknown"]
    name: str | None


class ReviewSegment(BaseModel):
    """A segment as review sees it; `id` is `<record>#<index>`."""
    id: str
    record: str
    index: int
    start: float
    end: float
    text: str
    speaker: Speaker | None
    suggestion: Suggestion | None = Field(default=None, exclude_if=lambda v: v is None)
    media_path: str | None
    track: Literal["remote", "mix"]


class ReviewClip(BaseModel):
    index: int
    start: float
    end: float
    text: str


class OnScreen(BaseModel):
    """The call's highlighted tile in `agree` of the `frames` taken at a voice's clips
    (voices.screen_hints): a hint for a voice the library could not name."""
    name: str
    frames: int
    agree: int


class ReviewItem(ReviewSegment):
    """A voices review (docs/SPEAKERS.md#review) has `group` items, one per voice with the
    clips to hear, and `crosstalk` and `split` items, one line each; `group` names the
    voice. `picked`: a line a human chose on the Transcript screen."""
    n: int
    kind: Literal["picked", "group", "crosstalk", "split"]
    decision: ReviewDecision | None
    group: str | None = Field(default=None, exclude_if=lambda v: v is None)
    clips: list[ReviewClip] | None = Field(default=None, exclude_if=lambda v: v is None)
    seconds: float | None = Field(default=None, exclude_if=lambda v: v is None)
    on_screen: OnScreen | None = Field(default=None, exclude_if=lambda v: v is None)
    lines: list[int] | None = Field(default=None, exclude_if=lambda v: v is None)


class LiveSuggestion(Suggestion):
    """The best guess, however weak. `source`: matched against the voice library, or against
    voices named earlier in this review session (not saved yet). `confident`: clears the
    floor that lets a yes take it in one key; otherwise it is only the closest match."""
    source: Literal["library", "session"]
    confident: bool


class NotHereAsk(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    here: bool = False             # true takes it back


class ResetAsk(BaseModel):
    record: str = Field(max_length=4096)


class ResetDone(BaseModel):
    commit: str | None
    labels: int
    voiceprints: int


class VoiceRecord(BaseModel):
    """A recording with voice groups, and what a review session on it would still ask about:
    `open_groups` voices and `open_lines` overlapping lines."""
    record: str
    groups: int
    open_groups: int
    open_lines: int
    minutes: int


class ReviewStatus(BaseModel):
    """`not_here`: people the reviewer said are not in this recording; never suggested."""
    open: bool
    path: str
    started: str | None
    items: list[ReviewItem]
    counts: dict[str, int]
    not_here: list[str] = []


LIMIT_MAX = 1000       # rows or queue items one request may ask for
PATH_MAX_REVIEW = 4096


class ReviewStart(BaseModel):
    """The recording whose voice groups to review (relative to records/)."""
    record: str = Field(max_length=PATH_MAX_REVIEW)


class ReviewAction(BaseModel):
    """`item`: a number or id from the session, or any segment's `<record>#<index>`,
    which joins the session (and opens one if none is)."""
    item: str = Field(max_length=ITEM_MAX)
    action: Literal["confirm", "rename", "several", "reject", "unknown"]
    name: str | None = Field(default=None, max_length=NAME_MAX)
    new: bool = False               # a name steno has never seen: a new person


class NotEnrolled(BaseModel):
    item: str
    name: str
    reason: str


class ReviewCommit(BaseModel):
    commit: str | None
    message: str
    counts: dict[str, int]
    voiceprints: int
    not_enrolled: list[NotEnrolled]
    stale: list[str]
    changed_records: list[str]


# --- housekeeping: the Catalog screen, a recording's actions, People ---------------------

PATH_MAX = 4096


def _one_line(text):
    """A line of a sentinel or list file must stay one line when the file is read back:
    str.splitlines breaks on far more than \\n (U+2028, \\x85, \\x0c, \\x1c...)."""
    if text.splitlines() != [text]:
        raise ValueError("must be one line")
    return text


def _pattern(text):
    """An ignore pattern as it will be stored: stripped, one line, not a comment."""
    text = _one_line(text).strip()
    if text.startswith("#"):
        raise ValueError("a line starting # is a comment, not a pattern")
    return text


OneLine = Annotated[str, Field(min_length=1, max_length=PATH_MAX), AfterValidator(_one_line)]


class LedgerFailure(BaseModel):
    """`set_aside`: failed MAX_ATTEMPTS times, so no sweep tries it until a retry."""
    path: str
    error: str
    count: int
    at: float | None
    set_aside: bool


class Waiting(BaseModel):
    """A file still being written (or crashed mid-write): no duration yet."""
    path: str
    size: int | None
    grew_at: float | None


class Ledger(BaseModel):
    """`retry`: what a pending retry asks for, null if none, [] for every failure."""
    failed: list[LedgerFailure]
    waiting: list[Waiting]
    retry: list[str] | None


class RetryAsk(BaseModel):
    """`paths`: just these failures; omitted, all of them."""
    paths: list[OneLine] | None = Field(default=None, max_length=LIMIT_MAX)


class Retried(BaseModel):
    requeued: int
    retry: list[str] | None


class Priority(BaseModel):
    path: str
    present: bool


class PriorityAdd(BaseModel):
    paths: list[OneLine] = Field(min_length=1, max_length=100)


class Ignores(BaseModel):
    """`builtin`: ignored on every machine whatever the files say (macOS's `._*`)."""
    patterns: list[str]
    config: list[str]
    builtin: list[str]
    shas: list[str]


class IgnoreAdd(BaseModel):
    """A glob over the POSIX form of a path, stored stripped: one line, not a comment."""
    pattern: Annotated[str, Field(min_length=1, max_length=PATH_MAX), AfterValidator(_pattern)]


class IgnoreShaAdd(BaseModel):
    sha: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


class Ignored(BaseModel):
    pattern: str
    added: bool


class RecordRef(BaseModel):
    """A record, relative to records/ (as the listings give it) or absolute."""
    record: str = Field(max_length=PATH_MAX)


class RecordActions(BaseModel):
    """What may be done to a record from here. `why_not` says why not, when `mine` is false:
    only the machine a record belongs to may change it or reach its media."""
    record: str
    machine: str
    this_machine: str
    mine: bool
    why_not: str | None
    media_path: str | None
    media_name: str
    media_exists: bool
    size: int | None
    voice_pass: bool


class Dropped(BaseModel):
    record: str


class DeleteMedia(RecordRef):
    """`confirm` must be the media file's exact name: the typed confirmation."""
    confirm: str = Field(max_length=PATH_MAX)


class Deleted(BaseModel):
    """`trash`: where the file went (macOS: the user's Trash); null when deleted for good."""
    path: str
    bytes: int
    trash: str | None


class VoicesAsk(RecordRef):
    force: bool = False


class RenameAsk(BaseModel):
    old: str = Field(min_length=1, max_length=NAME_MAX)
    new: str = Field(min_length=1, max_length=NAME_MAX)
    new_person: bool = False
    dry_run: bool = False


class Renamed(BaseModel):
    old: str
    new: str
    records: int
    segments: int
    profiles: int
    dry_run: bool
    commit: str | None


class Person(BaseModel):
    """`machines`: voiceprints in each machine's own file for them."""
    name: str
    aliases: list[str]
    voiceprints: int
    machines: dict[str, int]


class People(BaseModel):
    this_machine: str
    people: list[Person]


class Score(BaseModel):
    """One person's row of `voices.scorecard`: their named lines, each guessed from the
    library without its own recording. right/unnamed/misnamed mean nothing until
    `testable` (2+ recordings)."""
    name: str
    recordings: int
    lines: int
    right: int
    unnamed: int
    misnamed: int
    wrongly_theirs: int
    testable: bool


class VoicesResult(BaseModel):
    record: str
    groups: int
    suggested: list[str]
    alone: int
    commit: str | None


class DeferredResult(BaseModel):
    commit: str | None
    message: str
    voiceprints: int
    not_enrolled: list[NotEnrolled]


class Job(BaseModel):
    """A long job, run off the request (see Jobs). `result` is the kind's own: voices ->
    VoicesResult, enrol-deferred -> DeferredResult."""
    id: int
    kind: Literal["voices", "enrol-deferred"]
    record: str | None
    state: Literal["running", "done", "failed"]
    started: float
    finished: float | None
    result: VoicesResult | DeferredResult | None
    error: str | None


# A refused action's HTTP status, by Refused.code.
REFUSED_HTTP = {"no-such-record": 404, "other-machine": 409, "media-absent": 409,
                "not-confirmed": 400, "already-grouped": 409, "invalid": 400,
                "no-such-file": 404, "busy": 409, "outside-roots": 409, "wedged": 409,
                "ambiguous": 409, "changed": 409}


class Jobs:
    """One long job at a time, on a thread; its last state kept for the page to poll.

    Why a thread: a voice pass runs DiariZen for minutes (12 for an hour on the Mac's GPU),
    and deferred enrolment may fetch audio from the other machine. No request should hold
    a connection that long, and a page reload must not lose track of it. One at a time
    because each loads a model and reads media flat out. A server restart forgets the job; its commit, if it got that
    far, is in git either way."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current: dict | None = None
        self.count = 0

    def start(self, kind, record, work):
        with self.lock:
            if self.current and self.current["state"] == "running":
                raise actions.Refused("busy", f"a {self.current['kind']} job is running")
            self.count += 1
            job = {"id": self.count, "kind": kind, "record": record, "state": "running",
                   "started": time.time(), "finished": None, "result": None, "error": None}
            self.current = job

        def run():
            try:
                result, state, error = work(), "done", None
            except actions.Refused as no:
                result, state, error = None, "failed", str(no)
            except ImportError as exc:
                result, state, error = None, "failed", (
                    f"needs the speakers extra ({exc}): uv sync --extra speakers")
            except BaseException as exc:       # SystemExit too: a missing model exits
                result, state, error = None, "failed", f"{type(exc).__name__}: {exc}"
            with self.lock:
                job.update(result=result, state=state, error=error, finished=time.time())

        threading.Thread(target=run, name=f"steno-{kind}", daemon=True).start()
        return dict(job)

    def get(self):
        with self.lock:
            return dict(self.current) if self.current else None

    def idle(self, record):
        """Refused busy while a job works on `record`: it would write back the copy it read
        over whatever a drop, delete, forget or ignore did meanwhile."""
        job = self.get()
        if job and job["state"] == "running" and job["record"] == record:
            raise actions.Refused("busy", f"a {job['kind']} job is running on this "
                                          "recording: wait for it to finish")


REVIEW_HTTP = {"no-session": 404, "unknown-item": 404, "session-open": 409, "invalid": 400,
               "commit-failed": 500}

# YYYY-MM-DD, the only form since/until are compared in.
DAY = r"^\d{4}-\d{2}-\d{2}$"
SEARCH_MAX, SEARCH_TERMS = 500, 20
SAFE = ("GET", "HEAD")


def _refused(request):
    """Why a request is refused as cross-site, or None.

    Any web page can make the browser send a request here, so writes need proof they
    came from the page steno ui served: Sec-Fetch-Site same-origin (or none: typed by
    the user), and any Origin equal to this server's own; and the X-Steno header, which a
    cross-origin page cannot add without a CORS preflight this server never grants. A
    request with neither Origin nor Sec-Fetch-Site is not from a browser (curl, tests),
    so it cannot be forged by a page. Clips are GETs, but an <audio src> on any page
    would fetch one, so they refuse a cross-site fetch or a foreign Origin too.
    """
    site = request.headers.get("sec-fetch-site")
    if site not in (None, "same-origin", "none"):
        return f"Sec-Fetch-Site: {site}"
    origin = request.headers.get("origin")
    # whenever sent, whatever Sec-Fetch-Site claims; before the SAFE pass, so it covers
    # clips too (older browsers send Origin only)
    if origin not in (None, f"http://{request.headers.get('host')}"):
        return f"Origin: {origin}"
    if request.method in SAFE:
        return None
    if request.headers.get("x-steno") != "1":
        return "no X-Steno header"
    return None


def create_app(repo=REPO, allowed_hosts=("127.0.0.1", "localhost"), extractor=None):
    """The API over the catalog at `repo` (the code dir; data via STENO_DATA, as the CLI).

    Only localhost Host headers are served: bound to 127.0.0.1 is not enough on its
    own, because DNS rebinding lets any web page talk to a local port by name.
    `extractor` makes the speaker jobs' embedding extractor (default: the real model);
    the tests pass a fake.
    """
    repo = Path(repo)
    app = FastAPI(title="steno", summary="The steno catalog over HTTP, localhost only")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        if request.method not in SAFE or request.url.path in ("/api/clip", "/api/clip/video"):
            why = _refused(request)
            if why:
                return JSONResponse({"detail": {"reason": "cross-site", "message": why}},
                                    status_code=403)
        return await call_next(request)

    @app.get("/api/status", openapi_extra={"x-cli": "status"})
    def get_status() -> Status:
        return Status.model_validate(report.status(repo))

    @app.get("/api/progress", openapi_extra={"x-cli": "progress"})
    def get_progress() -> list[ProgressRow]:
        """Read-only: unlike the CLI, never publishes or commits."""
        return [ProgressRow.model_validate(r) for r in report.progress(repo, publish=False)]

    @app.get("/api/recent", openapi_extra={"x-cli": "recent"})
    def get_recent(limit: int = Query(10, ge=1, le=LIMIT_MAX)) -> list[Recent]:
        return [Recent.model_validate(r) for r in report.recent(repo, limit=limit)]

    @app.get("/api/absent", openapi_extra={"x-cli": "absent"})
    def get_absent() -> list[Absent]:
        return [Absent.model_validate(r) for r in report.absent(repo)]

    @app.get("/api/duplicates", openapi_extra={"x-cli": "duplicates"})
    def get_duplicates() -> list[Duplicate]:
        return [Duplicate.model_validate(r) for r in report.duplicates(repo)]

    @app.get("/api/log", openapi_extra={"x-cli": "log"})
    def get_log(limit: int = Query(25, ge=1, le=LIMIT_MAX)) -> list[Event]:
        return [Event.model_validate(e) for e in report.events(repo, limit=limit)]

    @app.get("/api/recordings", openapi_extra={"x-cli": "recordings"})
    def get_recordings(machine: str | None = None,
                       since: str | None = Query(None, pattern=DAY),
                       until: str | None = Query(None, pattern=DAY),
                       status: Literal[browse.STATUSES] | None = None,  # type: ignore[valid-type]
                       limit: int = Query(50, ge=1, le=500),
                       offset: int = Query(0, ge=0)) -> Recordings:
        """Every machine's records, newest recording first; since/until are inclusive
        YYYY-MM-DD days of the recording, read from its file name."""
        return Recordings.model_validate(
            browse.recordings(repo, machine, since, until, status, limit, offset))

    @app.get("/api/search", openapi_extra={"x-cli": "search"})
    def get_search(q: str = Query(max_length=SEARCH_MAX), machine: str | None = None,
                   limit: int = Query(20, ge=1, le=200),
                   offset: int = Query(0, ge=0)) -> SearchResults:
        """Segments holding every word of `q` (each a word prefix, at most 20 words),
        grouped by record."""
        if len(browse.query_terms(q)) > SEARCH_TERMS:
            raise HTTPException(422, {"reason": "too-many-terms",
                                      "message": f"at most {SEARCH_TERMS} words"})
        return SearchResults.model_validate(browse.search(repo, q, machine, limit, offset))

    @app.get("/api/transcript", openapi_extra={"x-cli": "transcript"},
             responses={404: {"description": "detail.status: no-such-record"}})
    def get_transcript(record: str) -> Transcript:
        """One record's segments with speaker provenance. `record` as for /api/clip."""
        found = browse.transcript(repo, record)
        if found is None:
            raise HTTPException(404, {"status": "no-such-record"})
        return Transcript.model_validate(found)

    @app.get("/api/render", response_class=PlainTextResponse, openapi_extra={"x-cli": "render"},
             responses={404: {"description": "no transcript: detail.status says why "
                                             "(queued, not-watched, set-aside, no-such-record)"}})
    def get_render(record: str,
                   format: Literal[tuple(sorted(FORMATS))] = "txt"):  # type: ignore[valid-type]
        """A record in a derived format. `record` is a media path, an absolute record
        path, or a record path relative to records/ (as absent/duplicates return)."""
        target = Path(record)
        if "\x00" in record:            # no path holds one; the OS raises rather than say so
            raise HTTPException(404, {"status": "no-such-record"})
        if target.suffix == ".json":
            # The CLI renders any .json it is handed; over HTTP, only records.
            target = clips.find_record(repo, target)
            if target is None:
                raise HTTPException(404, {"status": "no-such-record"})
        found, text = report.render(repo, target, format)
        if text is None:
            raise HTTPException(404, {"status": found})
        return text

    @app.get("/api/clip", response_class=Response, openapi_extra={"x-cli": "clip"},
             responses={200: {"content": {"audio/wav": {}},
                              "description": "16 kHz mono WAV; X-Steno-Track says which "
                                             "track it is (mix when the one asked for "
                                             "does not exist)"},
                        404: {"description": "detail.reason: no-such-record, media-absent"},
                        503: {"description": "detail.reason: peer-unreachable, "
                                             "no-peer-host, ffmpeg-missing"}})
    def get_clip(record: str, start: float, end: float,
                 track: Literal["mix", "remote", "mic"] = "mix", even: bool = False):
        """Audio of a record (or catalogued media path) from `start` to `end` seconds,
        cut where the media lives: here, or on the peer over ssh. `even` evens out its
        loudness, near and far voices alike."""
        try:
            data, used = clips.clip(repo, record, start, end, track, even=even)
        except ValueError as bad:
            raise HTTPException(422, {"reason": "bad-range", "message": str(bad)}) from None
        except clips.ClipError as failed:
            raise HTTPException(failed.http_status,
                                {"reason": failed.reason, "message": str(failed)}) from None
        return Response(data, media_type="audio/wav", headers={"X-Steno-Track": used})

    @app.get("/api/clip/video", response_class=Response, openapi_extra={"x-cli": "clip"},
             responses={200: {"content": {"video/mp4": {}},
                              "description": "MP4, 540 lines, with the all-track mix"},
                        404: {"description": "detail.reason: no-such-record, media-absent, "
                                             "no-video"},
                        503: {"description": "detail.reason: peer-unreachable, "
                                             "no-peer-host, ffmpeg-missing"}})
    def get_clip_video(record: str, start: float, end: float, even: bool = False):
        """Video of a record from `start` to `end` seconds, cut where the media lives; `even`
        evens out its sound."""
        try:
            data = clips.video(repo, record, start, end, even=even)
        except ValueError as bad:
            raise HTTPException(422, {"reason": "bad-range", "message": str(bad)}) from None
        except clips.ClipError as failed:
            raise HTTPException(failed.http_status,
                                {"reason": failed.reason, "message": str(failed)}) from None
        return Response(data, media_type="video/mp4")

    @app.get("/api/gears", openapi_extra={"x-cli": "gear"})
    def get_gears() -> list[Stage]:
        return [Stage.model_validate(s) for s in report.stages(repo)]

    @app.put("/api/gears", openapi_extra={"x-cli": "gear"})
    def put_gear(body: GearSet) -> list[Stage]:
        """One stage's gear on this machine; there is no all-stages switch, on purpose."""
        state.set_gear(body.stage, body.gear, repo)
        return [Stage.model_validate(s) for s in report.stages(repo)]

    def reviewing(fn, *args):
        try:
            return fn(repo, *args)
        except review.ReviewError as exc:
            raise HTTPException(REVIEW_HTTP[exc.code], {"code": exc.code,
                                                        "message": str(exc)}) from None

    @app.get("/api/review", openapi_extra={"x-cli": "review"})
    def get_review() -> ReviewStatus:
        return ReviewStatus.model_validate(reviewing(review.status))

    @app.post("/api/review", openapi_extra={"x-cli": "review"})
    def start_review(body: ReviewStart) -> ReviewStatus:
        return ReviewStatus.model_validate(reviewing(review.start, body.record))

    @app.get("/api/review/voices", openapi_extra={"x-cli": "review"})
    def review_voices() -> list[VoiceRecord]:
        """Recordings with voice groups, newest first: what a voices review can start on."""
        return [VoiceRecord.model_validate(r) for r in reviewing(review.voice_records)]

    @app.post("/api/review/actions", openapi_extra={"x-cli": "review"})
    def review_action(body: ReviewAction) -> ReviewStatus:
        return ReviewStatus.model_validate(
            reviewing(review.act, body.item, body.action, body.name, body.new))

    voiceprints: dict = {}         # (record, start, end) -> voiceprint, for live suggestions
    suggesting = threading.Lock()  # one model, one caller at a time

    @app.get("/api/review/suggest", openapi_extra={"x-cli": "review"})
    def review_suggest(item: str = Query(max_length=ITEM_MAX)) -> LiveSuggestion | None:
        """Who the item sounds like now, from the library and the voices named so far in
        this session, however weak (`confident` says); null when there is nobody to compare. Embeds a few clips: under a second
        once the model is loaded."""
        with suggesting:
            found = reviewing(review.suggest, item, extractor or speakers.extractor, voiceprints)
        return LiveSuggestion.model_validate(found) if found else None

    @app.get("/api/review/placeholder", openapi_extra={"x-cli": "review"})
    def review_placeholder() -> str:
        """The next free "Unnamed voice <Name>", for a voice nobody can name yet."""
        return reviewing(review.placeholder)

    @app.get("/api/review/names", openapi_extra={"x-cli": "review"})
    def review_names(record: str | None = None) -> list[str]:
        """Profile names, this session's names, and the record's roster if given."""
        return reviewing(review.names, record)

    @app.post("/api/review/not-here", openapi_extra={"x-cli": "review"})
    def review_not_here(body: NotHereAsk) -> ReviewStatus:
        """This person is not in the recording under review: leave them out of its
        suggestions (`here` takes it back)."""
        return ReviewStatus.model_validate(reviewing(review.not_here, body.name, body.here))

    @app.post("/api/review/reset", openapi_extra={"x-cli": "review"})
    def reset_review(body: ResetAsk) -> ResetDone:
        """Take back every name this machine gave a recording, and the voiceprints it took
        from it, in one commit; its voices are all to name again."""
        return ResetDone.model_validate(reviewing(review.reset, body.record))

    @app.post("/api/review/undo", openapi_extra={"x-cli": "review"})
    def undo_review() -> ReviewStatus:
        return ReviewStatus.model_validate(reviewing(review.undo))

    @app.post("/api/review/commit", openapi_extra={"x-cli": "review"})
    def commit_review() -> ReviewCommit:
        return ReviewCommit.model_validate(reviewing(review.commit))

    @app.delete("/api/review", openapi_extra={"x-cli": "review"})
    def discard_review() -> ReviewStatus:
        return ReviewStatus.model_validate(reviewing(review.discard))

    # --- housekeeping -----------------------------------------------------------------

    jobs = Jobs()

    def refusing(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except actions.Refused as no:
            raise HTTPException(REFUSED_HTTP[no.code], {"reason": no.code,
                                                        "message": str(no)}) from None

    def acting(fn, *args, **kwargs):
        return refusing(fn, repo, *args, **kwargs)

    refusals: dict[int | str, dict[str, Any]] = {
        400: {"description": "detail.reason: invalid, not-confirmed"},
        404: {"description": "detail.reason: no-such-record, no-such-file"},
        409: {"description": "detail.reason: other-machine (not this machine's record), "
                             "media-absent, already-grouped, busy (a job is running, "
                             "on it or at all), outside-roots, wedged (the data repo is "
                             "mid-merge), ambiguous, changed"}}

    @app.get("/api/retry", openapi_extra={"x-cli": "retry"})
    def get_ledger() -> Ledger:
        """This machine's failure ledger and the files still being written."""
        return Ledger.model_validate(report.ledger(repo))

    @app.post("/api/retry", openapi_extra={"x-cli": "retry"})
    def post_retry(body: RetryAsk) -> Retried:
        """Ask the next sweep to requeue these failures (or all): a request, since the
        sweep owns the ledger (state.request_retry)."""
        requeued = state.request_retry(repo, body.paths)
        return Retried(requeued=requeued, retry=state.retry_requested(repo))

    @app.get("/api/first", openapi_extra={"x-cli": "first"})
    def get_first() -> list[Priority]:
        return [Priority(path=p, present=ok) for p, ok in state.priority_list(repo)]

    @app.post("/api/first", openapi_extra={"x-cli": "first"}, responses=refusals)
    def post_first(body: PriorityAdd) -> list[Priority]:
        """Take these media files first on the next sweep. Absolute paths only."""
        if not all(Path(p).is_absolute() and "\x00" not in p for p in body.paths):
            raise HTTPException(400, {"reason": "invalid", "message": "absolute paths only"})
        try:
            state.add_priority(repo, body.paths)
        except FileNotFoundError as missing:
            raise HTTPException(404, {"reason": "no-such-file",
                                      "message": f"no such file: {missing}"}) from None
        return get_first()

    @app.delete("/api/first", openapi_extra={"x-cli": "first"})
    def clear_first() -> list[Priority]:
        state.clear_priority(repo)
        return []

    @app.get("/api/ignore", openapi_extra={"x-cli": "ignore"})
    def get_ignore() -> Ignores:
        """Every ignore pattern and ignored sha256."""
        return Ignores(patterns=catalog.ignore_lines(repo, catalog.IGNORE_FILE),
                       config=list(state.load_config(repo).get("ignore", [])),
                       builtin=list(sweeper.DEFAULT_IGNORE),
                       shas=catalog.ignore_lines(repo, catalog.IGNORE_SHA_FILE))

    @app.post("/api/ignore", openapi_extra={"x-cli": "ignore"})
    def post_ignore(body: IgnoreAdd) -> Ignored:
        return Ignored(pattern=body.pattern, added=catalog.ignore_pattern(repo, body.pattern))

    def unbusy(record):
        """`record`'s rel, or Refused busy while a job works on it."""
        rel = acting(actions.describe, record)["record"]
        refusing(jobs.idle, rel)
        return rel

    @app.post("/api/ignore/record", openapi_extra={"x-cli": "ignore"}, responses=refusals)
    def ignore_record(body: RecordRef) -> Ignored:
        """Ignore exactly this record's media path (this machine's records only)."""
        pattern, added = acting(actions.ignore_media, unbusy(body.record))
        return Ignored(pattern=pattern, added=added)

    @app.post("/api/ignore-sha", openapi_extra={"x-cli": "ignore-sha"})
    def post_ignore_sha(body: IgnoreShaAdd) -> Ignored:
        sha = body.sha.lower()
        return Ignored(pattern=sha, added=catalog.ignore_sha(repo, sha))

    @app.get("/api/actions", openapi_extra={"x-cli": "delete"}, responses=refusals)
    def get_actions(record: str = Query(max_length=PATH_MAX)) -> RecordActions:
        """Whose a record is and whether its media is here: what the Transcript screen
        may offer (drop, delete, ignore, group voices) and why not."""
        return RecordActions.model_validate(acting(actions.describe, record))

    @app.post("/api/drop", openapi_extra={"x-cli": "drop"}, responses=refusals)
    def post_drop(body: RecordRef) -> Dropped:
        """Remove this machine's record; the next sweep transcribes the media again."""
        return Dropped(record=acting(actions.drop, unbusy(body.record)))

    @app.post("/api/delete", openapi_extra={"x-cli": "delete"}, responses=refusals)
    def post_delete(body: DeleteMedia) -> Deleted:
        """Delete this machine's media file for a record. `confirm` must be the file's
        exact name. The record stays; the next sweep marks its media absent."""
        return Deleted.model_validate(acting(actions.delete_media, unbusy(body.record),
                                             body.confirm))

    def job(kind, record, work):
        acting(actions._writable)
        return Job.model_validate(refusing(jobs.start, kind, record, work))

    @app.get("/api/job", openapi_extra={"x-cli": "voices"})
    def get_job() -> Job | None:
        """The last long job (a voice pass, deferred enrolment), or null."""
        found = jobs.get()
        return Job.model_validate(found) if found else None

    @app.post("/api/voices", status_code=202, openapi_extra={"x-cli": "voices"},
              responses=refusals)
    def post_voices(body: VoicesAsk) -> Job:
        """Group this machine's record's voices with DiariZen; poll /api/job."""
        rel = unbusy(body.record)
        acting(actions.own, rel)                           # refuse now, not in the job
        return job("voices", rel, lambda: actions.voice_pass(
            repo, rel, force=body.force, factory=extractor))

    @app.post("/api/review/enrol-deferred", status_code=202, openapi_extra={"x-cli": "review"})
    def post_enrol_deferred() -> Job:
        """`review enrol-deferred`: every human label with no voiceprint yet. May reach
        the other machine's media over ssh, so it runs as a job."""
        return job("enrol-deferred", None, lambda: review.enrol_deferred(repo, extractor))

    @app.get("/api/people", openapi_extra={"x-cli": "people-rename"})
    def get_people() -> People:
        """The voice profile library, one row per person."""
        return People(this_machine=state.load_config(repo)["machine"],
                      people=[Person.model_validate(p) for p in speakers.people(repo)])

    @app.get("/api/people/scorecard", openapi_extra={"x-cli": "scorecard"})
    def get_scorecard() -> list[Score]:
        """How well the voice library knows each person, against the names reviews gave."""
        return [Score.model_validate(r) for r in voices.scorecard(repo)]

    @app.post("/api/people/rename", openapi_extra={"x-cli": "people-rename"},
              responses=refusals)
    def post_rename(body: RenameAsk) -> Renamed:
        """Rename a person everywhere (an alias in this machine's overlay, and this
        machine's profile files). A name matching a known one is that one; a new name
        needs `new_person`."""
        return Renamed.model_validate(acting(actions.rename_person, body.old, body.new,
                                             new_person=body.new_person,
                                             dry_run=body.dry_run))

    dist = repo / "web" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app
