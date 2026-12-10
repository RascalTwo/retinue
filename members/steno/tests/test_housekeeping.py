"""Housekeeping from the UI: the Catalog screen's routes (retry, first, ignore), a
recording's actions (drop, delete, ignore, the speaker pass and its undo), People
(profiles, rename, enrolment), and the fixes that came with them (AppleDouble files,
status's absent count).

Real temp repos, real git, real ffmpeg; the one stand-in is the embedding model
(FakeExtractor, as in test_speakers), passed to create_app.
"""

import json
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
from steno import actions, speakers  # noqa: E402
from steno.api import Jobs, create_app  # noqa: E402
from stenocli import cli  # noqa: E402
from test_api import OWN  # noqa: E402
from test_cli import run_json, write_record  # noqa: E402
from test_speakers import FakeExtractor  # noqa: E402
from test_sweep import build_repo, make_playable  # noqa: E402

ME = steno.machine_id()


def client(repo, **kwargs):
    return TestClient(create_app(repo, **kwargs), base_url="http://127.0.0.1")


def head(repo):
    return subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%s"],
                          capture_output=True, text=True, check=True).stdout.strip()


def record_of(repo, media):
    return steno.record_path(repo, ME, media)


def rel_of(repo, media):
    return steno.paths.relpath_of(repo, record_of(repo, media))


def fail(repo, **paths):
    """Put failures in the ledger as the sweep leaves them: path -> attempts."""
    state = steno.load_state(repo)
    state["failed"] = {p: {"count": n, "error": "no audio track", "at": time.time()}
                       for p, n in paths.items()}
    steno.save_state(state, repo)


# --- AppleDouble files ---------------------------------------------------------------


def test_an_appledouble_file_is_never_queued_or_transcribed(tmp_path):
    """GIVEN a real recording and its macOS "._" twin under a root
    WHEN the sweep runs
    THEN only the recording is transcribed
    THEN status never counts the twin
    THEN rendering the twin says steno will never do it"""
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    make_playable(media / "x.mkv")
    make_playable(media / "._x.mkv")        # playable, so only the rule keeps it out
    assert steno.sweep(repo) == 1
    assert record_of(repo, media / "x.mkv").is_file()
    assert not record_of(repo, media / "._x.mkv").exists()
    assert steno.status(repo)["queued"] == 0
    assert steno.render(repo, media / "._x.mkv") == ("not-watched", None)


def test_set_aside_appledouble_failures_leave_the_ledger(tmp_path):
    """GIVEN "._" files and a real file set aside in the failure ledger (the PC had 1,474)
    WHEN status is read, and then a sweep runs
    THEN status lists only the real failure at once
    THEN the sweep deletes the "._" entries from the ledger
    THEN it keeps the real one"""
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    real, twin = str(media / "broken.mkv"), str(media / "._broken.mkv")
    fail(repo, **{real: 3, twin: 3, str(media / "sub" / "._y.mp4"): 3})
    assert [f["path"] for f in steno.status(repo)["failed"]] == [real]
    steno.sweep(repo)
    assert list(steno.load_state(repo)["failed"]) == [real]


# --- status: media absent ---------------------------------------------------------------


def test_status_counts_records_marked_absent_not_the_state_list(tmp_path):
    """GIVEN the state file listing three paths absent (mark_absent's history), one of this
    machine's records marked absent, and another machine's absent record
    WHEN status is read
    THEN "absent" is 1: this machine's records whose media is absent now"""
    repo = build_repo(tmp_path, [])
    state = steno.load_state(repo)
    state["absent"] = [f"{ME}/a.mkv.json", f"{ME}/b.mkv.json", f"{ME}/c.mkv.json"]
    steno.save_state(state, repo)
    write_record(repo, f"{ME}/home/x/gone.mkv.json", media="absent")
    write_record(repo, f"{ME}/home/x/here.mkv.json", media="present")
    write_record(repo, "pc-desktop/D/media/gone.mkv.json", media="absent")
    assert steno.status(repo)["absent"] == 1


# --- retry --------------------------------------------------------------------------------


def test_retry_one_failure_requeues_it_and_leaves_the_rest(swept):
    """GIVEN two files set aside
    WHEN the page asks to retry one
    THEN the ledger says a retry is pending for exactly that one
    THEN after the sweep that one has left the ledger
    THEN the other is still set aside
    THEN GET /api/retry is what the ledger holds"""
    repo, media = swept
    first, second = str(media / "one.mkv"), str(media / "two.mkv")
    fail(repo, **{first: 3, second: 3})
    api = client(repo)
    got = api.get("/api/retry").json()
    assert sorted(f["path"] for f in got["failed"]) == [first, second]
    assert all(f["set_aside"] for f in got["failed"]) and got["retry"] is None
    asked = api.post("/api/retry", headers=OWN, json={"paths": [first]})
    assert asked.json() == {"requeued": 1, "retry": [first]}
    smuggled = api.post("/api/retry", headers=OWN, json={"paths": [f"{first}\n{second}"]})
    assert smuggled.status_code == 422, "a newline would ask for a second file"
    steno.sweep(repo, limit=0)
    assert list(steno.load_state(repo)["failed"]) == [second]
    assert api.get("/api/retry").json()["retry"] is None


def test_the_cli_retries_one_file_or_all(swept, capsys):
    """GIVEN two files set aside
    WHEN `steno retry FILE` runs, and a sweep
    THEN that file has left the ledger and the other is still set aside
    WHEN `steno retry` runs, and a sweep
    THEN the ledger is empty"""
    repo, media = swept
    one, two = str(media / "one.mkv"), str(media / "two.mkv")
    fail(repo, **{one: 3, two: 3})
    assert cli.main(["retry", one], repo) == 0
    steno.sweep(repo, limit=0)
    assert list(steno.load_state(repo)["failed"]) == [two]
    assert cli.main(["retry"], repo) == 0
    assert "requeued 1 file(s)" in capsys.readouterr().out
    steno.sweep(repo, limit=0)
    assert steno.load_state(repo)["failed"] == {}


def test_retry_all_is_never_narrowed_by_a_later_retry_of_one(swept):
    """GIVEN a retry of everything pending
    WHEN a retry of one file follows before the sweep
    THEN the sweep still clears every failure"""
    repo, media = swept
    fail(repo, **{str(media / "one.mkv"): 3, str(media / "two.mkv"): 3})
    api = client(repo)
    assert api.post("/api/retry", headers=OWN, json={}).json() == {"requeued": 2, "retry": []}
    assert api.post("/api/retry", headers=OWN,
                    json={"paths": [str(media / "one.mkv")]}).json()["retry"] == []
    steno.sweep(repo, limit=0)
    assert steno.load_state(repo)["failed"] == {}


# --- first ----------------------------------------------------------------------------------


def test_first_lists_adds_and_clears_as_the_cli_does(swept, capsys):
    """GIVEN a queued recording
    WHEN the page adds it to the priority list, lists it, and clears it
    THEN each answer is the list `steno first --json` prints
    THEN a relative path is 400 and a missing file 404
    THEN neither is added"""
    repo, media = swept
    api = client(repo)
    assert api.get("/api/first").json() == [] == run_json(repo, capsys, "first")
    added = api.post("/api/first", headers=OWN, json={"paths": [str(media / "b.mp4")]})
    assert added.json() == [{"path": str((media / "b.mp4").resolve()), "present": True}]
    assert api.get("/api/first").json() == added.json() == run_json(repo, capsys, "first")
    assert api.post("/api/first", headers=OWN, json={"paths": ["b.mp4"]}).status_code == 400
    missing = api.post("/api/first", headers=OWN, json={"paths": [str(media / "no.mp4")]})
    assert (missing.status_code, missing.json()["detail"]["reason"]) == (404, "no-such-file")
    assert api.delete("/api/first", headers=OWN).json() == []
    assert run_json(repo, capsys, "first") == []


# --- ignore -------------------------------------------------------------------------------


def test_ignore_adds_a_pattern_and_a_sha_and_lists_them(swept):
    """GIVEN the page
    WHEN it adds a pattern and a sha256
    THEN both are in their files, each committed
    THEN GET /api/ignore lists them with the
    built-in "._*" and the config's own
    THEN a pattern spanning two lines, a comment, or a sha that is not one is a 422"""
    repo, _ = swept
    api = client(repo)
    got = api.post("/api/ignore", headers=OWN, json={"pattern": " **/trimmed/** "})
    assert got.json() == {"pattern": "**/trimmed/**", "added": True}
    assert head(repo) == "ignore: **/trimmed/**"
    again = api.post("/api/ignore", headers=OWN, json={"pattern": "**/trimmed/**"})
    assert again.json()["added"] is False
    sha = "AB" * 32
    assert api.post("/api/ignore-sha", headers=OWN, json={"sha": sha}).json() == {
        "pattern": sha.lower(), "added": True}
    listed = api.get("/api/ignore").json()
    assert listed == {"patterns": ["**/trimmed/**"], "config": ["**/ignored/**"],
                      "builtin": ["._*"], "shas": [sha.lower()]}
    for bad in ("a\n**/*.mkv", "a\r", "# note", ""):
        assert api.post("/api/ignore", headers=OWN, json={"pattern": bad}).status_code == 422
    assert api.post("/api/ignore-sha", headers=OWN, json={"sha": "abc"}).status_code == 422


# --- a recording's actions -------------------------------------------------------------------


@pytest.fixture
def two_machines(swept):
    """The swept repo plus another machine's record, whose media this one cannot reach."""
    repo, media = swept
    other = write_record(repo, "pc-desktop/D/media/call.mkv.json", media="present")
    return repo, media, steno.paths.relpath_of(repo, other)


def test_actions_say_whose_a_record_is_and_why_not(two_machines):
    """GIVEN one of this machine's records and one of another machine's
    WHEN the Transcript screen asks what it may do
    THEN this machine's is mine, with its media here and its size
    THEN the other's is not, and says whose it is"""
    repo, media, other = two_machines
    api = client(repo)
    mine = api.get("/api/actions", params={"record": rel_of(repo, media / "a.mp4")}).json()
    assert (mine["mine"], mine["media_exists"], mine["media_name"], mine["why_not"]) == (
        True, True, "a.mp4", None)
    assert mine["size"] == (media / "a.mp4").stat().st_size and not mine["voice_pass"]
    theirs = api.get("/api/actions", params={"record": other}).json()
    assert (theirs["mine"], theirs["machine"], theirs["media_path"]) == (False, "pc-desktop", None)
    assert theirs["why_not"].startswith("pc-desktop's recording")
    assert api.get("/api/actions", params={"record": "nope.json"}).status_code == 404


def test_drop_removes_this_machines_record_and_refuses_another(two_machines):
    """GIVEN a record of this machine's and another machine's
    WHEN each is dropped
    THEN this machine's is gone, in a `drop:` commit
    THEN the next sweep transcribes it again
    THEN the other's is refused 409 other-machine and still there"""
    repo, media, other = two_machines
    api = client(repo)
    rel = rel_of(repo, media / "a.mp4")
    assert api.post("/api/drop", headers=OWN, json={"record": rel}).json() == {"record": rel}
    assert not record_of(repo, media / "a.mp4").exists() and head(repo) == "drop: a.mp4.json"
    refused = api.post("/api/drop", headers=OWN, json={"record": other})
    assert (refused.status_code, refused.json()["detail"]["reason"]) == (409, "other-machine")
    assert (steno.records_dir(repo) / other).is_file()
    steno.sweep(repo)
    assert record_of(repo, media / "a.mp4").is_file()


def test_delete_needs_the_typed_file_name_and_this_machines_record(two_machines):
    """GIVEN a record whose media is here
    WHEN delete is asked without the file's exact name, then for another machine's record,
    then with the name
    THEN the first is 400 not-confirmed and the second 409
    THEN the file is untouched by either
    THEN the third deletes the media, keeps the record, and says how big it was"""
    repo, media, other = two_machines
    api = client(repo)
    rel, target = rel_of(repo, media / "a.mp4"), media / "a.mp4"
    size = target.stat().st_size
    for confirm in ("", "A.MP4", "a.mp4 ", str(target)):
        got = api.post("/api/delete", headers=OWN, json={"record": rel, "confirm": confirm})
        assert (got.status_code, got.json()["detail"]["reason"]) == (400, "not-confirmed")
    theirs = api.post("/api/delete", headers=OWN, json={"record": other, "confirm": "call.mkv"})
    assert theirs.status_code == 409 and target.is_file()
    done = api.post("/api/delete", headers=OWN, json={"record": rel, "confirm": "a.mp4"})
    assert done.json()["path"] == str(target) and done.json()["bytes"] == size
    assert not target.exists() and record_of(repo, target).is_file()
    again = api.post("/api/delete", headers=OWN, json={"record": rel, "confirm": "a.mp4"})
    assert (again.status_code, again.json()["detail"]["reason"]) == (409, "media-absent")


def test_ignore_a_record_ignores_exactly_its_path(two_machines):
    """GIVEN a record whose file name holds glob characters
    WHEN the page ignores its path
    THEN the pattern matches that path literally and nothing beside it"""
    repo, media, other = two_machines
    odd = media / "take [1].mp4"
    make_playable(odd)
    steno.sweep(repo)
    got = client(repo).post("/api/ignore/record", headers=OWN,
                            json={"record": rel_of(repo, odd)}).json()
    assert got["added"] and steno.is_ignored(odd, [got["pattern"]])
    assert not steno.is_ignored(media / "take 1.mp4", [got["pattern"]])
    assert client(repo).post("/api/ignore/record", headers=OWN,
                             json={"record": other}).status_code == 409


# --- jobs --------------------------------------------------------------------------------------


def wait(api, job):
    deadline = time.monotonic() + 60
    while True:
        now = api.get("/api/job").json()
        if now["id"] == job["id"] and now["state"] != "running":
            return now
        assert time.monotonic() < deadline, now
        time.sleep(0.1)


def test_grouping_voices_runs_as_a_job_and_commits(two_machines, monkeypatch):
    """GIVEN this machine's recording, not grouped yet
    WHEN the page groups its voices and polls the job
    THEN it answers 202 at once, then done, with a `voices:` commit of the record
    THEN a second run without force fails as already grouped
    THEN another machine's record is refused"""
    from steno import voices
    monkeypatch.setattr(voices, "diarize", lambda wav, config: [(0.0, 999.0, "0")])
    repo, media, other = two_machines
    api = client(repo, extractor=lambda: FakeExtractor([1.0, 0.0, 0.0]))
    rel = rel_of(repo, media / "a.mp4")
    assert api.get("/api/job").json() is None
    started = api.post("/api/voices", headers=OWN, json={"record": rel})
    assert started.status_code == 202 and started.json()["state"] in ("running", "done")
    done = wait(api, started.json())
    assert done["state"] == "done", done
    assert done["result"]["record"] == rel and done["result"]["commit"]
    assert head(repo).startswith("voices: a.mp4")
    assert api.get("/api/actions", params={"record": rel}).json()["voice_pass"]
    again = wait(api, api.post("/api/voices", headers=OWN, json={"record": rel}).json())
    assert again["state"] == "failed" and "already grouped" in again["error"]
    refused = api.post("/api/voices", headers=OWN, json={"record": other})
    assert refused.status_code == 409


def test_a_job_that_cannot_load_the_model_fails_and_says_why(swept, monkeypatch):
    """GIVEN no embedding model on disk
    WHEN the page groups a recording's voices
    THEN the job ends failed, naming the missing model
    THEN nothing was committed"""
    from steno import voices
    monkeypatch.setattr(voices, "diarize", lambda wav, config: [(0.0, 999.0, "0")])
    repo, media = swept
    monkeypatch.setattr(speakers, "MODEL", Path("/nonexistent/steno-model.onnx"))
    api = client(repo)
    before = head(repo)
    job = api.post("/api/voices", headers=OWN,
                   json={"record": rel_of(repo, media / "a.mp4")}).json()
    done = wait(api, job)
    assert done["state"] == "failed" and "speaker model missing" in done["error"], done
    assert head(repo) == before


def test_enrol_deferred_runs_as_a_job(swept):
    """GIVEN no human labels anywhere
    WHEN the page enrols what review deferred
    THEN the job finishes with nothing enrolled and no commit"""
    repo, _ = swept
    api = client(repo, extractor=lambda: FakeExtractor([1.0, 0.0, 0.0]))
    deferred = wait(api, api.post("/api/review/enrol-deferred", headers=OWN).json())
    assert deferred["state"] == "done", deferred
    assert deferred["result"]["voiceprints"] == 0 and deferred["result"]["commit"] is None


def test_one_job_at_a_time():
    """GIVEN a job still running
    WHEN another is started
    THEN it is refused busy
    WHEN the first has ended and another is started
    THEN it starts"""
    jobs, release = Jobs(), threading.Event()
    first = jobs.start("voices", "r", lambda: release.wait(10) and None)
    with pytest.raises(actions.Refused) as busy:
        jobs.start("voices", "r", lambda: None)
    assert busy.value.code == "busy" and first["state"] == "running"
    release.set()
    deadline = time.monotonic() + 10
    while (jobs.get() or {}).get("state") == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    jobs.start("voices", "again", lambda: None)
    assert (jobs.get() or {}).get("record") == "again"


# --- people ------------------------------------------------------------------------------------


def profile(repo, name, machine, spans):
    path = speakers.profiles_dir(repo) / speakers.slug(name) / f"{machine}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"name": name, "aliases": [], "voiceprints": [
        {"vec": [1.0, 0.0], "condition": "webex",
         "from": {"recording": "call.mkv", "start": a, "end": a + 2}} for a in spans]}))
    return path


def test_people_lists_each_person_with_voiceprints_per_machine(tmp_path):
    """GIVEN a person with voiceprints in this machine's file and another machine's
    WHEN People is fetched
    THEN they are one row, with the union count and each machine's own"""
    repo = build_repo(tmp_path, [])
    profile(repo, "Roe, Rick", ME, [0, 10])
    profile(repo, "Roe, Rick", "pc-desktop", [10, 20])
    profile(repo, "Doe, Jane", "pc-desktop", [30])
    got = client(repo).get("/api/people").json()
    assert got["this_machine"] == ME
    assert got["people"] == [
        {"name": "Doe, Jane", "aliases": [], "voiceprints": 1, "machines": {"pc-desktop": 1}},
        {"name": "Roe, Rick", "aliases": [], "voiceprints": 3,
         "machines": {ME: 2, "pc-desktop": 2}}]


def test_rename_follows_the_known_name_and_new_person_rules(tmp_path):
    """GIVEN two people in the library
    WHEN one is renamed to a name nobody has used, without and then with new_person
    THEN the first is 400
    THEN nothing changed
    THEN the second commits
    THEN People shows the new name with the old as an alias
    WHEN a person is renamed to another's name typed loosely ("doe jane")
    THEN it becomes that person's spelling: the two are one person now"""
    repo = build_repo(tmp_path, [])
    profile(repo, "Roe, Rick", ME, [0])
    profile(repo, "Doe, Jane", ME, [10])
    steno.commit(repo, [speakers.profiles_dir(repo)], "profiles")
    api = client(repo)
    ask = {"old": "Roe, Rick", "new": "Roe, Richard"}
    refused = api.post("/api/people/rename", headers=OWN, json=ask)
    assert refused.status_code == 400 and "new person" in refused.json()["detail"]["message"]
    assert head(repo) == "profiles"
    done = api.post("/api/people/rename", headers=OWN, json={**ask, "new_person": True}).json()
    assert (done["new"], done["profiles"]) == ("Roe, Richard", 1) and done["commit"]
    assert head(repo) == "people: Roe, Rick -> Roe, Richard"
    rows = {p["name"]: p for p in api.get("/api/people").json()["people"]}
    assert rows["Roe, Richard"]["aliases"] == ["Roe, Rick"]
    merged = api.post("/api/people/rename", headers=OWN,
                      json={"old": "Roe, Richard", "new": "doe  jane"}).json()
    assert merged["new"] == "Doe, Jane"
    assert [p["name"] for p in api.get("/api/people").json()["people"]] == ["Doe, Jane"]
    short = api.post("/api/people/rename", headers=OWN,
                     json={"old": "Doe, Jane", "new": "Nadine L", "new_person": True})
    assert short.json()["new"] == "Nadine L", "a one-letter surname is the reviewer's call"
