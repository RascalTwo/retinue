#!/usr/bin/env python3
"""Step 2's checks, against a real repo, real ffprobe, and real media files.

Transcription itself is faked — a stand-in `transcribe-media` that emits valid
Whisper JSON instantly — so the suite runs in seconds instead of minutes. Every
other moving part is the real one: ffprobe decides readiness, git does the
commits, and the records are written and read back off disk.

Run: python3 tests/test_sweep.py
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import steno  # noqa: E402
from steno import gitops, state, sweeper  # noqa: E402
from stenocli import cli  # noqa: E402

FAKE_TRANSCRIBE = '''#!/usr/bin/env python3
"""Stand-in for transcribe-media: valid Whisper JSON, no GPU, no waiting."""
import json, sys
from pathlib import Path
media = Path(sys.argv[1])
outdir = Path(sys.argv[sys.argv.index("--output-dir") + 1])
outdir.mkdir(parents=True, exist_ok=True)
(outdir / (media.stem + ".json")).write_text(json.dumps({
    "text": " hello from " + media.name,
    "language": "en",
    "segments": [{"id": 0, "start": 0.0, "end": 1.0,
                  "text": " hello from " + media.name,
                  "words": [{"word": " hello", "start": 0.0, "end": 0.5},
                            {"word": " from", "start": 0.5, "end": 1.0}]}],
}), encoding="utf-8")
print("[transcribe-media OK] engine=fake model=fake-1 words=2", file=sys.stderr)
'''


def build_repo(tmp, roots):
    """A real git repo laid out like steno's, with a fake transcriber."""
    repo = Path(tmp) / "repo"
    (repo / "records").mkdir(parents=True)
    (repo / "config").mkdir(parents=True)
    (repo / "daemon").mkdir(parents=True)

    fake = repo / "fake-transcribe.py"
    fake.write_text(FAKE_TRANSCRIBE, encoding="utf-8")
    fake.chmod(0o755)

    # List form: the interpreter is named explicitly, which is what the PC
    # config must do — Windows cannot execute a bare .py path.
    (repo / "config" / f"{steno.machine_id()}.json").write_text(json.dumps({
        "machine": steno.machine_id(),
        "roots": [str(r) for r in roots],
        "ignore": ["**/ignored/**"],
        "media_extensions": [".mkv", ".mp4"],
        "transcribe_media": [sys.executable, str(fake)],
    }), encoding="utf-8")

    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    for key, value in (("user.name", "steno test"), ("user.email", "test@example.com")):
        subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    # Every stage in turbo in every test repo. Without it the suite silently depends on the
    # machine's power state: steno pauses transcription on battery, so an unplugged
    # laptop turns 30 behavioural tests into "sweep returned 0" failures that look like
    # broken logic. Battery behaviour has its own test rather than being ambient.
    # Untracked and ignored here too, as steno's .gitignore keeps them.
    (repo / ".git" / "info" / "exclude").write_text(steno.GEARS_FILE + "\n", encoding="utf-8")
    for stage in steno.STAGES:
        steno.set_gear(stage, "turbo", repo)
    return repo


def make_playable(path, seconds=1):
    """A real, finalised media file — ffprobe will report a duration."""
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", f"color=c=black:s=64x64:d={seconds}",
         "-f", "lavfi", "-i", f"anullsrc=r=16000:cl=mono:d={seconds}",
         "-shortest", "-pix_fmt", "yuv420p", str(path)], check=True)


def test_a_file_still_being_written_is_skipped():
    """Given a file OBS has not finished, when a sweep runs, then it is skipped."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        # Mid-write: bytes on disk, no finalised header, so no duration.
        (media_dir / "recording.mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 300000)

        assert steno.media_duration(media_dir / "recording.mkv") is None
        assert steno.sweep(repo) == 0, "a partial recording must not be transcribed"
        assert not list((repo / "records").rglob("*.json")), "no record should exist yet"
        # And it is remembered as pending rather than forgotten.
        assert steno.load_state(repo)["pending"], "the partial file should be tracked"


def test_a_finished_recording_is_picked_up():
    """Given a recording that just finished, when a sweep runs, then it is recorded."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "done.mp4")

        assert steno.sweep(repo) == 1
        records = list((repo / "records").rglob("*.json"))
        assert len(records) == 1, records
        data = json.loads(records[0].read_text())
        assert data["media"] == "present"
        assert data["sha256"] and len(data["sha256"]) == 64
        # Where it lives is the record's own path, not a field inside it.
        assert "locations" not in data, "the media path must not be duplicated"
        assert records[0].as_posix().endswith("done.mp4.json")
        assert data["engine"] == "fake" and data["model"] == "fake-1"
        # One commit per record, as decided.
        subjects = subprocess.run(["git", "-C", str(repo), "log", "--format=%s"],
                                  capture_output=True, text=True).stdout.splitlines()
        assert subjects.count("transcribe: done.mp4") == 1, subjects


def test_a_recording_is_not_transcribed_twice():
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "once.mp4")
        assert steno.sweep(repo) == 1
        assert steno.sweep(repo) == 0, "an existing record must not be redone"


def test_backlog_is_processed_one_at_a_time():
    """Given a queued backlog, when it processes, then one runs at a time."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        for i in range(3):
            make_playable(media_dir / f"clip{i}.mp4")

        # --limit proves the loop is sequential and interruptible rather than
        # fanning out: one pass, one recording.
        assert steno.sweep(repo, limit=1) == 1
        assert len(list((repo / "records").rglob("*.json"))) == 1
        assert steno.sweep(repo) == 2
        assert len(list((repo / "records").rglob("*.json"))) == 3


def test_battery_pauses_transcription():
    """Given the machine on battery, when a sweep runs, then nothing is transcribed."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "clip.mp4")
        # build_repo puts every stage in turbo so the rest of the suite is
        # power-independent; this test is precisely about normal gear.
        steno.set_gear("transcribe", "normal", repo)

        real = state.on_battery
        state.on_battery = lambda: True
        try:
            assert steno.sweep(repo) == 0, "battery must pause the queue"
            assert not list((repo / "records").rglob("*.json"))
        finally:
            state.on_battery = real


def test_turbo_lifts_the_battery_limit():
    """Given transcribe in turbo, when a sweep runs on battery, then it transcribes."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "clip.mp4")

        real = state.on_battery
        state.on_battery = lambda: True
        try:
            assert steno.sweep(repo) == 1, "turbo must override the battery pause"
        finally:
            state.on_battery = real


def test_transcribe_off_transcribes_nothing_even_on_mains(tmp_path, monkeypatch):
    """GIVEN transcribe off and the machine plugged in
    WHEN a sweep runs
    THEN nothing is transcribed, and the speaker stage still gets its turn"""
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    repo = build_repo(tmp_path, [media_dir])
    make_playable(media_dir / "clip.mp4")
    steno.set_gear("transcribe", "off", repo)
    monkeypatch.setattr(state, "on_battery", lambda: False)
    turns = []
    monkeypatch.setattr(sweeper, "diarize", lambda *a, **kw: turns.append(a))
    assert steno.sweep(repo) == 0
    assert not list((repo / "records").rglob("*.json")) and len(turns) == 1


def test_a_gear_change_reaches_a_running_sweep_at_its_next_file(tmp_path, monkeypatch):
    """GIVEN two recordings queued
    WHEN transcribe is turned off while the first is transcribing
    THEN the sweep stops after that one, without a restart"""
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    repo = build_repo(tmp_path, [media_dir])
    for seconds, name in enumerate(("a.mp4", "b.mp4"), 1):
        make_playable(media_dir / name, seconds)      # different bytes: no adoption
    real = sweeper.transcribe

    def then_off(*args, **kw):
        steno.set_gear("transcribe", "off", repo)
        return real(*args, **kw)
    monkeypatch.setattr(sweeper, "transcribe", then_off)
    assert steno.sweep(repo) == 1


def test_normal_gear_lowers_only_the_transcription_child(tmp_path, monkeypatch):
    """GIVEN transcribe in normal gear, then in turbo
    WHEN a sweep transcribes
    THEN transcribe-media is asked to start below normal priority only in normal, and the
    sweep's own process is never lowered (a later stage may be in turbo)"""
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    repo = build_repo(tmp_path, [media_dir])
    for seconds, name in enumerate(("a.mp4", "b.mp4"), 1):
        make_playable(media_dir / name, seconds)      # different bytes: no adoption
    monkeypatch.setattr(state, "on_battery", lambda: False)
    monkeypatch.setattr(sweeper, "lower_priority", lambda: pytest.fail("lowered the sweep"))
    asked, real = [], sweeper.transcribe

    def spy(config, media, low_priority=False):
        asked.append(low_priority)
        return real(config, media, low_priority)
    monkeypatch.setattr(sweeper, "transcribe", spy)
    steno.set_gear("transcribe", "normal", repo)
    assert steno.sweep(repo, limit=1) == 1
    steno.set_gear("transcribe", "turbo", repo)
    assert steno.sweep(repo, limit=1) == 1
    assert asked == [True, False]


@pytest.mark.skipif(os.name == "nt", reason="POSIX niceness; Windows takes a priority class")
def test_a_low_priority_child_is_niced_and_this_process_is_not():
    """GIVEN child_priority(True), then (False)
    WHEN a child reports its niceness
    THEN only the low one is 10 nicer than this process, which stays as it was"""
    here = os.nice(0)
    nice = [int(subprocess.run([sys.executable, "-c", "import os; print(os.nice(0))"],
                               capture_output=True, text=True, check=True, preexec_fn=fn,
                               creationflags=flags).stdout)
            for fn, flags in (state.child_priority(True), state.child_priority(False))]
    assert nice == [min(here + 10, 19), here] and os.nice(0) == here


def test_speaker_diarization_follows_its_own_gear(tmp_path, monkeypatch):
    """GIVEN config pointing at DiariZen, on battery
    WHEN the stage is off, normal, then turbo
    THEN the pass runs only in turbo; in normal it would have lowered the process first"""
    repo = build_repo(tmp_path, [])
    monkeypatch.setattr(state, "on_battery", lambda: True)
    ran = []
    monkeypatch.setattr(sweeper, "voice_pass",
                        lambda repo, config, limit=None, state=None: ran.append(1))
    dz = {"diarizen": {"python": "python"}}
    for to in ("off", "normal", "turbo"):
        steno.set_gear("speaker-diarization", to, repo)
        sweeper.diarize(repo, dz)
    assert ran == [1]
    sweeper.diarize(repo, {})
    assert ran == [1], "config without diarizen never runs it"
    lowered = []
    monkeypatch.setattr(state, "on_battery", lambda: False)
    monkeypatch.setattr(sweeper, "lower_priority", lambda: lowered.append(1))
    steno.set_gear("speaker-diarization", "normal", repo)
    sweeper.diarize(repo, dz)
    assert ran == [1, 1] and lowered == [1]


def test_the_old_turbo_sentinel_reads_as_turbo_until_the_first_gear_is_set(tmp_path):
    """GIVEN only the pre-gears `.steno.turbo`
    WHEN the gears are read, then one is set
    THEN transcribe and speaker-diarization read turbo, as that sentinel meant; the write
    keeps them and deletes the sentinel, so the two can never disagree"""
    (tmp_path / steno.TURBO_FILE).touch()
    assert steno.gears(tmp_path) == {"transcribe": "turbo", "embed-transcript": "normal",
                                     "embed-frames": "normal", "speaker-diarization": "turbo"}
    steno.set_gear("embed-transcript", "off", tmp_path)
    assert not (tmp_path / steno.TURBO_FILE).exists()
    assert steno.gears(tmp_path) == {"transcribe": "turbo", "embed-transcript": "off",
                                     "embed-frames": "normal", "speaker-diarization": "turbo"}
    assert steno.gears(tmp_path / "nothing-here") == dict.fromkeys(steno.STAGES, "normal")
    with pytest.raises(ValueError):
        steno.set_gear("transcribe", "fast", tmp_path)
    (tmp_path / steno.GEARS_FILE).write_text('{"transcribe": "fast"}')
    with pytest.raises(ValueError, match="unknown stage or gear"):
        steno.gears(tmp_path)


def test_runs_now_is_the_gear_and_the_battery():
    """GIVEN each gear, on battery and off it
    WHEN runs_now is asked
    THEN off never runs, turbo always does, normal only off battery"""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        real = state.on_battery
        try:
            for battery in (False, True):
                state.on_battery = lambda battery=battery: battery
                got = []
                for to in steno.GEARS:
                    steno.set_gear("transcribe", to, repo)
                    got.append(steno.runs_now("transcribe", repo))
                assert got == [False, not battery, True]
        finally:
            state.on_battery = real


def test_a_vanished_file_keeps_its_record():
    """Given media moved away, when a sweep runs, then the record survives absent.

    This is the dangerous one: a pruning sweep would have destroyed 103 records.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "gone.mp4")
        assert steno.sweep(repo) == 1
        record = next((repo / "records").rglob("*.json"))
        text_before = json.loads(record.read_text())["text"]

        (media_dir / "gone.mp4").unlink()
        steno.sweep(repo)

        assert record.is_file(), "THE RECORD MUST SURVIVE"
        data = json.loads(record.read_text())
        assert data["media"] == "absent", data["media"]
        assert data["text"] == text_before, "the transcript must be untouched"


def test_a_returning_file_flips_back_to_present():
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "back.mp4")
        steno.sweep(repo)
        record = next((repo / "records").rglob("*.json"))

        shutil.move(str(media_dir / "back.mp4"), str(Path(tmp) / "back.mp4"))
        steno.sweep(repo)
        assert json.loads(record.read_text())["media"] == "absent"

        shutil.move(str(Path(tmp) / "back.mp4"), str(media_dir / "back.mp4"))
        steno.sweep(repo)
        assert json.loads(record.read_text())["media"] == "present"


def test_ignored_paths_are_never_catalogued():
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        (media_dir / "ignored").mkdir(parents=True)
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "ignored" / "junk.mp4")
        make_playable(media_dir / "keep.mp4")

        assert steno.sweep(repo) == 1
        names = [p.name for p in (repo / "records").rglob("*.json")]
        assert names == ["keep.mp4.json"], names


def test_crash_hatch_transcribes_a_file_that_never_finalises():
    """Given no duration and no growth for 30 min, then transcribe as unfinalized."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        crashed = media_dir / "crashed.mkv"
        crashed.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 300000)

        # First sight: waiting, and remembered.
        assert steno.sweep(repo) == 0
        state = steno.load_state(repo)
        assert str(crashed) in state["pending"]

        # Wind the clock back past the hatch instead of waiting 30 minutes.
        state["pending"][str(crashed)]["grew_at"] -= steno.UNFINALIZED_AFTER + 1
        steno.save_state(state, repo)

        assert steno.sweep(repo) == 1
        data = json.loads(next((repo / "records").rglob("*.json")).read_text())
        assert data["media"] == "unfinalized", data["media"]


def test_a_file_that_always_fails_is_set_aside():
    """A recording with no audio track fails every time.

    Without a cap it would be retried on every sweep forever, burning the whole
    minute-by-minute budget on a file that can never succeed.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        # A video track and nothing else — transcribe-media rejects it.
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                        "-i", "color=c=black:s=64x64:d=1", "-pix_fmt", "yuv420p",
                        str(media_dir / "silent.mp4")], check=True)
        failing = repo / "always-fails.py"
        failing.write_text("import sys\nprint('TRANSCRIBE_FAILED no audio stream',"
                           " file=sys.stderr)\nsys.exit(1)\n", encoding="utf-8")
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        config["transcribe_media"] = str(failing)
        config_path.write_text(json.dumps(config), encoding="utf-8")
        os.chmod(failing, 0o755)
        failing.write_text("#!/usr/bin/env python3\n" + failing.read_text(), encoding="utf-8")

        for _ in range(steno.MAX_ATTEMPTS + 2):
            steno.sweep(repo)
        entry = steno.load_state(repo)["failed"][str(media_dir / "silent.mp4")]
        assert entry["count"] == steno.MAX_ATTEMPTS, entry
        assert not list((repo / "records").rglob("*.json")), "no record for a failure"

        # And `retry` puts it back in the queue — via a sentinel the next sweep
        # consumes, rather than by editing state a running sweep would overwrite.
        steno.request_retry(repo)
        assert (repo / steno.RETRY_FILE).exists(), "retry only asks; the sweep acts"
        steno.sweep(repo)
        entry = steno.load_state(repo)["failed"][str(media_dir / "silent.mp4")]
        assert entry["count"] == 1, "the ledger was cleared, so this is a fresh attempt"


def test_a_failure_keeps_the_log_it_cites(tmp_path, monkeypatch):
    """The cited log lived in the transcription tempdir, deleted before anyone read it."""
    failing = tmp_path / "fails.py"
    failing.write_text(
        "import sys\nfrom pathlib import Path\n"
        "out = Path(sys.argv[sys.argv.index('--output-dir') + 1])\n"
        "(out / 'whisper.log').write_text('the real reason')\n"
        "print(f'TRANSCRIBE_FAILED no transcript produced — see {out}/whisper.log', file=sys.stderr)\n"
        "sys.exit(1)\n", encoding="utf-8")
    monkeypatch.setenv("STENO_FAILURE_DIR", str(tmp_path / "failures"))
    with pytest.raises(steno.TranscriptionFailed) as failed:
        steno.transcribe({"transcribe_media": [sys.executable, str(failing)]}, tmp_path / "talk.mkv")
    kept = tmp_path / "failures" / "talk" / "whisper.log"
    assert str(failed.value).endswith(f"see {kept}"), failed.value
    assert kept.read_text() == "the real reason"


def test_a_hung_transcriber_does_not_wedge_the_daemon():
    """A stuck call must fail on a timeout, not block every future sweep."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "clip.mp4")
        hang = repo / "hangs.py"
        hang.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(600)\n",
                        encoding="utf-8")
        hang.chmod(0o755)
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        config["transcribe_media"] = str(hang)
        config["transcribe_timeout_seconds"] = 2
        config_path.write_text(json.dumps(config), encoding="utf-8")

        started = time.time()
        assert steno.sweep(repo) == 0
        assert time.time() - started < 30, "the sweep must not block on a hung call"
        entry = steno.load_state(repo)["failed"][str(media_dir / "clip.mp4")]
        assert "timed out" in entry["error"], entry


def test_transcribe_media_accepts_a_bare_string_too():
    """The Mac config names one executable; only the PC needs the list form."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])

        # Same fake transcriber, reached the macOS way — via its shebang.
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        config["transcribe_media"] = str(repo / "fake-transcribe.py")
        config_path.write_text(json.dumps(config), encoding="utf-8")

        make_playable(media_dir / "clip.mp4")
        assert steno.sweep(repo) == 1
        assert not steno.load_state(repo)["failed"], "the string form must still run"


def test_an_unplugged_root_does_not_mark_its_records_absent():
    """Given a root that vanished whole, when a sweep runs, then nothing flips.

    D:\\media and D:\\screens are USB externals holding ~4,400 files. One
    unplugged drive must not read as thousands of individually deleted files.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "on-the-drive.mp4")
        assert steno.sweep(repo) == 1
        record = next((repo / "records").rglob("*.json"))

        # The whole root goes away, exactly as an unplugged drive would look.
        shutil.rmtree(media_dir)
        steno.sweep(repo)

        assert json.loads(record.read_text())["media"] == "present", \
            "an absent ROOT must not be recorded as an absent FILE"
        assert not steno.load_state(repo)["absent"]


def test_a_file_deleted_from_a_reachable_root_still_flips():
    """The control: the guard must not blind steno to a genuine deletion."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "deleted.mp4")
        assert steno.sweep(repo) == 1
        record = next((repo / "records").rglob("*.json"))

        # Root stays; only the file goes.
        (media_dir / "deleted.mp4").unlink()
        steno.sweep(repo)

        assert json.loads(record.read_text())["media"] == "absent", \
            "a real deletion under a live root must still be recorded"


def test_a_broken_toolchain_stops_the_sweep_instead_of_blaming_files():
    """Given ffprobe present but broken, when a sweep runs, then nothing fails.

    A jpeg-xl bump left ffmpeg/ffprobe on PATH and unloadable; steno set aside
    73 good recordings as 'no audio stream' before anyone noticed.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "fine.mp4")

        # A shadow ffprobe that exists, runs, and fails — the exact shape of the
        # real outage, where the binary was found but could not load its libs.
        shadow = Path(tmp) / "shadow-bin"
        shadow.mkdir()
        broken = shadow / "ffprobe"
        broken.write_text("#!/bin/sh\necho 'dyld: Library not loaded' >&2\nexit 134\n",
                          encoding="utf-8")
        broken.chmod(0o755)

        original = os.environ["PATH"]
        os.environ["PATH"] = f"{shadow}{os.pathsep}{original}"
        try:
            assert steno.sweep(repo) == 0, "a broken toolchain must record nothing"
        finally:
            os.environ["PATH"] = original

        # Not even a `failed` key: the guard fires before any bookkeeping runs.
        assert not steno.load_state(repo).get("failed"), \
            "the recordings are fine — the toolchain is not. Blame nothing."
        assert not list((repo / "records").rglob("*.json"))


def test_retry_survives_a_sweep_that_is_already_running():
    """The race that made `steno retry` report success and do nothing.

    A sweep holds state in memory and rewrites it after every file, so a retry
    that edited state directly was overwritten. The sentinel is consumed by the
    sweep itself, which is the only writer.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])

        # Get a file genuinely set aside: 3 failures against a transcriber that
        # always fails, exactly like the no-audio recordings.
        failing = repo / "always-fails.py"
        failing.write_text("#!/usr/bin/env python3\nimport sys\n"
                           "print('TRANSCRIBE_FAILED nope', file=sys.stderr)\nsys.exit(1)\n",
                           encoding="utf-8")
        failing.chmod(0o755)
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        good = config["transcribe_media"]
        config["transcribe_media"] = str(failing)
        config_path.write_text(json.dumps(config), encoding="utf-8")

        make_playable(media_dir / "clip.mp4")
        for _ in range(steno.MAX_ATTEMPTS):
            steno.sweep(repo)
        assert steno.load_state(repo)["failed"], "the file should be set aside by now"

        # Simulate the race: a sweep loaded state BEFORE the retry landed.
        stale = steno.load_state(repo)
        steno.request_retry(repo)
        steno.save_state(stale, repo)          # the in-flight sweep writes back
        assert steno.load_state(repo)["failed"], "precondition: the ledger came back"

        # The sentinel outlives the clobber, so the next sweep still honours it.
        config["transcribe_media"] = good
        config_path.write_text(json.dumps(config), encoding="utf-8")
        assert steno.sweep(repo) == 1, "retry must survive a concurrent sweep"
        assert not (repo / steno.RETRY_FILE).exists(), "the sentinel is consumed once"


def test_sync_is_not_wired_into_the_sweep():
    """Network I/O must never sit on the critical path of transcription: one blocked
    call has stopped this daemon twice, and the scheduler will not start a second sweep
    while one runs, so a stalled push would stop everything.

    GIVEN an origin that has a commit this clone has not fetched
    WHEN a sweep transcribes a recording
    THEN origin never receives the new commit (no push)
    THEN this clone's view of origin has not moved (no fetch or pull)
    """
    def rev(git_dir, ref):
        return subprocess.run(["git", "-C", str(git_dir), "rev-parse", ref],
                              capture_output=True, text=True, check=True).stdout.strip()

    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        origin = Path(tmp) / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        steno.git(repo, "remote", "add", "origin", str(origin))
        steno.git(repo, "push", "-q", "-u", "origin", "main")
        other = Path(tmp) / "other"
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
        subprocess.run(["git", "-C", str(other), "-c", "user.name=pc", "-c",
                        "user.email=pc@example.com", "commit", "-q", "--allow-empty",
                        "-m", "from the other machine"], check=True)
        subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "main"], check=True)
        theirs, seen = rev(origin, "main"), rev(repo, "origin/main")

        make_playable(media / "a.mp4")
        assert steno.sweep(repo) == 1
        assert rev(repo, "HEAD") != seen, "the sweep committed its record locally"
        assert rev(origin, "main") == theirs, "the sweep pushed"
        assert rev(repo, "origin/main") == seen, "the sweep fetched or pulled"


def test_identical_content_is_adopted_instead_of_re_transcribed():
    """Moving a recording from the Mac to D:\\media must not redo the work.

    Proven by making transcription impossible: the transcriber always fails, so
    a record can only appear if the existing transcript was adopted.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "moved.mp4")
        digest = steno.sha256_file(media_dir / "moved.mp4")

        # A transcript that already exists, as if the other machine made it.
        other = repo / "records" / "the-other-machine" / "already.mp4.json"
        other.parent.mkdir(parents=True)
        other.write_text(json.dumps({
            "text": "the original transcript", "language": "en",
            "segments": [{"start": 0.0, "end": 1.0, "text": "the original transcript"}],
            "sha256": digest,
            "media": "absent", "engine": "mlx_whisper", "model": "whisper-large-v3-turbo",
        }), encoding="utf-8")
        (repo / "hashes").mkdir()
        (repo / "hashes" / "the-other-machine.json").write_text(
            json.dumps({digest: ["the-other-machine/already.mp4.json"]}), encoding="utf-8")

        # Transcription cannot succeed. Any record proves adoption.
        failing = repo / "impossible.py"
        failing.write_text("#!/usr/bin/env python3\nimport sys\n"
                           "print('TRANSCRIBE_FAILED never', file=sys.stderr)\nsys.exit(1)\n",
                           encoding="utf-8")
        failing.chmod(0o755)
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        config["transcribe_media"] = str(failing)
        config_path.write_text(json.dumps(config), encoding="utf-8")

        assert steno.sweep(repo) == 1, "the transcript should have been adopted"
        assert not steno.load_state(repo).get("failed"), "nothing should have been transcribed"

        mine = steno.record_path(repo, steno.machine_id(), media_dir / "moved.mp4")
        adopted = json.loads(mine.read_text(encoding="utf-8"))
        assert adopted["text"] == "the original transcript"
        assert adopted["sha256"] == digest
        assert adopted["media"] == "present", "it is present HERE even if absent there"
        assert "locations" not in adopted, "nothing may name another machine's path"

        # And the adopting machine wrote only its own index and record.
        assert (repo / "hashes" / f"{steno.machine_id()}.json").is_file()
        untouched = json.loads((repo / "records" / "the-other-machine"
                                / "already.mp4.json").read_text(encoding="utf-8"))
        assert untouched["media"] == "absent", \
            "the other machine's record must never be edited"


def test_a_move_leaves_one_record_not_two():
    """Given a recording moved elsewhere, when it is found there, then one record."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "original.mp4")
        assert steno.sweep(repo) == 1
        assert len(list((repo / "records").rglob("*.json"))) == 1

        # The move: same bytes, new path.
        (media / "elsewhere").mkdir()
        shutil.move(str(media / "original.mp4"), str(media / "elsewhere" / "moved.mp4"))
        steno.sweep(repo)                      # adopts at the new path, old goes absent
        steno.sweep(repo)                      # consolidates

        left = list((repo / "records").rglob("*.json"))
        assert len(left) == 1, [p.name for p in left]
        assert left[0].name == "moved.mp4.json"
        assert json.loads(left[0].read_text())["media"] == "present"
        assert json.loads(left[0].read_text())["text"], "the transcript survived the move"


def _seed_other_machine(repo, digest, media_state, name="already.mp4"):
    """A record as if the other machine minted it, plus its hash index."""
    other = repo / "records" / "the-other-machine" / f"{name}.json"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text(json.dumps({
        "text": "the original transcript", "language": "en",
        "segments": [{"start": 0.0, "end": 1.0, "text": "the original transcript"}],
        "sha256": digest, "media": media_state,
        "engine": "mlx_whisper", "model": "whisper-large-v3-turbo",
    }), encoding="utf-8")
    index = repo / "hashes" / "the-other-machine.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({digest: [f"the-other-machine/{name}.json"]}),
                     encoding="utf-8")
    return other


def test_the_usb_workflow_ends_with_one_record_on_the_other_machine():
    """Mac -> USB -> PC: my record goes absent, theirs is present, mine is dropped."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "meeting.mp4")
        assert steno.sweep(repo) == 1
        mine = steno.record_path(repo, steno.machine_id(), media / "meeting.mp4")
        digest = json.loads(mine.read_text())["sha256"]

        # The file is carried to the other machine, which transcribed it there.
        (media / "meeting.mp4").unlink()
        theirs = _seed_other_machine(repo, digest, "present")

        steno.sweep(repo)          # marks mine absent
        steno.sweep(repo)          # consolidates it away

        assert not mine.exists(), "my record should have been consolidated away"
        assert theirs.is_file(), "the surviving copy must never be touched"
        assert json.loads(theirs.read_text())["media"] == "present"
        # And I stop advertising a record I no longer have.
        own = json.loads((repo / "hashes" / f"{steno.machine_id()}.json").read_text())
        assert digest not in own, own


def test_nothing_is_dropped_while_the_other_copy_is_also_absent():
    """Both sides absent is not proof of survival — keep both transcripts."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "meeting.mp4")
        assert steno.sweep(repo) == 1
        mine = steno.record_path(repo, steno.machine_id(), media / "meeting.mp4")
        digest = json.loads(mine.read_text())["sha256"]

        (media / "meeting.mp4").unlink()
        _seed_other_machine(repo, digest, "absent")     # they lost it too
        steno.sweep(repo)
        steno.sweep(repo)

        assert mine.is_file(), "NO PROOF OF SURVIVAL MEANS NO DELETION"
        assert json.loads(mine.read_text())["text"]


def test_nothing_is_dropped_before_the_other_record_has_synced():
    """The index may know of a record this machine has not pulled yet."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "meeting.mp4")
        assert steno.sweep(repo) == 1
        mine = steno.record_path(repo, steno.machine_id(), media / "meeting.mp4")
        digest = json.loads(mine.read_text())["sha256"]

        # Index claims the other machine has it; the record itself is not here.
        (media / "meeting.mp4").unlink()
        theirs = _seed_other_machine(repo, digest, "present")
        theirs.unlink()

        steno.sweep(repo)
        steno.sweep(repo)

        assert mine.is_file(), "a record that is not on disk is not proof"


def test_losing_every_copy_deletes_nothing():
    """THE safety case. No surviving copy means no deletion, ever.

    This is the rule that stops consolidation from becoming the pruning sweep
    that would have destroyed 103 records: absence alone is never sufficient.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "only.mp4")
        (media / "copy").mkdir()
        shutil.copy(media / "only.mp4", media / "copy" / "twin.mp4")
        assert steno.sweep(repo) == 2, "one transcribed, one adopted"

        # Both copies of the media vanish. Nothing is present anywhere.
        (media / "only.mp4").unlink()
        (media / "copy" / "twin.mp4").unlink()
        steno.sweep(repo)
        steno.sweep(repo)

        left = sorted(p.name for p in (repo / "records").rglob("*.json"))
        assert len(left) == 2, f"NO RECORD MAY BE DELETED, got {left}"
        for record in (repo / "records").rglob("*.json"):
            data = json.loads(record.read_text())
            assert data["media"] == "absent"
            assert data["text"], "the transcript must survive with the media gone"


def test_a_genuine_copy_keeps_both_records():
    """Two files that both still exist are two recordings on disk, not one."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "one.mp4")
        (media / "sub").mkdir()
        shutil.copy(media / "one.mp4", media / "sub" / "two.mp4")
        assert steno.sweep(repo) == 2
        steno.sweep(repo)

        left = sorted(p.name for p in (repo / "records").rglob("*.json"))
        assert left == ["one.mp4.json", "two.mp4.json"], left


def test_drop_stops_advertising_the_record_it_removed():
    """A stale index entry makes `drop` a lie: the sweep re-adopts instead."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "clip.mp4")
        assert steno.sweep(repo) == 1
        record = steno.record_path(repo, steno.machine_id(), media / "clip.mp4")
        digest = json.loads(record.read_text())["sha256"]
        assert digest in steno.hash_index(repo)

        steno.drop(repo, record)
        assert digest not in steno.hash_index(repo), "drop must withdraw its index entry"


def test_the_audit_commands_report_what_is_really_there():
    """absent and duplicates are the review surface; they must not lie."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "kept.mp4")
        (media / "sub").mkdir()
        shutil.copy(media / "kept.mp4", media / "sub" / "twin.mp4")
        make_playable(media / "vanishes.mp4", seconds=2)
        assert steno.sweep(repo) == 3

        (media / "vanishes.mp4").unlink()
        steno.sweep(repo)

        records = dict(steno.all_records(repo))
        absent = [r for r, d in records.items() if d.get("media") == "absent"]
        assert len(absent) == 1 and "vanishes" in absent[0], absent

        by_hash = {}
        for rel, data in records.items():
            by_hash.setdefault(data["sha256"], []).append(rel)
        shared = [v for v in by_hash.values() if len(v) > 1]
        assert len(shared) == 1 and len(shared[0]) == 2, shared


def test_an_idle_sweep_commits_nothing():
    """The Mac sweeps every 60s. A per-pass commit would be 1,440 a day of noise."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "clip.mp4")
        assert steno.sweep(repo) == 1

        def count():
            return int(subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"],
                                      capture_output=True, text=True).stdout.strip())

        before = count()
        steno.sweep(repo)
        steno.sweep(repo)
        assert count() == before, "a sweep with nothing to do must not commit"


def test_progress_reports_both_machines(capsys=None):
    """`how much is left?` must answer for the machine that is not here."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "clip.mp4")
        steno.sweep(repo)

        # The other machine published its own depth before going to sleep.
        steno.publish_progress(repo, "the-other-machine", 400, 6600)
        published = json.loads(
            (repo / "progress" / "the-other-machine.json").read_text(encoding="utf-8"))
        assert published == {"done": 400, "queued": 6600}
        assert "at" not in published, "a timestamp would churn a commit every sweep"

        mine = json.loads(
            (repo / "progress" / f"{steno.machine_id()}.json").read_text(encoding="utf-8"))
        assert mine["done"] == 1 and mine["queued"] == 0, mine


def test_render_accepts_a_media_path_and_reports_why_it_cannot():
    """An agent starts from the recording, and needs a branchable answer."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "meeting.mp4")

        # Watched, but not transcribed yet: waiting WILL help.
        record, status = steno.locate(repo, media / "meeting.mp4")
        assert status == "queued", status

        assert steno.sweep(repo) == 1
        # Now the media path resolves to the record, no .json in sight.
        record, status = steno.locate(repo, media / "meeting.mp4")
        assert status == "ready" and record.is_file()
        assert cli.cmd_render(
            argparse.Namespace(record=media / "meeting.mp4", format="txt"), repo) == 0

        # Outside every root: waiting will never help, and the code says so.
        outside = Path(tmp) / "elsewhere.mp4"
        outside.write_bytes(b"")
        assert cli.cmd_render(
            argparse.Namespace(record=outside, format="txt"), repo) == cli.EXIT_NOT_WATCHED

        # Ignored paths are equally hopeless, and must not read as "queued".
        ignored = media / "ignored"
        ignored.mkdir()
        make_playable(ignored / "skip.mp4")
        assert steno.locate(repo, ignored / "skip.mp4")[1] == "not-watched"


def test_render_distinguishes_set_aside_from_merely_queued():
    """A file that failed three times will never arrive; saying "soon" would lie."""
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "broken.mp4")
        failing = repo / "always-fails.py"
        failing.write_text("#!/usr/bin/env python3\nimport sys\n"
                           "print('TRANSCRIBE_FAILED no audio', file=sys.stderr)\nsys.exit(1)\n",
                           encoding="utf-8")
        failing.chmod(0o755)
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        config["transcribe_media"] = str(failing)
        config_path.write_text(json.dumps(config), encoding="utf-8")

        for _ in range(steno.MAX_ATTEMPTS):
            steno.sweep(repo)

        assert steno.locate(repo, media / "broken.mp4")[1] == "set-aside"
        assert cli.cmd_render(
            argparse.Namespace(record=media / "broken.mp4", format="txt"),
            repo) == cli.EXIT_SET_ASIDE


def test_set_aside_files_leave_the_backlog_count():
    """Six no-audio files pinned "7 to go" all morning while work was happening.

    A recording with no audio track can never be transcribed, so counting it as
    queued means the number never reaches zero and stops carrying information.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        repo = build_repo(tmp, [media])
        make_playable(media / "broken.mp4")
        failing = repo / "always-fails.py"
        failing.write_text("#!/usr/bin/env python3\nimport sys\n"
                           "print('TRANSCRIBE_FAILED no audio', file=sys.stderr)\nsys.exit(1)\n",
                           encoding="utf-8")
        failing.chmod(0o755)
        config_path = repo / "config" / f"{steno.machine_id()}.json"
        config = json.loads(config_path.read_text())
        config["transcribe_media"] = str(failing)
        config_path.write_text(json.dumps(config), encoding="utf-8")

        for _ in range(steno.MAX_ATTEMPTS):
            steno.sweep(repo)

        steno.progress(repo)
        mine = json.loads(
            (repo / "progress" / f"{steno.machine_id()}.json").read_text(encoding="utf-8"))
        assert mine == {"done": 0, "queued": 0}, mine

        # The sweep publishes the same number without being asked.
        steno.sweep(repo)
        swept = json.loads(
            (repo / "progress" / f"{steno.machine_id()}.json").read_text(encoding="utf-8"))
        assert swept["queued"] == 0, swept

        # Dropped from the backlog, but never silently: status still counts it
        # as failed, and `steno retry` must put it straight back.
        assert len(steno.set_aside(steno.load_state(repo))) == 1
        steno.request_retry(repo)
        steno.sweep(repo)          # the sweep, not retry, clears the ledger
        steno.progress(repo)
        requeued = json.loads(
            (repo / "progress" / f"{steno.machine_id()}.json").read_text(encoding="utf-8"))
        assert requeued["queued"] == 1, requeued


def test_reindex_rebuilds_what_the_sweep_recorded():
    """The index is derived; losing it must not mean re-transcribing."""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "clip.mp4")
        assert steno.sweep(repo) == 1
        built = steno.hash_index(repo)
        assert built, "the sweep must index what it transcribes"

        shutil.rmtree(repo / "hashes")
        assert steno.hash_index(repo) == {}
        steno.reindex(repo)
        assert steno.hash_index(repo) == built, "reindex must reproduce it exactly"


def test_a_wedged_repo_is_healed_and_never_freezes_the_daemon():
    """The worst reachable state: mid-merge, so git refuses every commit.

    Left alone this stops transcription entirely while looking like a working
    daemon — the sweep keeps running and keeps recording nothing.
    """
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])

        # Manufacture a real conflict: two branches editing one line differently.
        shared = repo / ".stenoignore"
        shared.write_text("seed\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "seed"], check=True)
        subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "other"], check=True)
        shared.write_text("from the PC\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "commit", "-qam", "pc"], check=True)
        subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)
        shared.write_text("from the Mac\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "commit", "-qam", "mac"], check=True)
        subprocess.run(["git", "-C", str(repo), "merge", "other"], capture_output=True)

        assert steno.wedged(repo), "precondition: the repo really is stuck mid-merge"

        # The sweep must refuse rather than transcribe into a repo it cannot commit to.
        make_playable(media_dir / "clip.mp4")
        assert steno.sweep(repo) == 0
        assert not list((repo / "records").rglob("*.json"))

        # And recovery must restore a committable tree without losing commits.
        before = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"],
                                capture_output=True, text=True).stdout.strip()
        assert steno.unwedge(repo, "test")
        assert not steno.wedged(repo), "the repo must not stay wedged"
        after = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"],
                               capture_output=True, text=True).stdout.strip()
        assert before == after, "aborting a merge must not discard commits"
        assert steno.sweep(repo) == 1, "the daemon must be able to record again"


def test_shared_append_only_files_cannot_conflict():
    """Both machines append to these and commit; union takes both sides."""
    attributes = (Path(__file__).resolve().parent.parent / ".gitattributes").read_text(
        encoding="utf-8")
    for shared in (".stenoignore", ".stenoignore-sha"):
        assert f"{shared}" in attributes and "merge=union" in attributes, \
            f"{shared} must be union-merged or two appends wedge the repo"


def test_the_peer_ssh_call_closes_stdin():
    """ssh forwards stdin to the remote command and blocks until it closes.

    Under a scheduler stdin never closes, so the identical command that takes
    seconds in a terminal hung until the 600s timeout fired.
    """
    source = Path(gitops.__file__).read_text(encoding="utf-8")
    call = source.split('"ssh", "-o", "BatchMode=yes"', 1)[1].split(")", 1)[0]
    assert "stdin=subprocess.DEVNULL" in call, "ssh must not inherit stdin"


def test_only_the_always_on_machine_drives_the_peer():
    """sync_peer belongs on the PC, never the Mac.

    A laptop cannot drive a schedule it sleeps through, and two machines each
    driving the other is an infinite recursion of ssh calls.
    """
    configs = (Path(__file__).resolve().parent.parent / "config")
    # The count is the invariant, not which machine: naming one made this pass
    # only on the exact pair of machines it was written on. example.json is
    # documentation, not a machine, so it does not count as a driver.
    drivers = [c.name for c in configs.glob("*.json")
               if c.name != "example.json"
               and "sync_peer" in json.loads(c.read_text(encoding="utf-8"))]
    assert len(drivers) <= 1, \
        f"exactly one machine may drive the other, got {drivers}"


def test_both_schedulers_define_a_separate_sync_job():
    repo = Path(__file__).resolve().parent.parent
    plist = (repo / "daemon" / "com.steno.sync.plist").read_text(encoding="utf-8")
    assert "<string>sync</string>" in plist
    assert "<integer>300</integer>" in plist, "5 minutes"
    task = (repo / "daemon" / "steno-sync-task.xml").read_text(encoding="utf-8")
    assert "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in task
    assert "<TimeTrigger>" in task and "PT5M" in task


def test_model_is_recorded_as_a_name_not_a_local_path():
    """Both machines run the same weights; records must say so comparably."""
    assert steno.model_name("mlx-community/whisper-large-v3-turbo") == "whisper-large-v3-turbo"
    assert steno.model_name(r"F:\whisper.cpp\models\ggml-large-v3-turbo.bin") == "ggml-large-v3-turbo"
    assert steno.model_name("whisper-large-v3-turbo") == "whisper-large-v3-turbo"
    assert steno.model_name("nemo-parakeet-tdt-0.6b-v3") == steno.model_name("mlx-community/parakeet-tdt-0.6b-v3")


def test_the_scheduler_definitions_forbid_overlapping_runs():
    """Concurrency 1 is the scheduler's job; assert both definitions say so."""
    repo = Path(__file__).resolve().parent.parent
    plist = (repo / "daemon" / "com.steno.sweep.plist").read_text(encoding="utf-8")
    assert "StartInterval" in plist and "60" in plist
    task = (repo / "daemon" / "steno-sweep-task.xml").read_text(encoding="utf-8")
    assert "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in task


def test_the_windows_task_starts_without_waiting_for_a_logon():
    """A LogonTrigger alone leaves the task Ready but never scheduled."""
    repo = Path(__file__).resolve().parent.parent
    task = (repo / "daemon" / "steno-sweep-task.xml").read_text(encoding="utf-8")
    assert "<TimeTrigger>" in task, "install would register a task that never runs"
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in task



def test_a_git_call_waits_out_the_other_job_s_index_lock():
    """The sweep and the sync are separate jobs sharing one data repo, so they
    collide on `.git/index.lock`. Losing that race must cost a pause, not the pass.

    Before this, a single collision raised out of commit() and killed the whole
    sweep — which is exactly what happened the first time the PC had a real
    backlog of records to flip.
    """
    with tempfile.TemporaryDirectory() as tmp:
        repo = build_repo(tmp, [])
        lock = steno.data_root(repo) / ".git" / "index.lock"
        lock.write_text("", encoding="utf-8")
        threading.Timer(1.0, lock.unlink).start()

        started = time.monotonic()
        done = steno.git(repo, "add", "-A")

        assert done.returncode == 0, f"gave up on a lock that cleared: {done.stderr}"
        assert time.monotonic() - started >= 1.0, "did not actually wait for the lock"


def test_a_lock_that_never_clears_still_raises():
    """The retry must not become a way to silently swallow a real fault. A lock a
    live process still owns is never deleted here — deleting it is how a repo gets
    corrupted — so the error has to surface once the patience runs out.
    """
    with tempfile.TemporaryDirectory() as tmp:
        repo = build_repo(tmp, [])
        (steno.data_root(repo) / ".git" / "index.lock").write_text("", encoding="utf-8")
        patience = gitops.LOCK_RETRIES, gitops.LOCK_PAUSE
        gitops.LOCK_RETRIES, gitops.LOCK_PAUSE = 2, 0.01
        try:
            raised = False
            try:
                steno.git(repo, "add", "-A")
            except subprocess.CalledProcessError:
                raised = True
            assert raised, "a permanently locked repo must raise, not report success"
        finally:
            gitops.LOCK_RETRIES, gitops.LOCK_PAUSE = patience


if __name__ == "__main__":
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        sys.exit("ffmpeg/ffprobe required")
    # Otherwise the whole suite silently depends on the laptop being plugged in:
    # the sweep refuses to transcribe on battery, so every test that expects a
    # record fails with a misleading message. The two tests that care about
    # battery behaviour patch this themselves.
    state.on_battery = lambda: False
    failures = 0
    for name, test in sorted(globals().items()):
        if name.startswith("test_"):
            try:
                test()
                print(f"  ok    {name}")
            except AssertionError as failure:
                print(f"  FAIL  {name}: {failure}")
                failures += 1
    print("ok" if not failures else f"{failures} FAILED")
    sys.exit(1 if failures else 0)


def test_waiting_forgets_files_that_moved_or_are_now_ignored():
    """GIVEN a partial recording that is then deleted, and one under a folder then ignored
    WHEN a full sweep runs
    THEN neither is still counted as waiting
    THEN a partial recording that is still there is still waiting"""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        (media_dir / "skip").mkdir(parents=True)
        repo = build_repo(tmp, [media_dir])
        partial = b"\x1a\x45\xdf\xa3" + b"\x00" * 300000
        moved, ignored, live = (media_dir / "moved.mkv", media_dir / "skip" / "old.mkv",
                                media_dir / "live.mkv")
        for f in (moved, ignored, live):
            f.write_bytes(partial)
        steno.sweep(repo)
        assert steno.status(repo)["waiting"] == 3

        moved.unlink()
        config = repo / "config" / f"{steno.machine_id()}.json"
        data = json.loads(config.read_text())
        data["ignore"] = [*data.get("ignore", []), "**/skip/**"]
        config.write_text(json.dumps(data))
        steno.sweep(repo)

        assert sorted(steno.load_state(repo)["pending"]) == [str(live)]
        assert steno.status(repo)["waiting"] == 1


def test_a_cut_short_sweep_keeps_what_it_did_not_look_at():
    """GIVEN two partial recordings already waiting and a third finished one
    WHEN a sweep stops after one file (limit)
    THEN the files it never reached are still waiting"""
    with tempfile.TemporaryDirectory() as tmp:
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        repo = build_repo(tmp, [media_dir])
        make_playable(media_dir / "a.mp4")
        for name in ("y.mkv", "z.mkv"):
            (media_dir / name).write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 300000)
        state = steno.load_state(repo)
        state["pending"] = {str(media_dir / n): {"size": 1, "grew_at": time.time()}
                            for n in ("y.mkv", "z.mkv")}
        steno.save_state(state, repo)

        steno.sweep(repo, limit=1)

        assert {str(media_dir / "y.mkv"), str(media_dir / "z.mkv")} <= \
            set(steno.load_state(repo)["pending"])
