"""Review sessions as transactions: one recording's voices, the session file, one-commit apply.

Real temp git repos, real ffmpeg media, the real enrolment path. The one stand-in is the
embedding model: FakeExtractor from test_speakers.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import steno  # noqa: E402
from steno import labels, review, speakers, voices  # noqa: E402
from steno.api import create_app  # noqa: E402
from steno.paths import relpath_of  # noqa: E402
from stenocli import cli  # noqa: E402
from test_speakers import FakeExtractor  # noqa: E402
from test_sweep import build_repo  # noqa: E402


def spk(name, source="human", score=None, **extra):
    return {"name": name, "source": source, "score": score, **extra}


RICK = {"name": "Roe, Rick", "score": 0.8, "margin": 0.3}
# (start, end, group, extra): V1 holds 0-3 (its clips 0 and 2, suggested Rick), V2 holds
# 4, 5 and 8 (clips 4 and 5), 6 is crosstalk, 7 a human already named.
SEGMENTS = [
    (0, 3, "V1", {}), (3, 6, "V1", {}), (6, 9, "V1", {}), (9, 12, "V1", {}),
    (12, 15, "V2", {}), (15, 18, "V2", {}),
    (18, 21, "V1", {"voice_alone": True}),
    (21, 24, "V2", {"speaker": spk("Poe, Pat")}),
    (24, 24.5, "V2", {}),
]


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def sine(path, seconds=30):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-t", str(seconds),
                    "-i", "sine=frequency=440:sample_rate=16000", str(path)], check=True)


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """A committed record the voice pass grouped (SEGMENTS), its media on disk, and Rick in
    the profile library."""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "sessions"))
    repo = build_repo(tmp_path, [])
    media = tmp_path / "media" / "call 1.mkv"
    media.parent.mkdir()
    sine(media)
    record = steno.record_path(repo, steno.machine_id(), media)
    record.parent.mkdir(parents=True)
    segs = [{"start": a, "end": b, "text": f" said at {a}", "voice_group": g, **x}
            for a, b, g, x in SEGMENTS]
    record.write_text(json.dumps({"text": "", "media": "present", "segments": segs,
                                  "voice_groups": {
                                      "V1": {"segments": 4, "seconds": 12.0, "clips": [0, 2],
                                             "suggestion": RICK},
                                      "V2": {"segments": 3, "seconds": 6.5, "clips": [4, 5]}},
                                  "voice_pass": {"groups": 2}}), encoding="utf-8")
    speakers.save_profile(repo, {"name": "Roe, Rick", "aliases": [],
                                 "voiceprints": [{"vec": [0.0, 1.0, 0.0]}]})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture")
    return repo, record, media


def fake():
    return FakeExtractor([1.0, 0.0, 0.0])


def missing_model():
    raise SystemExit("speaker model missing at ~/.steno/models/eres2net.onnx")


def joined(record):
    """A record as every reader sees it: with the human-label overlays joined."""
    repo = next(p.parent for p in record.parents if p.name == "records")
    return labels.read_record(repo, record)


def segments(record):
    return joined(record)["segments"]


def label(seg):
    """A segment's speaker without the review's bookkeeping (prior, via)."""
    return {k: v for k, v in seg["speaker"].items() if k not in ("prior", "via")}


def names(record):
    return [(s.get("speaker") or {}).get("name") for s in segments(record)]


def start(repo, record):
    return review.start(repo, relpath_of(repo, record))


# --- the queue ---------------------------------------------------------------------


def test_a_recordings_voices_queue_one_item_per_group_then_its_crosstalk(catalog):
    """Given a grouped recording, when its voices are queued, then each group is one item
    with its clips and lines (a human-named line left out), and each crosstalk line is its
    own item."""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    items = review.queue_voices(repo, rel)
    assert [(i["kind"], i.get("group")) for i in items] == [
        ("group", "V1"), ("group", "V2"), ("crosstalk", "V1")]
    v1, v2 = items[0], items[1]
    assert [c["index"] for c in v1["clips"]] == [0, 2] and [m["index"] for m in v1["members"]] == [0, 1, 2, 3]
    assert v1["suggestion"] == RICK and v1["id"] == f"{rel}@V1"
    assert [m["index"] for m in v2["members"]] == [4, 5, 8], "line 7 is already a human's"
    assert review.voice_records(repo) == [{"record": rel, "groups": 2, "open_groups": 2, "open_lines": 1, "minutes": 0}]


def test_the_review_list_is_newest_recording_first_across_machines(catalog):
    """Given an older recording on a machine whose name sorts last and a newer one on a
    machine whose name sorts first, when the review list is read, then the newer is first.

    Falsifier: path order, which put every Mac recording above every PC one.
    """
    repo, record, _ = catalog
    recs = steno.records_dir(repo)
    for rel in ("zz-mac/Movies/2026-01-05 09-00-00.mkv.json", "aa-pc/E/2026-10-05 09-00-00.mkv.json"):
        (recs / rel).parent.mkdir(parents=True)
        (recs / rel).write_bytes(record.read_bytes())
    listed = [r["record"] for r in review.voice_records(repo)]
    assert listed.index("aa-pc/E/2026-10-05 09-00-00.mkv.json") < listed.index("zz-mac/Movies/2026-01-05 09-00-00.mkv.json")


def test_a_fully_reviewed_recording_lists_nothing_left_to_name(catalog):
    """Given a recording whose voices were named and one voice split with a line too short to
    ask about left over, when the Review list is read, then it says nothing is left, as a new
    session would offer nothing.

    Falsifier: "1 of 2 voices to name" on a recording whose session comes up empty.
    """
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "2", "several")                  # V2 splits: lines 4, 5 (8 is under 1 s)
    for item in ("4", "5"):
        review.act(repo, item, "rename", "Moe, Max", new=True)
    review.act(repo, "3", "unknown")
    review.commit(repo, extractor=fake)
    assert review.queue_voices(repo, rel) == []
    assert review.voice_records(repo)[0] | {"minutes": 0} == {
        "record": rel, "groups": 2, "open_groups": 0, "open_lines": 0, "minutes": 0}


def test_a_voices_review_needs_groups(catalog):
    repo, record, _ = catalog
    data = json.loads(record.read_text())
    data.pop("voice_groups")
    record.write_text(json.dumps(data))
    with pytest.raises(review.ReviewError, match="no voice groups"):
        start(repo, record)


# --- the session file ------------------------------------------------------------


def cli_in_new_process(repo, *argv):
    code = (f"import sys; sys.path.insert(0, {str(HERE)!r}); "
            "from pathlib import Path; from stenocli import cli; "
            f"sys.exit(cli.main({list(argv)!r}, Path({str(repo)!r})))")
    return subprocess.run([sys.executable, "-c", code], cwd=HERE.parent,
                          capture_output=True, text=True)


def test_a_session_survives_a_restart(catalog):
    """GIVEN a session started and acted on by one process
    WHEN another process reads it
    THEN every decision is there: the file is written on each action, not on exit
    THEN the session directory holds the session and its lock, nothing half-written
    THEN the catalog is untouched"""
    repo, record, _ = catalog
    assert cli_in_new_process(repo, "review", "start", relpath_of(repo, record)).returncode == 0
    done = cli_in_new_process(repo, "review", "rename", "3", "Moe, Max", "--new")
    assert done.returncode == 0, done.stderr
    status = review.status(repo)
    assert status["open"] and status["counts"]["rename"] == 1
    assert status["items"][2]["decision"] == {"action": "rename", "name": "Moe, Max"}
    assert sorted(p.name for p in review.session_path().parent.iterdir()) == [
        "session.json", "session.lock"], "a temp file was left beside the session"
    assert git(repo, "status", "--porcelain") == "", "the session touched the catalog"


def test_the_session_is_readable_only_by_this_user(catalog, tmp_path, monkeypatch):
    """Given a session directory that does not exist yet, when a review starts, then the
    directory holding what was said and decided is 0700."""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "fresh" / "review"))
    start(catalog[0], catalog[1])
    assert review.session_path().parent.stat().st_mode & 0o777 == 0o700


def test_only_one_session_is_open_at_a_time(catalog, capsys):
    repo, record, _ = catalog
    start(repo, record)
    review.act(repo, "1", "confirm")
    with pytest.raises(review.ReviewError) as err:
        start(repo, record)
    assert err.value.code == "session-open"
    assert cli.main(["review", "start", relpath_of(repo, record)], repo) == 1
    assert "already open" in capsys.readouterr().err
    assert review.status(repo)["counts"]["confirm"] == 1, "the open session was replaced"


def test_discard_leaves_the_repo_untouched(catalog):
    repo, record, _ = catalog
    head, before = git(repo, "rev-parse", "HEAD"), record.read_bytes()
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "3", "several")
    assert review.discard(repo)["open"] is False
    assert not review.session_path().exists()
    assert (git(repo, "rev-parse", "HEAD"), record.read_bytes()) == (head, before)
    assert git(repo, "status", "--porcelain") == ""
    with pytest.raises(review.ReviewError):
        review.discard(repo)


def test_bad_decisions_are_refused(catalog):
    repo, record, _ = catalog
    with pytest.raises(review.ReviewError) as err:
        review.act(repo, "1", "confirm")
    assert err.value.code == "no-session"
    start(repo, record)
    for args, code in [(("99", "confirm"), "unknown-item"),
                       (("2", "confirm"), "invalid"),        # V2: no suggestion to confirm
                       (("3", "confirm"), "invalid"),        # crosstalk: no name either
                       (("1", "shrug"), "invalid")]:
        with pytest.raises(review.ReviewError) as err:
            review.act(repo, *args)
        assert err.value.code == code
    with pytest.raises(review.ReviewError):
        review.undo(repo)


def test_concurrent_decisions_are_all_kept(catalog):
    """Given one session and many simultaneous decisions (a threadpool, a CLI, two tabs),
    when they land, then every one is in the log.

    Falsifier: a lost update — two writers reading the same file and the later write
    dropping the earlier one's decision.
    """
    import threading
    repo, record, _ = catalog
    start(repo, record)
    errors = []

    def decide(n):
        try:
            review.act(repo, "3", "reject" if n % 2 else "several")
        except Exception as exc:      # noqa: BLE001 - surfaced by the assert below
            errors.append(exc)

    threads = [threading.Thread(target=decide, args=(n,)) for n in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(review.load(repo)["actions"]) == 40


def test_a_corrupt_session_says_so_and_can_be_discarded(catalog):
    repo, _, _ = catalog
    review.session_path().parent.mkdir(parents=True, exist_ok=True)
    review.session_path().write_text('{"items": [')
    with pytest.raises(review.ReviewError) as err:
        review.status(repo)
    assert "corrupt" in str(err.value)
    assert review.discard(repo)["open"] is False
    assert not review.session_path().exists()


# --- commit ------------------------------------------------------------------------


def test_naming_voices_labels_their_lines_and_enrols_only_the_clips_heard_in_one_commit(catalog):
    """Given V1 confirmed as its suggestion, V2 named someone new and the crosstalk line
    marked several (after an undone reject), when committed, then every line of each voice
    is a human label, only the clips the reviewer heard became voiceprints, the record itself
    is not edited, and it is all one commit with a summary message.

    Falsifier: a voiceprint from a line nobody heard, or the crosstalk line taking its
    group's name.
    """
    repo, record, media = catalog
    rel = relpath_of(repo, record)
    head, before = git(repo, "rev-parse", "HEAD"), record.read_bytes()
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "2", "rename", "Moe, Max", new=True)
    review.act(repo, "3", "reject")
    review.undo(repo)
    review.act(repo, "3", "several")
    out = review.commit(repo, extractor=fake)
    msg = "review: 4 confirmed, 3 renamed, 1 several, 0 rejected, 4 voiceprints"
    assert out["message"] == msg and out["voiceprints"] == 4
    assert (out["stale"], out["not_enrolled"], out["changed_records"]) == ([], [], [])
    assert git(repo, "rev-list", "--count", f"{head}..HEAD") == "1"
    assert git(repo, "log", "-1", "--format=%s") == msg and git(repo, "status", "--porcelain") == ""
    assert not review.session_path().exists() and record.read_bytes() == before

    segs = segments(record)
    assert names(record) == ["Roe, Rick"] * 4 + ["Moe, Max"] * 2 + [None, "Poe, Pat", "Moe, Max"]
    assert label(segs[6]) == spk(None, verdict="several")
    assert [segs[i]["speaker"].get("via") for i in (0, 1, 2, 3, 8)] == [None, "group", None, "group", "group"]
    assert segs[0]["speaker"]["prior"] == {"suggestion": RICK}, "what automation had said"
    text = steno.to_txt(joined(record))
    assert "[Roe, Rick] said at 3" in text and "[Moe, Max] said at 12" in text
    spans = {p["name"]: [(v["from"]["start"], v["from"]["end"]) for v in p["voiceprints"] if "from" in v]
             for p in speakers.load_profiles(repo).values()}
    assert spans == {"Roe, Rick": [(0, 3), (6, 9)], "Moe, Max": [(12, 15), (15, 18)]}
    assert speakers.load_profiles(repo)["roe-rick"]["voiceprints"][1]["from"] == {
        "recording": media.name, "record": rel, "start": 0, "end": 3}


def test_a_mixed_group_splits_into_its_lines_and_undo_takes_them_back(catalog):
    """Given a group that sounds like two people, when the reviewer says several, then its
    lines become one item each and the group labels nothing; undo removes them again."""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    start(repo, record)
    after = review.act(repo, f"{rel}@V2", "several")
    assert [i["index"] for i in after["items"] if i["kind"] == "split"] == [4, 5], "8 is under a second"
    review.act(repo, f"{rel}#4", "rename", "Moe, Max", new=True)
    out = review.commit(repo, extractor=fake)
    assert names(record)[4:6] == ["Moe, Max", None] and out["counts"]["rename"] == 1
    start(repo, record)
    review.act(repo, f"{rel}@V1", "several")
    assert any(i["kind"] == "split" for i in review.status(repo)["items"])
    review.undo(repo)
    assert not any(i["kind"] == "split" for i in review.status(repo)["items"])


def test_without_the_model_the_labels_commit_and_enrolment_is_deferred(catalog):
    repo, record, _ = catalog
    start(repo, record)
    review.act(repo, "1", "confirm")
    out = review.commit(repo, extractor=missing_model)
    assert out["voiceprints"] == 0 and out["commit"]
    assert [(m["name"], m["reason"].split(":")[0]) for m in out["not_enrolled"]] == [
        ("Roe, Rick", "model-unavailable")] * 2
    assert out["message"].endswith("0 voiceprints (2 not enrolled)")
    assert names(record)[:4] == ["Roe, Rick"] * 4


def test_a_record_changed_since_start_is_merged_not_clobbered(catalog):
    """Given the record changed mid-session (a line re-transcribed, another machine's human
    naming the crosstalk line), when committed, then those two lines are left alone as stale
    and every other decision lands.

    Falsifier: the re-transcribed line labelled with words it no longer has.
    """
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "3", "rename", "Moe, Max", new=True)
    data = json.loads(record.read_text())
    data["segments"][1]["text"] = " re-transcribed"
    record.write_text(json.dumps(data))
    steno.commit(repo, [record], "transcribe: again")
    other_machine_labels(repo, rel, 6, segments(record)[6], "Poe, Pat")

    out = review.commit(repo, extractor=missing_model)
    assert out["changed_records"] == [rel]
    assert sorted(out["stale"]) == [f"{rel}#1", f"{rel}#6"]
    assert names(record)[:7] == ["Roe, Rick", None, "Roe, Rick", "Roe, Rick", None, None, "Poe, Pat"]


def test_committed_labels_survive_a_voice_pass_rerun_and_are_not_asked_again(catalog):
    """Given a committed review, when the voice pass re-runs, then every named line still
    reads its human label, and a new session does not ask about a voice already named."""
    repo, record, media = catalog
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.commit(repo, extractor=missing_model)
    voices.analyze(media, record, repo, {}, factory=fake,
                   diarizer=lambda wav, config: [(0.0, 12.5, "a"), (12.5, 30.0, "b")])
    assert names(record)[:4] == ["Roe, Rick"] * 4
    regrouped = json.loads(record.read_text())["voice_groups"]
    assert set(regrouped) == {"V1", "V2"}
    asked = [i.get("group") for i in review.queue_voices(repo, relpath_of(repo, record)) if i["kind"] == "group"]
    assert asked == ["V2"], "the voice whose lines are all named is not asked about"


# --- CLI and API -----------------------------------------------------------------


def test_the_cli_walks_a_session(catalog, capsys):
    repo, record, media = catalog
    rel = relpath_of(repo, record)
    assert cli.main(["review", "status"], repo) == 0
    assert "no review session open" in capsys.readouterr().out
    assert cli.main(["review", "start", rel], repo) == 0
    assert cli.main(["review", "confirm", "1"], repo) == 0
    out = capsys.readouterr().out
    assert "V1: sounds like Roe, Rick (0.8)" in out and "confirm Roe, Rick" in out
    assert "3 item(s): 1 confirm, 2 pending" in out
    assert cli.main(["review", "reject", "3"], repo) == 0
    capsys.readouterr()
    assert cli.main(["review", "undo", "--json"], repo) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["reject"] == 0
    assert cli.main(["review", "several", "3"], repo) == 0
    media.unlink()           # enrolment deferred, so the CLI never loads the real model
    assert cli.main(["review", "commit"], repo) == 0
    out = capsys.readouterr().out
    assert "review: 4 confirmed, 0 renamed, 1 several, 0 rejected, 0 voiceprints" in out
    assert "not enrolled: Roe, Rick" in out and "media-absent" in out and "  commit " in out
    assert cli.main(["review", "start", rel], repo) == 0
    assert cli.main(["review", "discard"], repo) == 0
    assert "(discarded)" in capsys.readouterr().out


def api(repo):
    # X-Steno: the header steno's own page sends on writes (the API refuses them without).
    return TestClient(create_app(repo), base_url="http://127.0.0.1", headers={"X-Steno": "1"})


def test_the_api_is_the_same_session(catalog, capsys):
    """Given the Review screen's routes, when driven through a session, then each returns
    what `steno review ... --json` prints, and errors carry the library's code."""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    client = api(repo)
    assert client.get("/api/review").json()["open"] is False
    assert client.post("/api/review/commit").status_code == 404
    assert client.get("/api/review/voices").json()[0]["record"] == rel
    started = client.post("/api/review", json={"record": rel})
    assert started.status_code == 200 and len(started.json()["items"]) == 3
    assert client.post("/api/review", json={"record": rel}).status_code == 409
    acted = client.post("/api/review/actions", json={"item": "3", "action": "several",
                                                           "name": "ignored"})
    assert acted.json()["items"][2]["decision"] == {"action": "several", "name": None}
    assert client.post("/api/review/actions",
                       json={"item": "nope", "action": "reject"}).status_code == 404
    assert client.post("/api/review/actions",
                       json={"item": "1", "action": "confirm", "name": ""}).json()[
        "items"][0]["decision"]["name"] == "Roe, Rick"
    assert client.post("/api/review/undo").status_code == 200

    assert cli.main(["review", "status", "--json"], repo) == 0
    assert client.get("/api/review").json() == json.loads(capsys.readouterr().out)

    done = client.post("/api/review/commit").json()
    assert done["message"].startswith("review: 0 confirmed, 0 renamed, 1 several")
    assert segments(record)[6]["speaker"]["verdict"] == "several"
    client.post("/api/review", json={"record": rel})
    assert client.delete("/api/review").json()["open"] is False
    assert client.delete("/api/review").status_code == 404


# --- any line, not just the queue (the Transcript screen) ------------------------


def test_any_line_joins_the_session_and_opens_one_if_needed(catalog):
    """GIVEN no session
    WHEN a line is named by its id
    THEN a session opens holding just that line as a `picked` item
    THEN naming it again by number or id does not add it twice
    THEN the catalog is untouched until commit, which lands the human label

    Falsifier: a `no-session` error, the item missing, or it added twice.
    """
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    out = review.act(repo, f"{rel}#1", "rename", "Moe, Max", new=True)
    assert [(i["kind"], i["id"], i["n"]) for i in out["items"]] == [("picked", f"{rel}#1", 1)]
    assert out["items"][0]["decision"] == {"action": "rename", "name": "Moe, Max"}
    assert len(review.act(repo, "1", "rename", "Moe, Max")["items"]) == 1
    assert len(review.act(repo, f"{rel}#6", "several")["items"]) == 2
    assert git(repo, "status", "--porcelain") == "", "the session touched the catalog"

    out = review.commit(repo, extractor=missing_model)
    assert out["counts"]["rename"] == 1 and out["stale"] == []
    assert label(segments(record)[1]) == spk("Moe, Max")


def test_a_picked_line_in_a_record_changed_since_is_merged(catalog):
    """GIVEN a picked line whose record the voice pass then regroups
    WHEN the session is committed
    THEN the record is reported changed, and the human label and the regroup both stand"""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    review.act(repo, f"{rel}#1", "rename", "Moe, Max", new=True)
    data = json.loads(record.read_text())
    data["segments"][3]["voice_group"] = "V2"
    record.write_text(json.dumps(data))
    steno.commit(repo, [record], "voices: again")
    out = review.commit(repo, extractor=missing_model)
    assert out["changed_records"] == [rel]
    segs = segments(record)
    assert label(segs[1]) == spk("Moe, Max") and segs[3]["voice_group"] == "V2"


def other_machine_labels(repo, rel, index, seg, name, machine="other-pc"):
    """What another machine's review leaves behind: its own overlay file, synced in."""
    path = labels.path(repo, machine)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(labels.dumps({"labels": {f"{rel}#{index}": labels.entry(
        seg, spk(name), 4102444800)}, "aliases": {}}))


def test_a_human_label_can_be_corrected_by_a_human(catalog):
    """Given a line a human already labelled, when picked and renamed, then the new human
    label lands (a correction, not a race); another human's change meanwhile — here another
    machine's overlay — is still stale."""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    review.act(repo, f"{rel}#7", "rename", "Moe, Max", new=True)
    assert review.commit(repo, extractor=missing_model)["stale"] == []
    assert label(segments(record)[7]) == spk("Moe, Max")

    review.act(repo, f"{rel}#7", "rename", "Roe, Rick")
    other_machine_labels(repo, rel, 7, segments(record)[7], "Poe, Pat")
    assert review.commit(repo, extractor=missing_model)["stale"] == [f"{rel}#7"]
    assert label(segments(record)[7]) == spk("Poe, Pat")


def test_the_newest_decision_is_the_one_made_last_not_committed_last(catalog):
    """Given a line decided here, then decided differently on another machine before this
    session is committed, when the other machine's decision syncs in after the commit, then
    readers show it: an overlay entry is stamped with when (and where) the human decided,
    not when it landed.

    Falsifier: the commit's clock stamping the older decision as the newer one.
    """
    import time
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    seg = segments(record)[6]
    review.act(repo, f"{rel}#6", "rename", "Moe, Max", new=True)
    decided = review.load(repo)["actions"][-1]["at"]
    time.sleep(1.5)
    review.commit(repo, extractor=missing_model)
    path = labels.path(repo, "other-pc")          # decided at +1s, synced in only now
    path.write_text(labels.dumps({"labels": {f"{rel}#6": labels.entry(
        seg, spk("Poe, Pat"), decided + 1)}, "aliases": {}}))
    assert label(segments(record)[6]) == spk("Poe, Pat")
    mine = labels.read(repo)["labels"][f"{rel}#6"]
    assert (mine["at"], mine["by"]) == (decided, steno.machine_id())


def test_a_rename_meanwhile_does_not_make_a_decision_stale(catalog):
    """Given a correction to a human label in an open session, when that person is renamed
    before the commit, then the correction still lands: the label it replaces changed only
    by the rename, which is not another human deciding the line."""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    review.act(repo, f"{rel}#7", "rename", "Moe, Max", new=True)
    speakers.rename(repo, "Poe, Pat", "Poe, Patricia")
    assert review.commit(repo, extractor=missing_model)["stale"] == []
    assert label(segments(record)[7]) == spk("Moe, Max")


def test_a_bad_segment_id_is_refused_and_opens_nothing(catalog):
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    for bad in (f"{rel}#99", f"{rel}#x", "../../etc/passwd.json#0", "nope.json#0"):
        with pytest.raises(review.ReviewError) as err:
            review.act(repo, bad, "reject")
        assert err.value.code == "unknown-item", bad
    assert not review.session_path().exists()
    start(repo, record)
    with pytest.raises(review.ReviewError) as err:
        review.act(repo, f"{rel}#1", "shrug")
    assert err.value.code == "invalid"


def test_names_are_profiles_the_session_and_the_record(catalog, capsys):
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    assert review.names(repo) == ["Roe, Rick"]
    data = json.loads(record.read_text())
    data["speakers"] = [{"name": "Doe, Jane", "segments": 3}]
    record.write_text(json.dumps(data))
    review.act(repo, f"{rel}#6", "rename", "Moe, Max", new=True)
    assert review.names(repo, rel) == ["Doe, Jane", "Moe, Max", "Roe, Rick"]
    client = api(repo)
    assert client.get("/api/review/names", params={"record": rel}).json() == review.names(repo, rel)
    assert client.get("/api/review/names", params={"record": "nope.json"}).status_code == 404
    assert cli.main(["review", "names", "--record", rel], repo) == 0
    assert capsys.readouterr().out.splitlines() == ["Doe, Jane", "Moe, Max", "Roe, Rick"]


def test_a_typed_name_becomes_the_known_spelling_and_a_new_one_must_say_so(catalog, capsys):
    """Given a name typed with other case, spacing or punctuation, when stored, then it is
    the known spelling; a name steno has never seen needs `new`, and then any shape goes.

    Falsifier: "roe  RICK" or "Rick Roe" stored as typed — a second identity beside
    "Roe, Rick"; or "Nadine L" refused for its one-letter surname.
    """
    repo, record, _ = catalog
    start(repo, record)
    assert review.act(repo, "3", "rename", " roe  RICK ")["items"][2]["decision"][
        "name"] == "Roe, Rick"
    assert review.act(repo, "3", "rename", "Rick Roe")["items"][2]["decision"][
        "name"] == "Roe, Rick", "the other order is the same person"
    for name, new in (("Zed, Zoe", False), ("Zed " + "Z" * 120, True)):
        with pytest.raises(review.ReviewError) as err:
            review.act(repo, "3", "rename", name, new=new)
        assert err.value.code == "invalid", name
    assert review.act(repo, "3", "rename", "Nadine L", new=True)["items"][2]["decision"][
        "name"] == "Nadine L"
    assert review.act(repo, "3", "rename", "Zed, Zoe", new=True)["items"][2]["decision"][
        "name"] == "Zed, Zoe"
    assert review.act(repo, "3", "rename", "zed zoe")["items"][2]["decision"][
        "name"] == "Zed, Zoe", "once used in the session, it is known"
    assert cli.main(["review", "rename", "3", "Yu, Yan"], repo) == 1
    assert "--new" in capsys.readouterr().err
    assert cli.main(["review", "rename", "3", "Yu, Yan", "--new"], repo) == 0
    client = api(repo)
    assert client.post("/api/review/actions", json={"item": "3", "action": "rename",
                                                    "name": "Xi, Xan"}).status_code == 400
    assert client.post("/api/review/actions", json={"item": "3", "action": "rename",
                                                    "name": "Xi, Xan", "new": True}).json()[
        "items"][2]["decision"]["name"] == "Xi, Xan"


# --- commit is all or nothing, and safe to repeat -------------------------------------


def test_a_failed_commit_changes_nothing_and_a_retry_lands_once(catalog):
    """Given a data repo whose pre-commit hook fails, when a session is committed, then
    nothing is written or staged and the session is kept; when the hook is gone and it is
    committed again, it lands as one commit with every decision counted, none stale.

    Falsifier: a retry that finds its own earlier writes and calls them stale, or orphan
    staged files from the failed attempt.
    """
    repo, record, _ = catalog
    head = git(repo, "rev-parse", "HEAD")
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "3", "several")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho refused >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(review.ReviewError) as err:
        review.commit(repo, extractor=fake)
    assert err.value.code == "commit-failed" and "refused" in str(err.value)
    assert review.session_path().exists(), "the session is the only copy of the work"
    assert git(repo, "status", "--porcelain") == "" and git(repo, "rev-parse", "HEAD") == head

    hook.unlink()
    out = review.commit(repo, extractor=fake)
    assert git(repo, "rev-list", "--count", f"{head}..HEAD") == "1"
    assert (out["counts"]["confirm"], out["counts"]["several"], out["voiceprints"],
            out["stale"]) == (4, 1, 2, [])
    assert not review.session_path().exists()


def test_a_commit_killed_after_writing_its_files_is_completed_by_the_retry(catalog):
    """Given a review commit whose process is killed (SIGKILL, no rollback) after it wrote
    the overlay and profile but before git committed them, when committed again, then the
    retry commits every file the first attempt left behind and the tree is clean.

    Falsifier: `labels/<machine>.json` left untracked while the retry reports success —
    the retry finds its decisions already on disk, so nothing looks "changed" to write.
    """
    repo, record, _ = catalog
    head = git(repo, "rev-parse", "HEAD")
    start(repo, record)
    review.act(repo, "1", "confirm")
    hook = repo / ".git" / "hooks" / "pre-commit"
    # the hook's parent is git; git's parent is the python running the commit
    hook.write_text('#!/bin/sh\nkill -9 "$(ps -o ppid= -p "$PPID" | tr -d " ")"\nexit 1\n')
    hook.chmod(0o755)
    script = ("import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]\n"
              "from steno import review; from test_speakers import FakeExtractor\n"
              "review.commit(sys.argv[3], extractor=lambda: FakeExtractor([1.0, 0.0, 0.0]))")
    died = subprocess.run([sys.executable, "-c", script, str(HERE), str(HERE.parent),
                           str(repo)], capture_output=True, text=True)
    assert died.returncode == -9, died.stderr
    assert "labels/" in git(repo, "status", "--porcelain"), "the kill left files behind"

    hook.unlink()
    out = review.commit(repo, extractor=fake)
    assert out["commit"] and out["stale"] == []
    assert git(repo, "status", "--porcelain") == ""
    committed = git(repo, "show", "--name-only", "--format=", "HEAD").split()
    assert f"labels/{steno.machine_id()}.json" in committed
    assert git(repo, "rev-list", "--count", f"{head}..HEAD") == "1"


def test_a_decision_already_landed_counts_as_applied(catalog):
    """Given a commit that landed but whose session survived (a crash before the delete),
    when committed again, then its decisions count as applied, none stale, and nothing
    new is committed."""
    repo, record, _ = catalog
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "3", "reject")
    saved = review.session_path().read_bytes()
    first = review.commit(repo, extractor=fake)
    review.session_path().write_bytes(saved)
    again = review.commit(repo, extractor=fake)
    assert again["counts"] == first["counts"] and again["stale"] == []
    assert again["commit"] is None and again["voiceprints"] == 2, "enrolment is idempotent"


# --- enrolment from the other machine's media, and later ----------------------------------


@pytest.fixture
def pc_meeting(catalog, tmp_path, monkeypatch):
    """The catalog plus a PC recording whose media only the fake PC (tests/fake_ssh.py)
    holds, reachable as `fakepc`."""
    import os
    import shutil
    from test_clips import PC, PC_MEDIA, obs_recording
    repo, _, _ = catalog
    drive = tmp_path / "pc"
    (drive / "D" / "rec").mkdir(parents=True)
    obs_recording(drive / "D" / "rec" / PC_MEDIA.rsplit("\\", 1)[1])
    config = repo / "config" / f"{steno.machine_id()}.json"
    config.write_text(json.dumps({**json.loads(config.read_text()),
                                  "media_hosts": {PC: "fakepc"}}))
    record = steno.record_path(repo, PC, PC_MEDIA)
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"text": "", "media": "present", "segments": [
        {"start": 1, "end": 4, "text": " far end"}, {"start": 4, "end": 5.5, "text": " me"}]}))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a pc meeting")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_ssh = bin_dir / "ssh"
    fake_ssh.write_text(f"#!{sys.executable}\n" + (HERE / "fake_ssh.py").read_text("utf-8"))
    fake_ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_PC_ROOT", str(drive))
    assert shutil.which("ssh") == str(fake_ssh)
    return repo, record


def test_a_pc_meeting_enrols_from_its_mix_fetched_over_ssh(pc_meeting):
    """Given lines of a PC meeting named on this machine, when committed, then each
    voiceprint is embedded from the PC's all-track mix fetched over ssh.

    Falsifier: `media-not-here` (PC meetings never enrol).
    """
    repo, record = pc_meeting
    rel = relpath_of(repo, record)
    review.act(repo, f"{rel}#0", "rename", "Poe, Pat", new=True)
    review.act(repo, f"{rel}#1", "rename", "Doe, Jane", new=True)
    out = review.commit(repo, extractor=fake)
    assert out["voiceprints"] == 2 and out["not_enrolled"] == []
    pat = speakers.load_profiles(repo)["poe-pat"]["voiceprints"]
    assert [v["from"] for v in pat] == [{"recording": "call & 100%PATH% ^x.mkv",
                                         "record": rel, "start": 1, "end": 4}]


def test_deferred_enrolments_are_made_later_and_only_once(pc_meeting, capsys):
    """Given labels committed while the model was missing, when enrol-deferred runs, then
    their voiceprints are added in one commit; run again, it adds nothing."""
    repo, record = pc_meeting
    rel = relpath_of(repo, record)
    review.act(repo, f"{rel}#0", "rename", "Poe, Pat", new=True)
    review.act(repo, "1", "several")
    assert review.commit(repo, extractor=missing_model)["voiceprints"] == 0
    head = git(repo, "rev-parse", "HEAD")
    out = review.enrol_deferred(repo, extractor=fake)
    assert out["voiceprints"] == 1 and out["commit"] and out["not_enrolled"] == []
    assert git(repo, "rev-list", "--count", f"{head}..HEAD") == "1"
    assert review.enrol_deferred(repo, extractor=fake)["commit"] is None
    assert cli.main(["review", "enrol-deferred"], repo) == 0
    assert "enrolled 0 deferred voiceprints" in capsys.readouterr().out


def test_a_voice_named_in_this_session_is_suggested_on_the_next_lines(catalog):
    """Given a voice named a moment ago, not committed yet, when the next overlapping line is
    shown, then it is suggested as that person, from this session, confidently; before any
    name, the closest voice in the library is shown, marked not confident.

    Falsifier: suggestions that only appear after Done, so review never gets easier as it goes.
    """
    repo, record, _ = catalog
    start(repo, record)
    cache = {}
    weak = review.suggest(repo, "3", fake, cache)
    assert weak is not None and (weak["name"], weak["confident"]) == ("Roe, Rick", False), \
        "the closest is shown however far, never as confident"
    review.act(repo, "2", "rename", "Moe, Max", new=True)
    hint = review.suggest(repo, "3", fake, cache)
    assert hint is not None and (hint["name"], hint["source"], hint["confident"]) == ("Moe, Max", "session", True)
    assert hint["score"] == 1.0 and hint["margin"] == 1.0
    assert not speakers.profile_path(repo, "Moe, Max").exists(), "nothing is saved by suggesting"
    with pytest.raises(review.ReviewError):
        review.suggest(repo, "99", fake, cache)
    assert review.suggest(repo, "3", missing_model, {}) is None, "no model: no suggestion, no exit"


def test_a_recognised_voice_reads_as_a_marked_guess_and_never_as_a_name(catalog):
    """Given a grouped recording whose V1 the library recognises (Rick) and whose V2 it does
    not, when it is rendered, then V1's unnamed lines read "[probably Roe, Rick, unconfirmed]"
    in every format, recall and the transcript API, and the named line, crosstalk and V2 do
    not; and review still asks about V1, since a guess is not a name.

    Falsifier: a guess rendered like "[Roe, Rick] ", or one that counts as named in review.
    """
    from steno import browse, embed
    repo, record, _ = catalog
    data = joined(record)
    lines = steno.to_txt(data).splitlines()
    assert lines[0] == "[probably Roe, Rick, unconfirmed] said at 0"
    assert lines[4] == "said at 12", "V2 has no suggestion"
    assert lines[6] == "said at 18", "crosstalk belongs to no one voice"
    assert lines[7] == "[Poe, Pat] said at 21", "a person's name wins"
    for fmt in ("srt", "vtt", "tsv"):
        assert "[probably Roe, Rick, unconfirmed] said at 3" in steno.FORMATS[fmt](data)
    groups = data["voice_groups"]
    assert embed._said(data["segments"][1], groups) == "[probably Roe, Rick, unconfirmed] said at 3"
    assert embed._said(data["segments"][7], groups) == "[Poe, Pat] said at 21"
    page = browse.transcript(repo, relpath_of(repo, record))
    assert page is not None
    shown = page["lines"]
    assert [ln["probable"] for ln in shown[:2]] == ["Roe, Rick"] * 2 and shown[0]["speaker"] is None
    assert shown[7]["probable"] is None
    assert any(i.get("group") == "V1" for i in review.queue_voices(repo, relpath_of(repo, record)))


def test_an_unknown_person_is_answered_once_and_never_asked_again(catalog):
    """Given a crosstalk line nobody can name, when answered "unknown" and committed, then it
    is a human verdict with no name, renders with no prefix, enrols nothing, and a new session
    on the recording does not offer it again.

    Falsifier: an unnamed line coming back in every session, or "unknown" enrolling a voice.
    """
    repo, record, _ = catalog
    start(repo, record)
    review.act(repo, "3", "unknown", "ignored")
    out = review.commit(repo, extractor=fake)
    assert out["counts"]["unknown"] == 1 and out["voiceprints"] == 0
    assert out["message"] == "review: 0 confirmed, 0 renamed, 0 several, 0 rejected, 1 unknown, 0 voiceprints"
    assert label(segments(record)[6]) == spk(None, verdict="unknown")
    assert "[unknown person] said at 18" in steno.to_txt(joined(record))
    assert all(i["kind"] != "crosstalk" for i in review.queue_voices(repo, relpath_of(repo, record)))


def test_a_recording_reset_takes_back_this_machines_names_and_voiceprints(catalog, capsys):
    """Given a committed review of a recording (and another machine's name on one of its
    lines), when it is reset, then this machine's names and the voiceprints it took from the
    recording go in one commit, the other machine's name stays, and every voice is to name
    again; refused while a session holds the recording."""
    repo, record, _ = catalog
    rel = relpath_of(repo, record)
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "2", "rename", "Moe, Max", new=True)
    review.commit(repo, extractor=fake)
    other_machine_labels(repo, rel, 6, segments(record)[6], "Poe, Pat")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the other machine's review, synced in")
    start(repo, record)
    with pytest.raises(review.ReviewError) as err:
        review.reset(repo, rel)
    assert err.value.code == "session-open"
    review.discard(repo)
    head = git(repo, "rev-parse", "HEAD")
    assert cli.main(["review", "reset", rel], repo) == 0
    assert "8 names and 4 voiceprints taken back" in capsys.readouterr().out
    assert git(repo, "rev-list", "--count", f"{head}..HEAD") == "1" and git(repo, "status", "--porcelain") == ""
    assert names(record) == [None] * 6 + ["Poe, Pat", None, None], "7 was in the record itself"
    assert all(not p["voiceprints"] or all((v.get("from") or {}).get("record") != rel for v in p["voiceprints"])
               for p in speakers.load_profiles(repo).values())
    assert [i.get("group") for i in review.queue_voices(repo, rel) if i["kind"] == "group"] == ["V1", "V2"]
    assert api(repo).post("/api/review/reset", json={"record": rel}).json()["labels"] == 0


def test_a_moved_recording_resets_the_names_and_voiceprints_it_had_before_the_move(catalog):
    """Given a reviewed recording that moved to the PC (the PC adopted it, the old record is
    gone), when the moved copy is reset here, then the names adopt copied into the PC's
    record and the voiceprints taken under the old path all go, without writing the PC's
    record; a second reset finds nothing.

    Falsifier: any name or voiceprint left, or a change to the PC's record file.
    """
    repo, record, media = catalog
    start(repo, record)
    review.act(repo, "1", "confirm")
    review.act(repo, "2", "rename", "Moe, Max", new=True)
    review.commit(repo, extractor=fake)
    old = relpath_of(repo, record)
    moved = steno.adopt(repo, "desktop-pc", media.with_name("moved") / media.name, "d1", old, "present")
    record.unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "moved to the PC; the old record consolidated away")
    rel, pc_bytes = relpath_of(repo, moved), moved.read_bytes()
    assert set(names(moved)) == {"Roe, Rick", "Moe, Max", "Poe, Pat", None}

    out = review.reset(repo, rel)
    assert (out["labels"], out["voiceprints"]) == (8, 4)
    assert names(moved) == [None] * 9 and moved.read_bytes() == pc_bytes
    assert not any(v for p in speakers.load_profiles(repo).values() for v in p["voiceprints"]
                   if (v.get("from") or {}).get("recording") == media.name)
    assert review.reset(repo, rel)["labels"] == 0


def test_an_unnamed_voice_gets_a_placeholder_that_numbers_on_and_renames_later(catalog):
    """Given a voice nobody can name, when it is given steno's placeholder, then it is
    "Unnamed voice Agnes", the next is Boris even before Done, it enrols like a person, and
    a rename to a real name reaches every line.

    Falsifier: a placeholder refused as not a name, or two voices given the same number.
    """
    repo, record, _ = catalog
    start(repo, record)
    first = review.placeholder(repo)
    assert first == "Unnamed voice Agnes"
    review.act(repo, "2", "rename", first, new=True)
    assert review.placeholder(repo) == "Unnamed voice Boris", "past the open session's"
    review.commit(repo, extractor=fake)
    assert names(record)[4:6] == ["Unnamed voice Agnes"] * 2
    assert speakers.load_profiles(repo)["unnamed-voice-agnes"]["voiceprints"]
    assert review.placeholder(repo) == "Unnamed voice Boris"
    from steno import actions
    actions.rename_person(repo, "Unnamed voice Agnes", "Zed, Zoe", new_person=True)
    assert names(record)[4:6] == ["Zed, Zoe"] * 2
    assert review.placeholder(repo) == "Unnamed voice Boris", "never reused: the old name is an alias now"
    assert speakers.is_placeholder("Unnamed voice 3") and not speakers.is_placeholder("Agnes Gray")


def test_someone_said_not_to_be_in_the_recording_is_never_suggested_in_it(catalog):
    """Given Rick as the closest match for a line, when the reviewer says he is not in this
    recording, then he is no longer suggested; taking it back brings him back.

    Falsifier: a person from another team suggested over and over in a meeting they were
    never in.
    """
    repo, record, _ = catalog
    start(repo, record)
    assert (review.suggest(repo, "3", fake, {}) or {}).get("name") == "Roe, Rick"
    out = review.not_here(repo, "Roe, Rick")
    assert out["not_here"] == ["Roe, Rick"]
    assert review.suggest(repo, "3", fake, {}) is None, "nobody else to compare with"
    review.act(repo, "2", "rename", "Moe, Max", new=True)
    assert (review.suggest(repo, "3", fake, {}) or {}).get("name") == "Moe, Max"
    assert review.not_here(repo, "Roe, Rick", here=True)["not_here"] == []
    assert api(repo).post("/api/review/not-here", json={"name": "Moe, Max"}).json()["not_here"] == ["Moe, Max"]
