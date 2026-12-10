"""Writes that must not go wrong: what a record from the peer may aim at, whose record a
machine may change, a speaker pass racing a person, commits that fail, concurrent writers
of one file, and input that would smuggle a second line into a list file.

Real temp repos, real git, real ffmpeg. Stand-ins: the embedding model (FakeExtractor),
the video's name reads for enrolment (speakers.observe: the OCR boundary), and a hook
that fires while a sweep reads its retry sentinel.
"""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import steno  # noqa: E402
from steno import actions, catalog, review, speakers, state, sweeper, voices  # noqa: E402
from steno.api import create_app  # noqa: E402
from stenocli import cli  # noqa: E402
from test_api import OWN  # noqa: E402
from test_cli import write_record  # noqa: E402
from test_speakers import FakeExtractor, meeting, meeting_record  # noqa: E402
from test_sweep import build_repo, make_playable  # noqa: E402

ME = steno.machine_id()


def client(repo, **kwargs):
    return TestClient(create_app(repo, **kwargs), base_url="http://127.0.0.1")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def dirty(repo):
    """Tracked files changed or staged and not committed."""
    return git(repo, "status", "--porcelain", "--untracked-files=no")


def rel_of(repo, media):
    return steno.paths.relpath_of(repo, steno.record_path(repo, ME, media))


def fake():
    return FakeExtractor([1.0, 0.0, 0.0])


def missing_model():
    raise SystemExit("speaker model missing")


def wait(api, job):
    deadline = time.monotonic() + 60
    while True:
        now = api.get("/api/job").json()
        if now["id"] == job["id"] and now["state"] != "running":
            return now
        assert time.monotonic() < deadline, now
        time.sleep(0.05)


# --- a record from the peer aims only at a recording under a watched root ------------------


@pytest.mark.parametrize("victim", ["outside/victim.mkv", "media/notes.txt"])
def test_delete_refuses_a_record_whose_file_is_not_a_recording_under_a_root(swept, victim):
    """GIVEN a record of this machine's naming a file outside every root, or a file under
    a root that is not a media file (records arrive over git from the peer)
    WHEN the page deletes it, typing its name
    THEN it is refused 409 outside-roots
    THEN the file is still there"""
    repo, media = swept
    target = media.parent / victim
    target.parent.mkdir(exist_ok=True)
    target.write_text("precious")
    write_record(repo, steno.record_relpath(ME, target), media="present")
    got = client(repo).post("/api/delete", headers=OWN,
                            json={"record": rel_of(repo, target), "confirm": target.name})
    assert (got.status_code, got.json()["detail"]["reason"]) == (409, "outside-roots")
    assert target.read_text() == "precious"


@pytest.mark.parametrize("smuggled", ["%2F", "%5C", "%2E%2E"])
def test_a_record_name_cannot_decode_to_a_path_elsewhere(swept, tmp_path, smuggled):
    """GIVEN a record whose name encodes a separator or `..` inside one component,
    decoding to a file outside the watched root
    WHEN the page asks what it may do with it, then deletes it
    THEN it has no media path, the delete is refused, and the file is still there"""
    repo, media = swept
    victim = tmp_path / "victim.mkv"
    victim.write_text("precious")
    parts = steno.record_relpath(ME, media / "x.mkv")[:-len("x.mkv.json")]
    if smuggled == "%2E%2E":
        rel = f"{parts}%2E%2E/victim.mkv.json"
    else:
        rel = f"{parts}..{smuggled}victim.mkv.json"
    write_record(repo, rel, media="present")
    api = client(repo)
    assert api.get("/api/actions", params={"record": rel}).json()["media_path"] is None
    got = api.post("/api/delete", headers=OWN, json={"record": rel, "confirm": "victim.mkv"})
    assert got.status_code in (400, 409) and victim.read_text() == "precious"


@pytest.mark.skipif(sys.platform != "darwin", reason="the Trash is macOS's")
def test_delete_on_a_mac_moves_the_file_to_the_trash_under_a_free_name(swept, tmp_path,
                                                                     monkeypatch):
    """GIVEN a recording, and a file of the same name already in the user's Trash
    WHEN the page deletes it
    THEN it is in the Trash under a free name, with its bytes, and the other is untouched
    THEN the answer says where it went"""
    repo, media = swept
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("STENO_TRASH")
    (home / ".Trash").mkdir(parents=True)
    (home / ".Trash" / "a.mp4").write_text("an older a.mp4")
    data = (media / "a.mp4").read_bytes()
    got = client(repo).post("/api/delete", headers=OWN,
                            json={"record": rel_of(repo, media / "a.mp4"), "confirm": "a.mp4"})
    assert got.status_code == 200, got.text
    assert not (media / "a.mp4").exists()
    assert Path(got.json()["trash"]).parent == home / ".Trash"
    assert Path(got.json()["trash"]).read_bytes() == data
    assert (home / ".Trash" / "a.mp4").read_text() == "an older a.mp4"


@pytest.mark.skipif(sys.platform != "darwin", reason="the Trash is macOS's")
def test_delete_of_a_file_on_another_volume_uses_that_volumes_trash(tmp_path):
    """GIVEN a file on another volume (a fake resolver names its Trash), whose Trash does not
    exist yet
    GIVEN a second file of the same name
    WHEN both are discarded
    THEN both are in that volume's Trash, the second under a free name, with their bytes
    THEN the Trash was made private to the user (0700), and ~/.Trash got nothing"""
    home = Path(os.environ["STENO_TRASH"])
    before = set(home.iterdir())
    volume = tmp_path / "Volumes" / "Ext"
    (volume / "one").mkdir(parents=True)
    (volume / "two").mkdir()
    (volume / "one" / "m.mp4").write_text("first")
    (volume / "two" / "m.mp4").write_text("second")
    trash = volume / ".Trashes" / "501"
    on_ext = lambda media, home: trash          # noqa: E731

    got = [actions.discard(volume / d / "m.mp4", on_ext) for d in ("one", "two")]

    assert got == [trash / "m.mp4", trash / "m 1.mp4"]
    assert [g.read_text() for g in got] == ["first", "second"]
    assert trash.stat().st_mode & 0o777 == 0o700
    assert set(home.iterdir()) == before


@pytest.mark.skipif(sys.platform != "darwin", reason="the Trash is macOS's")
def test_delete_falls_back_to_the_home_trash_when_the_volume_trash_cannot_be_made(tmp_path):
    """GIVEN a file on another volume whose Trash cannot be created (a file is in the way)
    WHEN it is discarded
    THEN it is in ~/.Trash ($STENO_TRASH) with its bytes"""
    (tmp_path / ".Trashes").write_text("not a directory")
    media = tmp_path / "fallback.mp4"
    media.write_text("keep me")

    got = actions.discard(media, lambda media, home: tmp_path / ".Trashes" / "501")

    assert got.parent == Path(os.environ["STENO_TRASH"])
    assert got.read_text() == "keep me" and not media.exists()


def test_the_volume_trash_is_none_on_the_home_volume_and_else_under_the_mount_root(tmp_path):
    """GIVEN a file on the same volume as the home Trash, and one on another device (/dev)
    WHEN each volume's Trash is resolved
    THEN the first has none: the home Trash is the right one
    THEN the other's is <its volume root>/.Trashes/<uid>"""
    media = tmp_path / "m.mp4"
    media.write_text("x")
    assert actions._volume_trash(media, tmp_path) is None
    trash = actions._volume_trash(media, Path("/dev"))
    assert trash is not None
    assert trash.name == str(os.getuid()) and trash.parent.name == ".Trashes"
    assert os.path.ismount(trash.parent.parent)
    assert media.is_relative_to(trash.parent.parent)


def test_a_record_name_round_trips_or_is_not_a_media_path(tmp_path):
    """GIVEN record names as record_relpath writes them, and crafted ones
    WHEN each is turned back into a media path
    THEN the written ones round-trip and the crafted ones are None"""
    repo = tmp_path
    for media in ("/home/j/x/clip.mkv", "D:/media/clip.mkv", "/Volumes/100% done.mkv"):
        rec = steno.records_dir(repo) / steno.record_relpath("m", media)
        assert steno.media_for_record(repo, rec, "m") == Path(media)
    for rel in ("m/home/a%2Fb.mkv.json", "m/home/%2E%2E/b.mkv.json", "m/a%5Cb.mkv.json",
                "m/home/%2E/b.mkv.json"):
        assert steno.media_for_record(repo, steno.records_dir(repo) / rel, "m") is None


# --- nothing outside records/, on every route that writes -----------------------------------


WRITE_ROUTES = [("post", "/api/drop", {}), ("post", "/api/delete", {"confirm": "example.json"}),
                ("post", "/api/ignore/record", {}), ("post", "/api/voices", {}),
                ("get", "/api/actions", {})]


@pytest.mark.parametrize("method,route,extra", WRITE_ROUTES)
@pytest.mark.parametrize("address", [
    "../config/example.json", "../../../../etc/x.json", "/etc/x.json",
    "mac/../../config/example.json", "\x00.json", "a\x00.mp4", "records/\x00/x.json"])
def test_no_write_route_acts_on_a_path_outside_records(swept, method, route, extra, address):
    """GIVEN a real .json beside records/ (the config), and addresses out of records/ or
    holding a NUL
    WHEN a route that writes is asked to act on one
    THEN it is not found
    THEN nothing was committed, the config is intact, and no job started"""
    repo, _ = swept
    example = repo / "config" / "example.json"
    example.write_text("{}")
    head = git(repo, "rev-parse", "HEAD")
    api = TestClient(create_app(repo, extractor=fake), base_url="http://127.0.0.1",
                     raise_server_exceptions=False)
    if method == "get":
        got = api.get(route, params={"record": address})
    else:
        got = api.post(route, headers=OWN, json={"record": address, **extra})
    assert got.status_code == 404, got.text
    assert git(repo, "rev-parse", "HEAD") == head and example.read_text() == "{}"
    assert api.get("/api/job").json() is None


# --- another machine's record ------------------------------------------------------------------


def test_the_cli_refuses_to_drop_another_machines_record(swept, capsys):
    """GIVEN another machine's record (its machine rewrites it; a delete here conflicts)
    WHEN `steno drop` is run on it
    THEN it exits non-zero and the record is still there, uncommitted to nothing"""
    repo, _ = swept
    theirs = write_record(repo, "pc-desktop/D/media/call.mkv.json", media="present")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "theirs")
    with pytest.raises(SystemExit) as refused:
        cli.main(["drop", str(theirs)], repo)
    assert refused.value.code not in (0, None)
    assert theirs.is_file() and git(repo, "log", "-1", "--format=%s") == "theirs"


# --- a voice pass racing a person ----------------------------------------------------------


@pytest.mark.parametrize("meanwhile", ["dropped", "re-transcribed", "marked-absent"])
def test_a_voice_pass_never_writes_back_over_a_change_made_during_it(tmp_path, meanwhile):
    """GIVEN a voice pass under way on a record
    WHEN the record is dropped, re-transcribed, or marked absent by the sweep meanwhile
    THEN the pass stops without writing
    THEN the change stands"""
    media = meeting(tmp_path / "call.mkv", 45)
    record = meeting_record(tmp_path, media)

    def diarizer(wav, config):
        if meanwhile == "dropped":
            record.unlink(missing_ok=True)
        elif meanwhile == "re-transcribed":
            data = json.loads(record.read_text())
            data["segments"][0]["text"] = " again"
            record.write_text(json.dumps(data))
        else:
            record.write_text(json.dumps({**json.loads(record.read_text()), "media": "absent"}))
        return [(0.0, 45.0, "0")]

    with pytest.raises(voices.RecordChanged):
        voices.analyze(media, record, tmp_path, {}, factory=fake, diarizer=diarizer)
    if meanwhile == "dropped":
        assert not record.exists()
    else:
        data = json.loads(record.read_text())
        assert "voice_groups" not in data
        assert data["media"] == "absent" if meanwhile == "marked-absent" else data["segments"][0]["text"] == " again"


def one_voice(wav, config):
    return [(0.0, 999.0, "0")]


def test_grouping_voices_from_the_page_commits_and_a_second_time_needs_force(swept, monkeypatch):
    """GIVEN this machine's recording
    WHEN the page groups its voices and the job finishes
    THEN the record has its groups in a `voices:` commit, with nothing left uncommitted
    WHEN asked again without force
    THEN it is refused as already grouped; with force it runs"""
    repo, media = swept
    monkeypatch.setattr(voices, "diarize", one_voice)
    api = client(repo, extractor=fake)
    rel = rel_of(repo, media / "a.mp4")
    job = wait(api, api.post("/api/voices", headers=OWN, json={"record": rel}).json())
    assert job["state"] == "done" and job["result"]["groups"] <= 1, job
    assert job["result"]["commit"] == git(repo, "rev-parse", "HEAD")
    assert git(repo, "log", "-1", "--format=%s").startswith("voices: a.mp4") and dirty(repo) == ""
    assert api.get("/api/actions", params={"record": rel}).json()["voice_pass"] is True
    again = wait(api, api.post("/api/voices", headers=OWN, json={"record": rel}).json())
    assert again["state"] == "failed" and "already grouped" in again["error"]
    forced = wait(api, api.post("/api/voices", headers=OWN, json={"record": rel, "force": True}).json())
    assert forced["state"] == "done"


def test_drop_delete_and_ignore_wait_for_a_job_on_that_record(swept, monkeypatch):
    """GIVEN a voice pass running on a record
    WHEN the page drops, deletes or ignores that record
    THEN each is refused 409 busy and the record and its media are untouched
    THEN once the pass is done, drop works"""
    repo, media = swept
    release = threading.Event()

    def slow(wav, config):
        release.wait(30)
        return one_voice(wav, config)

    monkeypatch.setattr(voices, "diarize", slow)
    api = client(repo, extractor=fake)
    rel = rel_of(repo, media / "a.mp4")
    record = steno.record_path(repo, ME, media / "a.mp4")
    job = api.post("/api/voices", headers=OWN, json={"record": rel}).json()
    try:
        for route, extra in (("/api/drop", {}), ("/api/delete", {"confirm": "a.mp4"}),
                             ("/api/ignore/record", {})):
            got = api.post(route, headers=OWN, json={"record": rel, **extra})
            assert (got.status_code, got.json()["detail"]["reason"]) == (409, "busy"), route
        assert record.is_file() and (media / "a.mp4").is_file()
    finally:
        release.set()
    assert wait(api, job)["state"] == "done"
    assert api.post("/api/drop", headers=OWN, json={"record": rel}).status_code == 200


# --- commits that fail, and a wedged repo -------------------------------------------------------


def test_a_voice_pass_whose_commit_fails_leaves_nothing_behind_and_can_be_retried(swept, monkeypatch):
    """GIVEN a data repo whose commits fail (a hook refuses them)
    WHEN the page groups a recording's voices
    THEN the job fails, the record is byte for byte as it was, and nothing is staged
    WHEN commits work again and it is run again
    THEN it is not refused as already grouped, and it commits"""
    repo, media = swept
    monkeypatch.setattr(voices, "diarize", one_voice)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    api = client(repo, extractor=fake)
    rel = rel_of(repo, media / "a.mp4")
    record = steno.record_path(repo, ME, media / "a.mp4")
    before = record.read_bytes()
    failed = wait(api, api.post("/api/voices", headers=OWN, json={"record": rel}).json())
    assert failed["state"] == "failed" and "commit" in failed["error"], failed
    assert record.read_bytes() == before and dirty(repo) == ""
    hook.unlink()
    done = wait(api, api.post("/api/voices", headers=OWN, json={"record": rel}).json())
    assert done["state"] == "done" and done["result"]["commit"], done
    assert dirty(repo) == ""


def test_nothing_that_commits_starts_while_the_repo_is_wedged(swept):
    """GIVEN a data repo stuck mid-merge, where no commit can succeed
    WHEN the page groups voices, enrols what review deferred, or drops a record
    THEN each is refused 409 wedged and no job starts"""
    repo, media = swept
    (repo / ".git" / "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD") + "\n")
    api = client(repo, extractor=fake)
    rel = rel_of(repo, media / "a.mp4")
    for route, body in (("/api/voices", {"record": rel}),
                        ("/api/review/enrol-deferred", None),
                        ("/api/drop", {"record": rel})):
        got = api.post(route, headers=OWN, json=body)
        assert (got.status_code, got.json()["detail"]["reason"]) == (409, "wedged"), route
    assert api.get("/api/job").json() is None
    assert steno.record_path(repo, ME, media / "a.mp4").is_file()


def test_the_cli_voices_command_commits_and_refuses_another_machines_record(swept, capsys, monkeypatch):
    """GIVEN this machine's recording
    WHEN `steno voices` runs on it
    THEN it lands in its own commit and leaves nothing uncommitted
    WHEN it names another machine's recording
    THEN it exits non-zero and that record is untouched"""
    repo, media = swept
    monkeypatch.setattr(voices, "diarize", one_voice)
    monkeypatch.setattr(speakers, "extractor", fake)
    assert cli.main(["voices", str(media / "a.mp4")], repo) == 0
    assert git(repo, "log", "-1", "--format=%s").startswith("voices: a.mp4")
    assert dirty(repo) == ""
    theirs = write_record(repo, "pc-desktop/D/media/call.mkv.json", media="present")
    before = theirs.read_bytes()
    assert cli.main(["voices", str(theirs)], repo) != 0
    assert theirs.read_bytes() == before


# --- enrolment through the page: a voiceprint appears ------------------------------------------


def test_enrolling_what_review_deferred_adds_the_voiceprint_and_commits(tmp_path, monkeypatch):
    """GIVEN a human label committed by review while the model was missing
    WHEN the page enrols what review deferred and the job finishes
    THEN the person has the voiceprint, in one commit, with nothing left uncommitted
    THEN People lists them"""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "sessions"))
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    call = meeting(media / "call.mkv", 30)
    record = meeting_record(repo, call)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a call")
    rel = steno.paths.relpath_of(repo, record)
    review.act(repo, f"{rel}#0", "rename", "Poe, Pat", new=True)
    assert review.commit(repo, extractor=missing_model)["voiceprints"] == 0
    api = client(repo, extractor=fake)
    job = wait(api, api.post("/api/review/enrol-deferred", headers=OWN).json())
    assert job["state"] == "done" and job["result"]["voiceprints"] == 1, job
    assert job["result"]["commit"] == git(repo, "rev-parse", "HEAD") and dirty(repo) == ""
    assert [(p["name"], p["voiceprints"]) for p in api.get("/api/people").json()["people"]] == [
        ("Poe, Pat", 1)]


# --- one writer of a profile file at a time -------------------------------------------------------


def hold_the_lock_while(write_after):
    """Another writer (a review commit) that reads this machine's profiles, holds the lock
    for a while, and then writes what it read plus its own: signalled once it holds it."""
    held, done = threading.Event(), threading.Event()

    def run():
        with review._locked():
            held.set()
            time.sleep(1.0)
            write_after()
        done.set()
    threading.Thread(target=run, daemon=True).start()
    assert held.wait(10)
    return done


def _spans(repo, name):
    return sorted(v["from"]["start"] for v in speakers.own_profile(repo, name)["voiceprints"])


def test_deferred_enrolment_writes_onto_the_profile_as_it_is_under_the_lock(tmp_path,
                                                                          monkeypatch):
    """GIVEN a human label whose voiceprint review deferred, and another writer holding the
    profile lock that will add a voiceprint of the same person
    WHEN deferred enrolment runs meanwhile
    THEN the person ends with both voiceprints"""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "sessions"))
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    call = meeting(media / "call.mkv", 30)
    record = meeting_record(repo, call)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a call")
    rel = steno.paths.relpath_of(repo, record)
    review.act(repo, f"{rel}#0", "rename", "Poe, Pat", new=True)
    review.commit(repo, extractor=missing_model)
    seen = speakers.own_profile(repo, "Poe, Pat")
    done = hold_the_lock_while(lambda: speakers.save_profile(repo, speakers.add_voiceprints(
        seen, [[0.0, 1.0]], {"recording": "other.mkv", "spans": [(100, 103)]}, "x")))
    review.enrol_deferred(repo, fake)
    assert done.wait(10)
    assert _spans(repo, "Poe, Pat") == [1, 100]


# --- the hash index, the state file and the retry sentinel ---------------------------------------


def test_concurrent_writers_of_the_hash_index_lose_nothing(tmp_path):
    """GIVEN the sweep and the page both recording into this machine's hash index
    WHEN they write at the same time
    THEN every entry either wrote is in the index"""
    repo = build_repo(tmp_path, [])

    def write(first):
        for i in range(first, first + 40):
            catalog.remember_hash(repo, ME, f"{i:064x}", f"{ME}/r{i}.json")

    threads = [threading.Thread(target=write, args=(n * 40,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(catalog.hash_index(repo)) == 160


def test_a_reader_never_sees_a_half_written_state_file(tmp_path):
    """GIVEN the sweep rewriting its state file over and over
    WHEN `steno ui` and `steno status` read it meanwhile
    THEN every read is a whole state, never the empty default a torn file reads as"""
    repo = build_repo(tmp_path, [])
    big = {"pending": {f"/m/{i}.mkv": {"size": i} for i in range(3000)}, "absent": [],
           "last_sweep": 1.0}
    state.save_state(big, repo)
    stop, torn = threading.Event(), []

    def writer():
        while not stop.is_set():
            state.save_state(big, repo)

    t = threading.Thread(target=writer)
    t.start()
    try:
        for _ in range(300):
            if state.load_state(repo)["last_sweep"] != 1.0:
                torn.append(1)
    finally:
        stop.set()
        t.join()
    assert torn == []


def test_a_retry_asked_for_while_the_sweep_reads_the_last_one_is_kept(swept, monkeypatch):
    """GIVEN two failures set aside and a retry of the first pending
    WHEN the page asks to retry the second while the sweep is reading the first ask
    THEN that sweep requeues the first, and the second ask is still pending for the next"""
    repo, media = swept
    one, two = str(media / "one.mkv"), str(media / "two.mkv")
    st = steno.load_state(repo)
    st["failed"] = {p: {"count": 3, "error": "x", "at": 1.0} for p in (one, two)}
    steno.save_state(st, repo)
    state.request_retry(repo, [one])
    reading = sweeper.read_lines

    def meanwhile(path):
        lines = reading(path)
        if Path(path).name.startswith(steno.RETRY_FILE):
            monkeypatch.setattr(sweeper, "read_lines", reading)
            state.request_retry(repo, [two])
        return lines

    monkeypatch.setattr(sweeper, "read_lines", meanwhile)
    steno.sweep(repo, limit=0)
    assert list(steno.load_state(repo)["failed"]) == [two]
    assert state.retry_requested(repo) == [two]


# --- one line is one line ------------------------------------------------------------------------


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1e"])
def test_no_line_separator_smuggles_a_second_entry_into_a_list_file(swept, sep):
    """GIVEN a separator str.splitlines breaks on that is not a newline
    WHEN it is inside a retry path, a first path or an ignore pattern
    THEN each is 422, and none of the files gained an entry"""
    repo, media = swept
    api = client(repo)
    path = f"{media}/one.mkv{sep}{media}/two.mkv"
    assert api.post("/api/retry", headers=OWN, json={"paths": [path]}).status_code == 422
    assert api.post("/api/first", headers=OWN, json={"paths": [path]}).status_code == 422
    assert api.post("/api/ignore", headers=OWN,
                    json={"pattern": f"**/a/**{sep}**/b/**"}).status_code == 422
    assert state.retry_requested(repo) is None and state.priority_list(repo) == []
    assert catalog.ignore_lines(repo, steno.IGNORE_FILE) == []


def test_a_pattern_that_is_a_comment_once_stripped_is_refused(swept):
    """GIVEN a pattern with a space before a #
    WHEN the page adds it
    THEN it is 422: stored stripped, it would be a comment, not a pattern"""
    repo, _ = swept
    got = client(repo).post("/api/ignore", headers=OWN, json={"pattern": " #**/x/**"})
    assert got.status_code == 422
    assert catalog.ignore_lines(repo, steno.IGNORE_FILE) == []


def test_ignoring_a_recording_whose_name_holds_a_line_separator_is_refused(swept):
    """GIVEN a recording whose file name holds U+2028
    WHEN the page ignores it
    THEN it is refused 400 and the ignore file is unchanged"""
    repo, media = swept
    odd = media / "a\u2028b.mp4"
    make_playable(odd)
    steno.sweep(repo)
    got = client(repo).post("/api/ignore/record", headers=OWN, json={"record": rel_of(repo, odd)})
    assert (got.status_code, got.json()["detail"]["reason"]) == (400, "invalid")
    assert catalog.ignore_lines(repo, steno.IGNORE_FILE) == []


# --- the launchd definition ----------------------------------------------------------------------


def test_a_daemon_definition_for_a_path_holding_xml_characters_still_parses(tmp_path):
    """GIVEN a checkout at a path holding & and <
    WHEN the sweep's launchd plist is generated for it
    THEN it parses, and names that path exactly"""
    import plistlib
    odd = "/home/j/R&D <old>/steno"
    template = (HERE.parent / "daemon" / "com.steno.sweep.plist").read_text(encoding="utf-8")
    text = cli.daemon_definition(template, python="/usr/bin/python3", steno=f"{odd}/steno.py",
                                 repo=odd, path="/usr/bin", data=odd)
    parsed = plistlib.loads(text.encode("utf-8"))
    assert f"{odd}/steno.py" in parsed["ProgramArguments"]


# --- a write from another origin -----------------------------------------------------------------


def test_a_foreign_origin_is_refused_even_when_fetch_metadata_says_same_origin(tmp_path):
    """GIVEN a request whose Sec-Fetch-Site says same-origin but whose Origin is another
    site's
    WHEN it writes
    THEN it is refused 403 and the gear is not changed"""
    repo = build_repo(tmp_path, [])
    got = client(repo).put("/api/gears", json={"stage": "transcribe", "gear": "off"}, headers={
        "Origin": "http://evil.example", "Sec-Fetch-Site": "same-origin", "X-Steno": "1"})
    assert got.status_code == 403 and steno.gear("transcribe", repo) == "turbo"

