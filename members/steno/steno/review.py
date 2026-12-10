"""Review sessions: a human names a recording's voices, one voice group at a time, and the
whole session lands as ONE git commit (docs/SPEAKERS.md#review).

The session is a transaction held OUTSIDE the data repo, in one JSON file rewritten
atomically on every action, so a crash, a restart or a UI reload loses nothing and the
catalog never sees half a review. `commit` applies it; `discard` is the rollback.

A commit never edits a record. Decisions go to this machine's overlay, labels/<machine>.json
(labels.py), and voiceprints to this machine's profile files, so reviewing the PC's meetings
from the Mac touches nothing the PC writes (docs/DESIGN.md#identity).

Stdlib at import; enrolment at commit time needs the speakers extra and the model, and
degrades to "deferred" without them rather than losing the human's work.
"""

import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path, PurePath

from . import clips, labels, speakers
from .formats import speaker_of
from .gitops import commit as git_commit, git
from .paths import atomic_write, data_root, flocked, records_dir, relpath_of
from .browse import recorded_at
from .state import machine_id

ACTIONS = ("confirm", "rename", "several", "reject", "unknown")
VERDICTS = ("several", "reject", "unknown")   # answers that name no one and never enrol
MIN_SECONDS = 1.0      # below this the embedder refuses (speakers.embed), and a human
                       # cannot judge a voice from a syllable either
MAX_NAME = 120


class ReviewError(Exception):
    """`code` says which: no-session, session-open, unknown-item, invalid, commit-failed."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def session_path():
    """~/.steno/review/session.json, or under $STENO_REVIEW_DIR. Never in the data repo:
    an uncommitted review must not show up as a dirty tree the sweep would commit."""
    root = os.environ.get("STENO_REVIEW_DIR") or Path.home() / ".steno" / "review"
    return Path(root) / "session.json"


@contextmanager
def _locked():
    """One writer of the session at a time: the UI's threadpool, the CLI and a second tab
    all load, change and rewrite the same file. An exclusive flock on a sibling file.
    Every other writer of this machine's profile files and overlay holds it too
    (speakers.locked)."""
    path = session_path().with_name("session.lock")
    clips.private_dir(path.parent)       # the session holds what was said and decided
    with flocked(path):
        yield


# --- the queue ---------------------------------------------------------------

def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _media(repo, rec, data):
    return (str(speakers._media_path_for(repo, rec))
            if data.get("media") == "present" else None)


def _item(repo, rec, data, i, media):
    """Segment i of a record as a review item (no kind or number yet). Heard, and enrolled
    from, the mix of every track: the audio the voice groups were made from."""
    seg = data["segments"][i]
    return {"id": f"{relpath_of(repo, rec)}#{i}", "record": relpath_of(repo, rec),
            "index": i, "start": seg["start"], "end": seg["end"],
            "text": seg.get("text", "").strip(), "speaker": speaker_of(seg), "media_path": media,
            "track": "mix"}


def _segment(repo, item_id, overlay=None):
    """(record path, its data with human labels joined, index) for an id
    `<record relative to records/>#<index>`. Any segment of any record, not just the
    queue's: the Transcript screen labels lines."""
    rel, _, index = item_id.rpartition("#")
    path = clips.find_record(repo, rel) if rel.endswith(".json") and index.isdigit() else None
    if path is not None:
        data = labels.read_record(repo, path, overlay)
        if int(index) < len(data.get("segments") or []):
            return path, data, int(index)
    raise ReviewError("unknown-item", f"no segment {item_id!r} (want <record>#<index>)")


def _line(seg, i):
    return {"index": i, "start": seg["start"], "end": seg["end"], "text": seg.get("text", "").strip()}


def queue_voices(repo, record):
    """One recording's voice groups as review items (docs/SPEAKERS.md#voice-groups).

    A `group` item is one voice: its review clips, every line it holds, and the library's
    suggestion. Naming it labels all those lines, and enrols only the clips, the lines the
    reviewer heard. `crosstalk` items are the lines a second voice covers part of: each is
    its own decision, never its group's. Lines a human already labelled are left out, and
    a group with none left is not asked about.
    """
    path = clips.find_record(repo, record)
    if path is None:
        raise ReviewError("unknown-item", f"no record {record!r}")
    data = labels.read_record(repo, path)
    if not data.get("voice_groups"):
        raise ReviewError("invalid", f"{record} has no voice groups: run `steno voices` on it first")
    return _voice_items(repo, path, data)


def _voice_items(repo, path, data):
    """queue_voices for a record already read with its labels joined: what a session on it
    would ask about. The Review list counts these too, so it never shows a recording as
    having voices to name when a session would offer none."""
    groups = data.get("voice_groups") or {}
    rel, media = relpath_of(repo, path), _media(repo, path, data)
    segs = data.get("segments") or []
    open_ = {i for i, seg in enumerate(segs) if (speaker_of(seg) or {}).get("source") != "human"}
    out = []
    for name, g in groups.items():
        members = [_line(seg, i) for i, seg in enumerate(segs)
                   if seg.get("voice_group") == name and not seg.get("voice_alone") and i in open_]
        heard = [_line(segs[i], i) for i in g.get("clips", []) if i in open_]
        if not members or not heard:
            continue
        first = heard[0]
        out.append({"id": f"{rel}@{name}", "record": rel, "index": first["index"],
                    "start": first["start"], "end": first["end"], "text": first["text"],
                    "speaker": None, "media_path": media, "track": "mix", "kind": "group",
                    "group": name, "clips": heard, "members": members,
                    "seconds": round(sum(m["end"] - m["start"] for m in members), 1),
                    **({"suggestion": g["suggestion"]} if g.get("suggestion") else {}),
                    **({"on_screen": g["on_screen"]} if g.get("on_screen") else {})})
    for i in sorted(open_):
        seg = segs[i]
        if seg.get("voice_alone") and seg["end"] - seg["start"] >= MIN_SECONDS:
            out.append({**_item(repo, path, data, i, media), "kind": "crosstalk",
                        "group": seg.get("voice_group")})
    return out


# --- the session file ----------------------------------------------------------

def _write(session, exclusive=False):
    """Atomic and durable: a reader sees the old file or the new one, never half of
    either, and a power cut after return keeps the new one."""
    path = session_path()
    clips.private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".session-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(session, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    try:
        if exclusive:
            try:
                os.link(tmp, path)       # fails if a session exists: one at a time
            except FileExistsError:
                raise ReviewError("session-open", "a review session is already open "
                                  f"({path}): commit or discard it first") from None
        else:
            os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def load(repo):
    path = session_path()
    if not path.exists():
        raise ReviewError("no-session", "no review session open (steno review start)")
    try:
        session = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ReviewError("invalid", f"the session file {path} is corrupt: discard it "
                          "(steno review discard)") from None
    if session["data"] != str(data_root(repo).resolve()):
        raise ReviewError("invalid", f"the open session belongs to {session['data']}")
    return session


def _start(repo, items):
    if session_path().exists():
        load(repo)                      # a clearer error if it is another catalog's
        raise ReviewError("session-open", f"a review session is already open "
                          f"({session_path()}): commit or discard it first")
    for n, it in enumerate(items, 1):
        it["n"] = n
    recs = records_dir(repo)
    session = {"version": 1, "data": str(data_root(repo).resolve()),
               "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "items": items,
               "records": {r: _sha(recs / r) for r in sorted({i["record"] for i in items})},
               "actions": []}
    _write(session, exclusive=True)


def start(repo, record):
    """A new session on one recording's voice groups (queue_voices). Items keep their
    numbers for its life."""
    with _locked():
        _start(repo, queue_voices(repo, record))
    return status(repo)


def _recorded(path):
    return recorded_at(str(path)) or ""


def voice_records(repo):
    """Recordings with voice groups, and how many voices (`open_groups`) and overlapping
    lines (`open_lines`) a session on each would still ask about. Newest first."""
    repo = Path(repo)
    overlay = labels.load(repo)
    out = []
    # by when it was recorded, across machines and roots; a path sort put every Mac
    # recording above every PC one (browse.recorded_at)
    for rec in sorted(records_dir(repo).rglob("*.json"), key=_recorded, reverse=True):
        raw = rec.read_bytes()
        if b'"voice_groups"' not in raw:
            continue
        try:
            data = labels.join(json.loads(raw), relpath_of(repo, rec), overlay)
        except ValueError:
            continue
        segs = data.get("segments") or []
        asks = _voice_items(repo, rec, data)
        out.append({"record": relpath_of(repo, rec), "groups": len(data["voice_groups"]),
                    "open_groups": sum(1 for i in asks if i["kind"] == "group"),
                    "open_lines": sum(1 for i in asks if i["kind"] != "group"),
                    "minutes": round(segs[-1]["end"] / 60) if segs else 0})
    return out


def _decisions(session):
    """item id -> its latest action; the log is append-only so undo can pop it."""
    return {a["item"]: a for a in session["actions"]}


def status(repo):
    """The open session with each item's decision, or {"open": False}."""
    if not session_path().exists():
        return {"open": False, "path": str(session_path()), "started": None, "items": [],
                "counts": {}, "not_here": []}
    session = load(repo)
    decided = _decisions(session)
    counts = dict.fromkeys((*ACTIONS, "pending"), 0)
    items = []
    for it in session["items"]:
        a = decided.get(it["id"])
        counts[a["action"] if a else "pending"] += 1
        # a group's lines, as indices: enough for a transcript to show the pending name on
        # each (the full member snapshot is the commit's business)
        shown = {k: v for k, v in it.items() if k != "members"}
        if "members" in it:
            shown["lines"] = [m["index"] for m in it["members"]]
        items.append({**shown, "decision": a and {"action": a["action"], "name": a["name"]}})
    return {"open": True, "path": str(session_path()), "started": session["started"],
            "items": items, "counts": counts, "not_here": session.get("not_here", [])}


def _find(session, item):
    return next((i for i in session["items"] if item in (str(i["n"]), i["id"])), None)


def _pick(repo, session, item_id):
    """Add any segment to the session as a `picked` item, and snapshot its record's sha
    (unless already held) so commit's changed-record guard covers it too."""
    path, data, index = _segment(repo, item_id)
    it = _item(repo, path, data, index, _media(repo, path, data))
    found = _find(session, it["id"])      # the same segment under another spelling
    if found:
        return found
    it.update(kind="picked", n=max((i["n"] for i in session["items"]), default=0) + 1)
    session["items"].append(it)
    session["records"].setdefault(it["record"], _sha(path))
    return it


def _name(repo, it, action, name, new):
    """The name a decision stores. A typed name that matches a known one ignoring case,
    spaces and punctuation becomes that known spelling, so "roe rick" cannot start a
    second identity beside "Roe, Rick". A name nobody has used needs `new`; what it
    looks like is the reviewer's call ("Nadine L" is a name). "Rick Roe" is "Roe, Rick": the same two names in
    the other order."""
    if action in VERDICTS:
        return None
    name = " ".join((name or "").split()) or None
    if action == "confirm" and not name:
        name = (it["speaker"] or it.get("suggestion") or {}).get("name")
        if name:
            return name                 # the name already on it, or its group's suggestion
    if not name:
        raise ReviewError("invalid", f"{action} needs a name: this segment has none")
    if len(name) > MAX_NAME:
        raise ReviewError("invalid", f"a name is at most {MAX_NAME} characters")
    known = names(repo, it["record"])
    # either order: "Jane Doe" and "Doe, Jane" are one person
    match = next((k for k in known
                  if k and speakers.name_keys(k) & speakers.name_keys(name)), None)
    if match:
        return match
    if not new:
        raise ReviewError("invalid", f"{name!r} is not a name steno knows: check the "
                          "spelling, or add them as a new person (--new)")
    return name


def act(repo, item, action, name=None, new=False):
    """Record one decision about one item (its number or id). Later decisions win.

    `item` may also be any segment's id, `<record>#<index>`, queued or not: it joins the
    session as a `picked` item. With no session open, that starts one holding just that
    item (no queue scan), so labelling a transcript line needs no separate step.
    `new` allows a name no one has used yet.
    """
    if action not in ACTIONS:
        raise ReviewError("invalid", f"action must be one of {', '.join(ACTIONS)}")
    with _locked():
        if not session_path().exists() and "#" in item:
            _segment(repo, item)            # a bad id must not leave a session behind
            _start(repo, [])
        session = load(repo)
        it = _find(session, item)
        if it is None and "#" in item:
            it = _pick(repo, session, item)
        if it is None:
            raise ReviewError("unknown-item", f"no item {item!r} in this session")
        name = _name(repo, it, action, name, new)
        session["actions"].append({"item": it["id"], "action": action, "name": name,
                                   "at": time.time()})
        if it["kind"] == "group" and action == "several":
            _split(repo, session, it)
        _write(session)
    return status(repo)


def _split(repo, session, it):
    """A group that sounds like more than one person becomes its lines, each its own
    decision: nothing about the group is labelled. Undo takes them back out."""
    path, data, _ = _segment(repo, f"{it['record']}#{it['index']}")
    media = _media(repo, path, data)
    have = {i["id"] for i in session["items"]}
    n = max((i["n"] for i in session["items"]), default=0)
    for m in it["members"]:
        line = _item(repo, path, data, m["index"], media)
        if line["id"] in have or m["end"] - m["start"] < MIN_SECONDS:
            continue
        n += 1
        session["items"].append({**line, "kind": "split", "group": it["group"],
                                 "from": it["id"], "n": n})


def suggest(repo, item, factory, cache=None):
    """The voice library's best guess for one item now, however weak, or None when there is
    nobody to compare with: {name, score, margin, source, confident}.

    Live, unlike the suggestion the voice pass stored: the library is this machine's
    profiles plus every clip named in the open session so far (`source` says which matched),
    so naming a voice starts suggesting it on the overlapping lines at once, before Done.
    A voice is matched by its clips, a line by itself, both from the all-track mix, against
    the pass's rule (voices.suggest) deciding `confident`, with the lower floor
    voices.SESSION_SCORE for a voice named in this same review. Only a confident guess is
    offered for a one-key yes; a weak one is shown as the closest match. `cache` maps (record, start, end) to a
    voiceprint across calls, and holds the extractor `factory` made, so the model loads
    once. Never decides anything.
    """
    from . import voices
    np = speakers._np()
    cache = {} if cache is None else cache
    session = load(repo)
    it = _find(session, item)
    if it is None:
        raise ReviewError("unknown-item", f"no item {item!r} in this session")
    if "extractor" not in cache:
        try:
            cache["extractor"] = factory()
        except (Exception, SystemExit):
            # no model here (speakers.extractor exits to say how to fetch it): no suggestion,
            # and never a server that exits with it
            cache["extractor"] = None
    if cache["extractor"] is None:
        return None

    def vec(rel, start, end):
        key = (rel, start, end)
        if key not in cache:
            try:
                _, read = _reader(repo, rel)
                cache[key] = speakers.embed(cache["extractor"], read(start, end))
            except clips.ClipError:
                cache[key] = None
        return cache[key]

    spans = it.get("clips") or [it]
    mine = [v for v in (vec(it["record"], c["start"], c["end"]) for c in spans) if v is not None]
    if not mine:
        return None
    heard = {}
    for done_id, a in _decisions(session).items():
        named = next((i for i in session["items"] if i["id"] == done_id), None)
        if not named or not a["name"] or a["action"] not in ("confirm", "rename") or named["id"] == it["id"]:
            continue
        for c in named.get("clips") or [named]:
            v = vec(named["record"], c["start"], c["end"])
            if v is not None:
                heard.setdefault(a["name"], []).append(v)
    library = speakers.load_profiles(repo)
    absent = {k for n in session.get("not_here", []) for k in speakers.name_keys(n)}

    def here(prof):
        return not any(speakers.name_keys(n) & absent for n in [prof.get("name"), *prof.get("aliases", [])] if n)
    library = {key: prof for key, prof in library.items() if here(prof)}
    for name, vs in heard.items():
        if speakers.name_keys(name) & absent:
            continue
        key = speakers.slug(name)
        prof = library.setdefault(key, {"name": name, "aliases": [], "voiceprints": []})
        prof["voiceprints"] = prof["voiceprints"] + [{"vec": list(v), "session": True} for v in vs]
    c = np.mean(mine, 0)
    best = voices.top3(c / np.linalg.norm(c), library)
    if best is None:
        return None                      # nobody to compare with yet
    name, score, margin = best
    who = library.get(speakers.slug(name), {})
    source = "session" if any(v.get("session") for v in who.get("voiceprints", [])) else "library"
    # a voice named in this review is the same room and codec: a lower floor holds there;
    # the library's voices were calibrated across meetings and keep the pass's floor
    floor = voices.SESSION_SCORE if source == "session" else voices.SUGGEST_SCORE
    confident = score >= floor and margin is not None and margin >= voices.SUGGEST_MARGIN
    return {"name": name, "score": round(score, 3),
            "margin": None if margin is None else round(margin, 3),
            "source": source, "confident": confident}


def not_here(repo, name, here=False):
    """Say a person is not in this session's recording (or, with `here`, take that back):
    suggestions leave them out from then on. Decides nothing about any line."""
    with _locked():
        session = load(repo)
        out = [n for n in session.get("not_here", []) if n != name]
        if not here:
            out.append(name)
        session["not_here"] = out
        _write(session)
    return status(repo)


def placeholder(repo):
    """The next free "Unnamed voice <Name>" (Agnes, Boris, …; numbers after the fiftieth):
    none in the library, any machine's labels, the renames or the open session. Never reused."""
    taken = {p.get("name") for p in speakers.load_profiles(repo).values()}
    overlay = labels.load(repo)
    taken |= {labels.resolve(overlay["aliases"], e["speaker"].get("name"))
              for entries in overlay["records"].values() for es in entries.values() for e in es
              if e["speaker"].get("name")}
    # a renamed-away placeholder lives on as an alias: reusing its number would turn the new
    # voice into the person it was renamed to
    taken |= set(overlay["aliases"])
    if session_path().exists():
        taken |= {a["name"] for a in load(repo)["actions"]}
    for given in speakers.PLACEHOLDER_NAMES:
        if f"Unnamed voice {given}" not in taken:
            return f"Unnamed voice {given}"
    numbers = [int(t) for n in taken if speakers.is_placeholder(n)
               for t in [str(n).rsplit(" ", 1)[1]] if t.isdigit()]
    return f"Unnamed voice {max(numbers, default=0) + 1}"      # past fifty: numbers again


def names(repo, record=None):
    """Names a human is likely to type: every profile, the names this session has used,
    and, given a record (relative to records/), the names already on it and its groups'
    suggestions."""
    found = {p.get("name") for p in speakers.load_profiles(repo).values()}
    if session_path().exists():
        found |= {a["name"] for a in load(repo)["actions"]}
    if record:
        _, data, _ = _segment(repo, f"{record}#0")
        found |= {s.get("name") for s in data.get("speakers") or []}
        found |= {(g.get("suggestion") or {}).get("name") for g in (data.get("voice_groups") or {}).values()}
    return sorted(n for n in found if isinstance(n, str) and n)


def undo(repo):
    with _locked():
        session = load(repo)
        if not session["actions"]:
            raise ReviewError("invalid", "nothing to undo")
        gone = session["actions"].pop()
        if gone["action"] == "several":       # a split: its lines go, unless already decided
            decided = _decisions(session)
            session["items"] = [i for i in session["items"]
                                if i.get("from") != gone["item"] or i["id"] in decided]
        _write(session)
    return status(repo)


def discard(repo):
    """Rollback: the catalog was never touched, so dropping the file is the whole job.
    A corrupt session file is discardable too; that is the way out of one."""
    with _locked():
        try:
            load(repo)
        except ReviewError as exc:
            if "corrupt" not in str(exc):
                raise
        session_path().unlink()
    return {"open": False, "path": str(session_path()), "started": None, "items": [],
            "counts": {}, "not_here": []}


def reset(repo, record):
    """Take back every name this machine gave one recording, and every voiceprint it took
    from it: one commit, after which the recording's voices are all to name again.

    Only this machine's files: another machine's names stay (docs/DESIGN.md#identity), and
    the voice pass's groups stay (it is the names that are reset, not the grouping). A
    recording that moved is still one recording: its record from before the move (gone,
    same file name) counts too, and the names adopt copied into the new record are hidden
    by empty labels in this machine's overlay; those copies do not say who gave them, so
    all of them go. Refused while any review session is open, since its answers could land
    on top. Returns
    {commit, labels, voiceprints}.
    """
    repo = Path(repo)
    path = clips.find_record(repo, record)
    if path is None:
        raise ReviewError("unknown-item", f"no record {record!r}")
    rel = relpath_of(repo, path)
    with _locked():
        if session_path().exists():
            raise ReviewError("session-open", "a review session is open, and its answers "
                              "could land on top: press Done or Discard first")
        own = labels.read(repo)
        before = labels.dumps(own)

        def this(r):    # the record, or its own before a move (adopt deleted the old one)
            return r == rel or (PurePath(r).name == PurePath(rel).name
                                and not (records_dir(repo) / r).exists())
        gone = [k for k, e in own["labels"].items() if this(k.rpartition("#")[0]) and e["speaker"]]
        for key in gone:
            del own["labels"][key]
        # adopt baked the names into the moved record, which may be another machine's to
        # write: a newer empty label from this machine hides each one (labels.join)
        segs = json.loads(path.read_text(encoding="utf-8")).get("segments") or []
        for i, seg in enumerate(segs):
            key = f"{rel}#{i}"
            if (seg.get("speaker") or {}).get("source") == "human" and key not in own["labels"]:
                own["labels"][key] = labels.entry(seg, {}, time.time(), machine_id())
                gone.append(key)
        writes, dropped = {}, 0
        for f in sorted(speakers.profiles_dir(repo).glob(f"*/{machine_id()}.json")):
            prof = json.loads(f.read_text(encoding="utf-8"))
            kept = [v for v in prof.get("voiceprints", []) if not this((v.get("from") or {}).get("record") or "")]
            if len(kept) != len(prof.get("voiceprints", [])):
                dropped += len(prof["voiceprints"]) - len(kept)
                writes[f] = json.dumps({**prof, "voiceprints": kept}, ensure_ascii=False, sort_keys=True)
        if labels.dumps(own) != before:
            writes[labels.path(repo)] = labels.dumps(own)
        name = PurePath(rel).name.removesuffix(".json")
        lines = len({k.rpartition("#")[2] for k in gone})   # a line's old and copied name are one
        try:
            sha = _apply(repo, writes, f"review: reset {name} ({lines} names, {dropped} voiceprints)")
        except (OSError, RuntimeError) as exc:
            raise ReviewError("commit-failed", f"nothing was changed: {exc}") from exc
    return {"commit": sha, "labels": lines, "voiceprints": dropped}


# --- commit ----------------------------------------------------------------------

NO_ENROL = ("group",)   # labelled, never enrolled: nobody heard that line itself


def _lines_of(it, a):
    """[(line item, its action)] a decision applies to. A group's name labels every line
    it holds, via "group" except the clips the reviewer heard, which also enrol; a split
    group labels nothing (its lines were decided one by one)."""
    if it["kind"] != "group":
        return [(it, a)]
    if a["action"] == "several":
        return []
    heard = {c["index"] for c in it["clips"]}
    return [({**m, "id": f"{it['record']}#{m['index']}", "record": it["record"], "speaker": None,
              "track": "mix", **({"suggestion": it["suggestion"]} if it.get("suggestion") else {})},
             a if m["index"] in heard else {**a, "via": "group"})
            for m in it["members"]]


def _prior(cur, it):
    """What automation said before a human decided, the library's suggestion for the line's
    group: the pairs a suggestion's precision is measured on. A correction keeps the first
    human's prior."""
    if cur and cur["source"] == "human":
        return cur.get("prior")
    return {"suggestion": it["suggestion"]} if it.get("suggestion") else None


def _label(cur, it, a):
    speaker = {"name": a["name"], "source": "human", "score": None}
    if a["action"] in VERDICTS:
        # A verdict, not a name: human so no pass re-labels it and no queue asks again.
        # It never enrols.
        speaker["verdict"] = a["action"]
    if prior := _prior(cur, it):
        speaker["prior"] = prior
    if a.get("via"):
        speaker["via"] = a["via"]
    return speaker


def _applied(cur, want):
    return bool(cur) and cur["source"] == "human" and (cur["name"], cur.get("verdict")) == (
        want["name"], want.get("verdict"))


def _apply(repo, writes, message, also=()):
    """Write every file atomically, then commit exactly those paths plus `also`. On any
    failure put each file back as it was, unstage it, and re-raise: all or nothing.

    `also` is every other file this commit owns though it has nothing new to write: a
    previous attempt killed between its writes and its commit left them on disk
    uncommitted, and only committing them regardless finishes that attempt's work."""
    paths = list(dict.fromkeys([*writes, *also]))
    if not paths:
        return None
    before = {p: p.read_bytes() if p.exists() else None for p in writes}
    try:
        for path, text in writes.items():
            atomic_write(path, text)
        return git_commit(repo, paths, message)
    except BaseException:
        for path, data in before.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, data)
        git(repo, "reset", "-q", "--", *map(str, paths), check=False)
        raise


def _onto_own(repo, profiles):
    """{profile path: text} of this machine's file for each person with `profiles`' new
    voiceprints added, read now: call it holding _locked()."""
    return {speakers.profile_path(repo, n): json.dumps(
        speakers._union(speakers.own_profile(repo, n), p), ensure_ascii=False, sort_keys=True)
        for n, p in profiles.items()}


def commit(repo, extractor=None):
    """Apply every decision, enrol voiceprints from the lines the reviewer acted on, and
    make ONE git commit. Returns what happened.

    Nothing is written until everything is computed: the labels this machine's overlay
    gains, and the voiceprints its profile files gain. Then the files are written and
    committed together, and only then is the session deleted. A failure anywhere restores
    the files and keeps the session, so committing again is safe — and a decision that a
    previous attempt did land (the label already says so) counts as applied, not stale.

    Records are read as they are now, not as snapshotted: a segment whose start/end/text
    changed (re-transcribed), or that another human labelled differently since, is `stale`:
    reported and left alone. Records the sweep changed are listed in `changed_records`.

    Enrolment needs the embedding model and the media: here, or on the peer over ssh
    (clips.cut). Without them the labels still commit and those enrolments come back in
    `not_enrolled` (`steno review enrol-deferred` retries them). Lines a group's name
    labelled without the reviewer hearing them (via "group") are never enrolled.
    `extractor` is a factory; default speakers.extractor.
    """
    repo = Path(repo)
    with _locked():
        session = load(repo)
        items = {i["id"]: i for i in session["items"]}
        recs = records_dir(repo)
        overlay, own = labels.load(repo), labels.read(repo)
        before = labels.dumps(own)
        now = time.time()
        counts = dict.fromkeys(ACTIONS, 0)
        stale, changed, enrol = [], [], []

        by_record = {}
        for item_id, a in _decisions(session).items():
            for it, act_ in _lines_of(items[item_id], a):
                by_record.setdefault(it["record"], []).append((it, act_))
        for rel, decisions in sorted(by_record.items()):
            path = recs / rel
            if not path.exists():
                stale += [it["id"] for it, _ in decisions]
                continue
            if _sha(path) != session["records"].get(rel):
                changed.append(rel)
            data = labels.read_record(repo, path, overlay)
            segs = data.get("segments", [])
            for it, a in decisions:
                seg = segs[it["index"]] if it["index"] < len(segs) else None
                if seg is None or (seg["start"], seg["end"], seg.get("text", "").strip()) != (
                        it["start"], it["end"], it["text"]):
                    stale.append(it["id"])
                    continue
                cur = speaker_of(seg)
                want = _label(cur, it, a)
                if not _applied(cur, want):
                    if cur and cur["source"] == "human" and cur != labels.renamed(
                            it["speaker"], overlay["aliases"]):
                        stale.append(it["id"])       # another human got there first
                        continue
                    own["labels"][f"{rel}#{it['index']}"] = labels.entry(
                        seg, want, a.get("at", now), machine_id())
                counts[a["action"]] += 1
                if a["action"] in ("confirm", "rename") and a.get("via") not in NO_ENROL:
                    enrol.append((it, a["name"]))

        voiceprints, not_enrolled, profiles = _enrol(repo, enrol,
                                                     extractor or speakers.extractor)
        message = (f"review: {counts['confirm']} confirmed, {counts['rename']} renamed, "
                   f"{counts['several']} several, {counts['reject']} rejected, "
                   + (f"{counts['unknown']} unknown, " if counts["unknown"] else "")
                   + f"{voiceprints} voiceprints")
        if not_enrolled:
            message += f" ({len(not_enrolled)} not enrolled)"
        writes = _onto_own(repo, profiles)
        if labels.dumps(own) != before:
            writes[labels.path(repo)] = labels.dumps(own)
        try:
            sha = _apply(repo, writes, message, also=[labels.path(repo)] + [
                speakers.profile_path(repo, name) for _, name in enrol])
        except (OSError, RuntimeError) as exc:
            raise ReviewError("commit-failed", f"nothing was changed and the session is "
                              f"kept, so commit again once this is fixed: {exc}") from exc
        session_path().unlink()
    return {"commit": sha, "message": message, "counts": counts,
            "voiceprints": voiceprints, "not_enrolled": not_enrolled, "stale": stale,
            "changed_records": changed}


# --- enrolment -------------------------------------------------------------------

def _reader(repo, rel):
    """(media path, read(start, end) -> float32 pcm of every track mixed) for a record's
    media, here or on its machine's peer; raises ClipError when it cannot be had."""
    from . import voices
    machine = rel.split("/")[0]
    media = speakers._media_path_for(repo, records_dir(repo) / rel)
    if media is None:
        raise clips.MediaAbsent(f"no media path for {rel}")
    if machine == machine_id():
        if not media.exists():
            raise clips.MediaAbsent(f"no media at {media}")
        return media, lambda start, end: voices.read_mix(media, start, end - start)
    host, shell = clips.peer_host(repo, machine)

    def peer(start, end):
        # OBS's first track is already the mix of the others (clips.TRACKS), so the peer
        # cuts one stream rather than streaming every track over ssh to mix them here.
        np = speakers._np()
        raw = clips.cut(str(media), start, end, f"a:{clips.TRACKS['mix']}", host, shell=shell)
        return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    return media, peer


def _enrol(repo, confirmed, factory):
    """(voiceprints added, [{item, name, reason}] not enrolled, {name: the new voiceprints,
    as a profile}). Computes; writes nothing: the caller unions them onto the profile file
    as it is when it holds the lock (_onto_own).

    Reasons: media-absent / peer-unreachable / no-peer-host (clips' reasons) and
    model-unavailable are deferrals (the label is committed; `enrol_deferred` retries);
    too-quiet is a refusal.
    """
    groups = {}
    for it, name in confirmed:
        groups.setdefault((it["record"], name), []).append(it)
    if not groups:
        return 0, [], {}
    try:
        ex = factory()
    except (Exception, SystemExit) as exc:
        reason = f"model-unavailable: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}"
        return 0, [{"item": it["id"], "name": name, "reason": reason}
                   for (_, name), its in groups.items() for it in its], {}

    added, deferred, profiles = 0, [], {}
    for (rel, name), its in groups.items():
        try:
            media, read = _reader(repo, rel)
        except clips.ClipError as exc:
            deferred += [{"item": it["id"], "name": name, "reason": exc.reason} for it in its]
            continue
        vecs, spans = [], []
        for it in its:
            try:
                pcm = read(it["start"], it["end"])
            except clips.ClipError as exc:
                deferred.append({"item": it["id"], "name": name, "reason": exc.reason})
                continue
            v = speakers.embed(ex, pcm)
            if v is None:
                deferred.append({"item": it["id"], "name": name, "reason": "too-quiet"})
            else:
                vecs.append(v)
                spans.append((it["start"], it["end"]))
        if vecs:
            prof = profiles.setdefault(name, {"name": name, "aliases": [], "voiceprints": []})
            speakers.add_voiceprints(prof, vecs, {"recording": PurePath(str(media)).name,
                                                  "record": rel, "spans": spans}, "mix")
            added += len(vecs)
    return added, deferred, profiles


def enrol_deferred(repo, extractor=None):
    """Enrol every human label, on any machine's records, whose span is in no profile yet:
    what commits deferred (model missing, the PC asleep) and anything labelled since.
    Never a verdict, a line a group's name labelled unheard, or a line under MIN_SECONDS.
    One commit."""
    repo = Path(repo)
    have = {speakers._span(v) for p in speakers.load_profiles(repo).values()
            for v in p["voiceprints"]} - {None}
    overlay = labels.load(repo)
    todo = []
    for rec in sorted(records_dir(repo).rglob("*.json")):
        rel, raw = relpath_of(repo, rec), rec.read_bytes()
        if b'"human"' not in raw and rel not in overlay["records"]:
            continue
        try:
            data = labels.join(json.loads(raw), rel, overlay)
        except ValueError:
            continue
        media = speakers._media_path_for(repo, rec)
        if data.get("media") != "present" or media is None:
            continue
        for i, seg in enumerate(data.get("segments") or []):
            sp = speaker_of(seg)
            if (sp and sp["source"] == "human" and sp["name"] and sp.get("via") not in NO_ENROL
                    and seg["end"] - seg["start"] >= MIN_SECONDS
                    and (PurePath(str(media)).name, seg["start"], seg["end"]) not in have):
                todo.append((_item(repo, rec, data, i, str(media)), sp["name"]))
    voiceprints, not_enrolled, profiles = _enrol(repo, todo,
                                                 extractor or speakers.extractor)
    message = f"review: enrolled {voiceprints} deferred voiceprints"
    # Computed above, outside the lock (minutes of audio); written under it, onto the
    # files as they are now, so what another writer added meanwhile stays.
    with _locked():
        sha = _apply(repo, _onto_own(repo, profiles), message)
    return {"commit": sha, "message": message, "voiceprints": voiceprints,
            "not_enrolled": not_enrolled}
