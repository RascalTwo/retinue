"""Clips: real ffmpeg over a generated OBS-style recording, here and on a fake PC.

The recording has three audio tracks, each a sine at its own pitch, so which track a
clip came from is read off the audio itself (zero crossings), not off our own code.
The PC is `tests/fake_ssh.py` installed as `ssh` first on PATH: it applies cmd.exe and
MSVCRT quoting rules to the command string and runs it here against a fake drive.
"""

import array
import io
import itertools
import json
import os
import shlex
import shutil
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import steno  # noqa: E402
from steno import clips  # noqa: E402
from steno.api import create_app  # noqa: E402
from stenocli import cli  # noqa: E402
from test_cli import write_record  # noqa: E402
from test_sweep import build_repo  # noqa: E402

PITCH = {"mix": 300, "remote": 700, "mic": 1500}
PC = "desktop-fake"
# Everything cmd.exe would mangle if the quoting were wrong: spaces, &, %VAR%, ^.
PC_MEDIA = "D:\\rec\\call & 100%PATH% ^x.mkv"


def obs_recording(path, tracks=("mix", "remote", "mic"), seconds=6):
    """A real mkv laid out as OBS writes it: video, then audio tracks 1..n."""
    argv = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
            "-i", f"color=c=black:s=32x32:d={seconds}"]
    for name in tracks:
        argv += ["-f", "lavfi", "-i", f"sine=f={PITCH[name]}:r=16000:d={seconds}"]
    argv += ["-map", "0:v"] + [a for i in range(len(tracks)) for a in ("-map", f"{i + 1}:a")]
    subprocess.run([*argv, "-c:a", "pcm_s16le", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def pitch(data):
    """Dominant frequency of a mono 16-bit WAV, from its zero crossings."""
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getnchannels(), w.getframerate()) == (1, clips.RATE)
        pcm = array.array("h", w.readframes(w.getnframes()))
    crossings = sum(1 for a, b in itertools.pairwise(pcm) if (a < 0) != (b < 0))
    return crossings / 2 / (len(pcm) / clips.RATE)


def near(freq, name):
    return abs(freq - PITCH[name]) < PITCH[name] * 0.05


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A catalog with a local 3-track call, a local 1-track old one, and a 3-track call
    on a fake PC reachable as `fakepc`; clip cache and PATH pointed into tmp."""
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    config = repo / "config" / f"{steno.machine_id()}.json"
    conf = json.loads(config.read_text(encoding="utf-8"))
    conf["media_hosts"] = {PC: "fakepc"}
    config.write_text(json.dumps(conf), encoding="utf-8")

    call = obs_recording(media / "call.mkv")
    old = obs_recording(media / "old.mkv", tracks=("mix",))
    here = steno.machine_id()
    write_record(repo, steno.record_relpath(here, call), sha256="c" * 64)
    write_record(repo, steno.record_relpath(here, old), sha256="0" * 64)

    drive = tmp_path / "pc"
    (drive / "D" / "rec").mkdir(parents=True)
    shutil.copy(call, drive / "D" / "rec" / "call & 100%PATH% ^x.mkv")
    pc_record = write_record(repo, steno.record_relpath(PC, PC_MEDIA), sha256="p" * 64)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "ssh"
    fake.write_text(f"#!{sys.executable}\n" + (HERE / "fake_ssh.py").read_text("utf-8"),
                    encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_PC_ROOT", str(drive))
    monkeypatch.setenv("STENO_CLIP_CACHE", str(tmp_path / "cache"))
    return {"repo": repo, "call": call, "old": old, "pc": pc_record, "drive": drive,
            "cache": tmp_path / "cache", "tmp": tmp_path}


def api(repo):
    return TestClient(create_app(repo), base_url="http://127.0.0.1")


# --- which audio -------------------------------------------------------------------


@pytest.mark.parametrize("track", ["mix", "remote", "mic"])
def test_each_track_is_the_obs_track_it_names(world, track):
    """GIVEN an OBS recording (1 mix, 2 screen capture, 3 mic)
    WHEN a track is clipped
    THEN the audio is that track's
    THEN it is exactly as long as asked"""
    data, used = clips.clip(world["repo"], world["call"], 1.0, 3.5, track)
    assert used == track and near(pitch(data), track)
    with wave.open(io.BytesIO(data)) as w:
        assert w.getnframes() == int(2.5 * clips.RATE)


def test_an_old_single_track_recording_falls_back_to_the_mix_and_says_so(world):
    """GIVEN a recording with only the mix track
    WHEN its remote track is asked for over the API
    THEN the mix is served
    THEN the response says the track it really is"""
    got = api(world["repo"]).get("/api/clip", params={
        "record": str(world["old"]), "start": 0, "end": 1, "track": "remote"})
    assert got.status_code == 200 and got.headers["content-type"] == "audio/wav"
    assert got.headers["x-steno-track"] == "mix" and near(pitch(got.content), "mix")


def test_a_peer_recording_streams_over_ssh_and_matches_a_local_cut(world):
    """GIVEN the same media on the fake PC, under a name full of cmd.exe metacharacters
    WHEN its record is clipped
    THEN ssh streams exactly the audio a local cut of that file gives
    THEN nothing was written on the PC"""
    remote, used = clips.clip(world["repo"], world["pc"], 2.0, 4.0, "remote")
    local, _ = clips.clip(world["repo"], world["call"], 2.0, 4.0, "remote")
    assert used == "remote" and remote == local and near(pitch(remote), "remote")
    assert sorted(p.name for p in world["drive"].rglob("*")) == [
        "D", "call & 100%PATH% ^x.mkv", "rec"], "something was written on the PC"


def test_records_are_addressed_relative_to_records_too(world):
    """GIVEN a record addressed relative to records/
    WHEN it is clipped over the API
    THEN the named track's audio comes back"""
    relative = world["pc"].relative_to(steno.records_dir(world["repo"]))
    got = api(world["repo"]).get("/api/clip", params={
        "record": str(relative), "start": 0, "end": 1, "track": "mic"})
    assert got.status_code == 200 and near(pitch(got.content), "mic")


# --- the cache ---------------------------------------------------------------------


def test_a_second_request_is_served_from_the_cache(world):
    """GIVEN a clip already cut
    WHEN the media disappears
    THEN the same clip still comes back (from the cache)
    THEN a different range reports the media absent"""
    first = clips.clip(world["repo"], world["call"], 0.0, 1.0, "mic")
    world["call"].rename(world["call"].with_suffix(".gone"))
    assert clips.clip(world["repo"], world["call"], 0.0, 1.0, "mic") == first
    with pytest.raises(clips.MediaAbsent):
        clips.clip(world["repo"], world["call"], 1.0, 2.0, "mic")


def test_the_cache_evicts_the_least_recently_used_past_its_cap(world):
    """GIVEN a cache capped at two and a half clips
    WHEN A and B are cut, A is replayed, and C is cut
    WHEN the media then disappears
    THEN A and C still play (cached)
    THEN B, the least recently used, is gone: asking for it finds no media"""
    size = len(clips.clip(world["repo"], world["call"], 0, 1, cache=clips.Cache(
        world["tmp"] / "probe"))[0])
    cache = clips.Cache(world["tmp"] / "lru", cap=int(size * 2.5))

    def cut(start):
        return clips.clip(world["repo"], world["call"], start, start + 1, cache=cache)

    cut(0)
    cut(1)
    cut(0)                   # A is used again: now B is the oldest
    cut(2)
    world["call"].rename(world["call"].with_suffix(".gone"))
    cut(0)
    cut(2)
    with pytest.raises(clips.MediaAbsent):
        cut(1)


# --- failures the UI shows ------------------------------------------------------------


def status(world, record, **params):
    got = api(world["repo"]).get("/api/clip", params={
        "record": str(record), "start": 0, "end": 1, **params})
    return got.status_code, got.json()["detail"].get("reason")


def test_an_unreachable_peer_is_a_503_saying_so(world, monkeypatch):
    """GIVEN a PC whose ssh fails the way an asleep or off-tailnet host does
    WHEN one of its recordings is clipped
    THEN the answer is 503 peer-unreachable"""
    monkeypatch.setenv("FAKE_PC_DOWN", "1")
    assert status(world, world["pc"]) == (503, "peer-unreachable")


def test_a_peer_with_no_configured_host_is_a_503_naming_the_fix(world):
    """GIVEN no media_hosts entry for the PC
    WHEN one of its recordings is clipped
    THEN the answer is 503 no-peer-host
    THEN the message names the config key to add"""
    config = world["repo"] / "config" / f"{steno.machine_id()}.json"
    conf = json.loads(config.read_text(encoding="utf-8"))
    del conf["media_hosts"]
    config.write_text(json.dumps(conf), encoding="utf-8")
    got = api(world["repo"]).get("/api/clip", params={"record": str(world["pc"]),
                                                      "start": 0, "end": 1})
    assert got.status_code == 503 and got.json()["detail"]["reason"] == "no-peer-host"
    assert "media_hosts" in got.json()["detail"]["message"]


def test_no_ffmpeg_on_the_peer_is_a_503(world, monkeypatch):
    """GIVEN a PC with no ffmpeg on its PATH
    WHEN one of its recordings is clipped
    THEN the answer is 503 ffmpeg-missing"""
    monkeypatch.setenv("FAKE_PC_PATH", str(world["tmp"] / "empty"))
    assert status(world, world["pc"]) == (503, "ffmpeg-missing")


def test_no_ffmpeg_here_is_a_503(world, monkeypatch):
    """GIVEN no ffmpeg on this machine's PATH
    WHEN a local recording is clipped
    THEN the answer is 503 ffmpeg-missing"""
    monkeypatch.setenv("PATH", str(world["tmp"] / "empty"))
    assert status(world, world["call"]) == (503, "ffmpeg-missing")


def test_media_gone_here_or_on_the_peer_is_a_404(world):
    """GIVEN media deleted on the PC, then here
    WHEN each record is clipped
    THEN both answer 404 media-absent"""
    (world["drive"] / "D" / "rec" / "call & 100%PATH% ^x.mkv").unlink()
    assert status(world, world["pc"]) == (404, "media-absent")
    world["old"].unlink()
    assert status(world, world["old"]) == (404, "media-absent")


def test_nothing_outside_the_catalog_is_served(world):
    """GIVEN a file outside the catalog, and a path climbing out of records/
    WHEN either is clipped over the API
    THEN both answer 404 no-such-record"""
    assert status(world, "/etc/passwd") == (404, "no-such-record")
    assert status(world, "../config/x.json") == (404, "no-such-record")


def test_a_clip_longer_than_the_limit_is_a_422(world):
    """GIVEN a catalogued recording
    WHEN 0-500 s is asked for, past the 120 s clip limit
    THEN the answer is 422 bad-range"""
    assert status(world, world["call"], end=500) == (422, "bad-range")


def test_an_unknown_track_is_a_422(world):
    """GIVEN a catalogued recording
    WHEN a track that OBS never writes is asked for
    THEN the answer is 422"""
    got = api(world["repo"]).get("/api/clip", params={
        "record": str(world["call"]), "start": 0, "end": 1, "track": "left"})
    assert got.status_code == 422


# --- the CLI ----------------------------------------------------------------------------


def test_the_cli_writes_what_the_api_serves(world, tmp_path, monkeypatch):
    """GIVEN the CLI and the API each with a cache of its own (so neither can replay
    the other's bytes)
    WHEN both clip the same second of a PC recording's mic track
    THEN the file the CLI wrote is byte-identical to what the API served
    THEN it is the mic track"""
    out = tmp_path / "clip.wav"
    monkeypatch.setenv("STENO_CLIP_CACHE", str(tmp_path / "cli-cache"))
    assert cli.main(["clip", str(world["pc"]), "1", "2", "--track", "mic", "-o", str(out)],
                    world["repo"]) == 0
    monkeypatch.setenv("STENO_CLIP_CACHE", str(tmp_path / "api-cache"))
    served = api(world["repo"]).get("/api/clip", params={
        "record": str(world["pc"]), "start": 1, "end": 2, "track": "mic"})
    assert served.status_code == 200
    assert out.read_bytes() == served.content
    assert near(pitch(served.content), "mic")


def test_the_cli_clips_media_outside_the_catalog(world, tmp_path, capsys):
    """GIVEN a one-track file that is not in the catalog
    WHEN the CLI clips its mic track
    THEN it writes the mix
    THEN it says on stderr that there was no mic track"""
    loose = obs_recording(tmp_path / "loose.mkv", tracks=("mix",))
    out = tmp_path / "loose.wav"
    assert cli.main(["clip", str(loose), "0", "1", "--track", "mic", "-o", str(out)],
                    world["repo"]) == 0
    assert near(pitch(out.read_bytes()), "mix")
    assert "no mic track" in capsys.readouterr().err


def test_the_cli_reports_a_failure_by_its_reason_and_exit_code(world, tmp_path, capsys):
    """GIVEN a PC recording whose media was deleted
    WHEN the CLI clips it
    THEN it exits with media-absent's code
    THEN stderr names the reason"""
    (world["drive"] / "D" / "rec" / "call & 100%PATH% ^x.mkv").unlink()
    code = cli.main(["clip", str(world["pc"]), "0", "1", "-o", str(tmp_path / "x.wav")],
                    world["repo"])
    assert code == clips.MediaAbsent.exit_code
    assert "media-absent" in capsys.readouterr().err


# --- quoting for the peer's shell ------------------------------------------------------

from fake_ssh import cmd_split  # noqa: E402


@pytest.mark.parametrize("name", [
    "D:\\rec\\%x y\\a.mkv",           # a backslash right before an inserted quote
    "D:\\rec\\%PATH%\\b.mkv", "%PATH%", "a & b", "a ^ b", "D:\\trailing dir\\",
    "D:\\two\\\\%%\\c d.mkv", "100% & ^%PATH^%", "-y x"])
def test_cmd_quoting_reaches_ffmpeg_as_exactly_one_unchanged_argument(name):
    """GIVEN a hostile Windows file name
    WHEN it is quoted for cmd.exe
    THEN cmd's caret pass and MSVCRT's split hand the program exactly that one argument"""
    assert cmd_split(f"ffmpeg -i {clips.cmd_quote(name)} -") == ["ffmpeg", "-i", name, "-"]


@pytest.mark.parametrize("name", ["D:\\a\nb.mkv", "D:\\a\rb.mkv", "a\x00b", "a\x1bb",
                                  "a\tb"])
def test_cmd_quoting_refuses_a_control_character(name):
    """GIVEN a file name holding a control character (CR and LF end a cmd.exe line)
    WHEN it is quoted for cmd.exe
    THEN it is refused, since no quoting keeps it one argument"""
    with pytest.raises(ValueError):
        clips.cmd_quote(name)


def test_a_posix_peer_is_quoted_for_sh_whatever_the_path_looks_like(world):
    """GIVEN a posix peer serving a drive-letter-looking path full of sh syntax
    WHEN the command is built
    THEN sh splits it back into exactly the argv"""
    argv = clips.ffmpeg_argv("D:/rec/$(touch x) `y`.mkv", 0, 1, "a:0")
    assert shlex.split(clips.remote_command(argv, argv[7], "posix")) == argv


def test_a_cmd_peer_refuses_a_path_that_is_not_a_drive_letters(world):
    """GIVEN a peer configured as cmd
    WHEN asked for a POSIX path
    THEN it refuses, naming the fix, rather than quote a Mac path for cmd.exe"""
    argv = clips.ffmpeg_argv("/home/j/x.mkv", 0, 1, "a:0")
    with pytest.raises(clips.NoPeerHost, match="posix"):
        clips.remote_command(argv, "/home/j/x.mkv", "cmd")


def test_the_peer_host_and_shell_are_read_from_config(world):
    """GIVEN media_hosts in its {host, shell} form
    WHEN a PC recording is clipped
    THEN it is cut on that host and the named track comes back"""
    config = world["repo"] / "config" / f"{steno.machine_id()}.json"
    conf = json.loads(config.read_text(encoding="utf-8"))
    conf["media_hosts"] = {PC: {"host": "fakepc", "shell": "cmd"}}
    config.write_text(json.dumps(conf), encoding="utf-8")
    remote, _ = clips.clip(world["repo"], world["pc"], 2.0, 3.0, "mic")
    assert near(pitch(remote), "mic")


# --- the cache under load ----------------------------------------------------------------


def test_concurrent_writers_of_one_clip_all_succeed(world):
    """GIVEN eight threads caching the same clip at once (one pid)
    WHEN they all write it
    THEN none fails
    THEN one intact clip is left"""
    cache = clips.Cache(world["tmp"] / "race")
    data = clips.wav(b"\0\0" * 1600)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: cache.put("k", "mix", data), range(80)))
    assert cache.get("k") == (data, "mix")
    assert [p.name for p in cache.root.iterdir()] == ["k.mix.wav"]


def test_the_cache_is_private_and_sheds_abandoned_temp_files(world):
    """GIVEN a world-readable cache dir holding a temp file abandoned long ago
    WHEN a clip is cached
    THEN the dir is readable by this user only
    THEN the abandoned file is gone"""
    cache = clips.Cache(world["tmp"] / "private")
    cache.root.mkdir(mode=0o755)
    abandoned = cache.root / "old.tmp"
    abandoned.write_bytes(b"x")
    os.utime(abandoned, (0, 0))
    cache.put("k", "mix", clips.wav(b""))
    assert cache.root.stat().st_mode & 0o777 == 0o700
    assert not abandoned.exists()


# --- failures found before anything runs --------------------------------------------------


def test_a_clip_past_the_end_is_a_422_and_never_cached(world):
    """GIVEN a 6 s recording
    WHEN 10-11 s is asked for, twice
    THEN both answers are 422 past-end (the empty audio was not cached)
    THEN nothing is in the cache"""
    for _ in range(2):
        assert status(world, world["call"], start=10, end=11) == (422, "past-end")
    assert not list(world["cache"].glob("*.wav"))


def test_a_record_marked_absent_is_a_404_without_asking_the_peer(world, monkeypatch):
    """GIVEN a PC record whose media the sweep marked absent
    GIVEN a PC that would answer ffmpeg-missing if asked
    WHEN it is clipped
    THEN the answer is media-absent: nothing was run on the PC"""
    record = write_record(world["repo"], steno.record_relpath(PC, "D:\\rec\\gone.mkv"),
                          media="absent")
    monkeypatch.setenv("FAKE_PC_PATH", str(world["tmp"] / "empty"))
    assert status(world, record) == (404, "media-absent")


def test_a_local_ffmpeg_that_hangs_is_a_clip_failure_not_an_unreachable_peer(world,
                                                                             monkeypatch):
    """GIVEN a local ffmpeg that hangs
    WHEN a local cut times out
    THEN it is a clip failure, not a peer-unreachable one"""
    slow = world["tmp"] / "slowbin"
    slow.mkdir()
    (slow / "ffmpeg").write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    (slow / "ffmpeg").chmod(0o755)
    monkeypatch.setenv("PATH", f"{slow}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(clips.ClipError) as failed:
        clips.cut(world["call"], 0, 1, timeout=1)
    assert failed.value.reason == "clip-failed"


def test_a_lines_video_is_cut_as_mp4_and_an_audio_only_recording_says_so(tmp_path):
    """GIVEN a recording with video and one without
    WHEN a review card asks for a line's video
    THEN the first answers a small MP4 of that span, the second 404 no-video"""
    from test_speakers import meeting, meeting_record
    media = meeting(tmp_path / "call.mkv", 20)
    record = meeting_record(tmp_path, media)
    rel = steno.paths.relpath_of(tmp_path, record)
    data = clips.video(tmp_path, rel, 1.0, 4.0, cache=clips.Cache(tmp_path / "cache"))
    assert data[4:8] == b"ftyp" and len(data) > 1000
    assert data.index(b"moov") < data.index(b"mdat"), "the index first: the player knows the length at once"
    audio = tmp_path / "talk.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=10", str(audio)], check=True)
    rec2 = meeting_record(tmp_path, audio)
    with pytest.raises(clips.NoVideo):
        clips.video(tmp_path, steno.paths.relpath_of(tmp_path, rec2), 1.0, 4.0,
                    cache=clips.Cache(tmp_path / "cache"))


def test_an_evened_out_clip_brings_a_quiet_voice_up(tmp_path):
    """GIVEN a recording whose second half is far quieter than its first
    WHEN its clip is asked for evened out
    THEN the quiet half comes up near the loud one; asked plain, it stays as recorded"""
    import array
    loud = tmp_path / "swing.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=300:d=4",
                    "-af", "volume='if(lt(t,2),1,0.03)':eval=frame", "-ar", "16000", str(loud)], check=True)
    rms = lambda pcm: (sum(x * x for x in pcm) / len(pcm)) ** 0.5
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(loud), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    plain = array.array("h", raw)
    even = array.array("h", clips.even_out(raw))
    half = len(plain) // 2
    assert rms(plain[half:]) < rms(plain[:half]) / 5
    assert rms(even[half + 8000:]) > rms(even[:half - 8000]) / 8
