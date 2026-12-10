"""What a recording's call audio and screen carried (steno/capture.py), on media ffmpeg
generates here laid out as OBS writes it: v:0, a:0 All, a:1 Output (call), a:2 Input (mic)."""

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from test_sweep import build_repo  # first: puts the steno package on sys.path

import steno  # noqa: E402
from steno import capture  # noqa: E402
from steno.api import create_app  # noqa: E402
from stenocli import cli  # noqa: E402

SECONDS = 70


def obs_like(path, output="sine", mic="sine", video="white", seconds=SECONDS,
             output_off=None, video_off=None):
    """An OBS-shaped recording. output/mic: "sine" (someone talking) or "silent".
    output_off/video_off: a (from, to) span in which the call goes digitally silent or
    the screen black, as when that OBS source is switched off mid-meeting."""
    def off(span, silence):
        return "" if span is None else f",{silence}:enable='between(t,{span[0]},{span[1]})'"
    source = {"sine": f"sine=f=330:d={seconds}:sample_rate=48000",
              "silent": f"anullsrc=r=48000:cl=mono:d={seconds}"}
    inputs = ["-f", "lavfi", "-i", f"color=c={video}:s=64x64:r=5:d={seconds}"
              + off(video_off, "drawbox=c=black:t=fill")]
    for kind, span in (("sine", None), (output, output_off), (mic, None)):
        inputs += ["-f", "lavfi", "-i", source[kind] + off(span, "volume=0")]
    maps = ["-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a"]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, *maps, "-c:v", "libx264",
                    "-g", "10", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    "-f", "matroska", str(path)],
                   check=True)
    return path


def verdict(out):
    return out["remote"], out["video"]


# --- assess: finished recordings ----------------------------------------------------


def test_sources_off_read_silent_and_black(tmp_path):
    """GIVEN a recording whose call track is digitally silent and whose screen is black
    WHEN it is assessed
    THEN it reads silent and black, all of it
    THEN it says when it was checked"""
    out = capture.assess(obs_like(tmp_path / "off.mkv", output="silent", video="black"))
    assert verdict(out) == ("silent", "black")
    assert (out["remote_silent"], out["video_black"]) == (1.0, 1.0)
    assert out["checked"]


def test_a_healthy_capture_is_ok(tmp_path):
    """GIVEN a recording with call audio and a bright screen throughout
    WHEN it is assessed
    THEN it reads ok, none of it silent or black"""
    out = capture.assess(obs_like(tmp_path / "ok.mkv"))
    assert verdict(out) == ("ok", "ok")
    assert (out["remote_silent"], out["video_black"]) == (0.0, 0.0)


def test_no_output_track_and_no_video_say_so(tmp_path):
    """GIVEN a single-track audio file
    WHEN it is assessed
    THEN there is no call track and no video, which is neither silent nor black"""
    single = tmp_path / "single.mkv"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=d=3", "-c:a", "aac", str(single)], check=True)
    assert verdict(capture.assess(single)) == ("absent-track", "none")


def test_a_screen_switched_off_midway_is_partial_not_ok(tmp_path):
    """GIVEN a recording whose screen went black 40 s into 70 (43% black: 2026-09-24
          09-12-11.mkv was 47%)
    WHEN it is assessed
    THEN the video reads partial, with how much was black"""
    out = capture.assess(obs_like(tmp_path / "off.mkv", video_off=(40, SECONDS)))
    assert out["video"] == "partial"
    assert 0.3 < out["video_black"] < 0.5


def test_a_screen_black_only_at_the_end_is_partial(tmp_path, monkeypatch):
    """GIVEN a black tail of TAIL_S (30 s here) on a 200 s recording: under 20% black
    WHEN it is assessed
    THEN the video reads partial: it ended black, however little of it that was"""
    monkeypatch.setattr(capture, "TAIL_S", 30)
    out = capture.assess(obs_like(tmp_path / "tail.mkv", seconds=200, video_off=(165, 200)))
    assert out["video_black"] < capture.PARTIAL_BLACK
    assert out["video"] == "partial"


def test_call_audio_switched_off_before_the_end_is_partial(tmp_path, monkeypatch):
    """GIVEN a call track digitally silent for the last 80 s of 200 (TAIL_S 60 here)
    WHEN it is assessed
    THEN the call reads partial, not silent (40%) and not ok"""
    monkeypatch.setattr(capture, "TAIL_S", 60)
    out = capture.assess(obs_like(tmp_path / "tail.mkv", seconds=200, output_off=(120, 200)))
    assert out["remote"] == "partial"
    assert out["remote_silent"] == 0.4


def test_a_long_quiet_stretch_mid_call_is_still_ok(tmp_path, monkeypatch):
    """GIVEN a call track silent for 70 s in the middle of 200 (nobody remote talking: a
          healthy 13-minute call measured 26% silent), talking again by the end
    WHEN it is assessed
    THEN the call reads ok"""
    monkeypatch.setattr(capture, "TAIL_S", 60)
    out = capture.assess(obs_like(tmp_path / "quiet.mkv", seconds=200, output_off=(40, 110)))
    assert out["remote"] == "ok"
    assert out["remote_silent"] == 0.35


# --- the sweep, the API and the CLI ------------------------------------------------


def test_the_sweep_stores_capture_on_the_record_and_the_api_shows_it(tmp_path):
    """GIVEN a recording with its call audio and screen off, under a watched root
    WHEN the sweep transcribes it
    THEN its record carries the verdict
    THEN the recordings list and the transcript both show it"""
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    obs_like(media / "call.mkv", output="silent", video="black")
    assert steno.sweep(repo) == 1
    record = json.loads(steno.record_path(repo, steno.machine_id(), media / "call.mkv")
                        .read_text(encoding="utf-8"))
    assert verdict(record["capture"]) == ("silent", "black")
    api = TestClient(create_app(repo), base_url="http://127.0.0.1")
    (listed,) = api.get("/api/recordings").json()["records"]
    assert verdict(listed["capture"]) == ("silent", "black")
    shown = api.get("/api/transcript", params={"record": listed["record"]}).json()
    assert verdict(shown["capture"]) == ("silent", "black")


def test_steno_capture_prints_how_much_was_silent_and_exits_zero(tmp_path, capsys):
    """GIVEN a recording with the call audio and screen sources off
    WHEN `steno capture` checks it
    THEN it prints how much was silent
    THEN it exits 0: silence is information, not failure"""
    off = obs_like(tmp_path / "off.mkv", output="silent", video="black")
    assert cli.main(["capture", str(off)]) == 0
    assert "remote  silent  (100% silent)" in capsys.readouterr().out


@pytest.mark.parametrize("kind,remote", [({"output": "silent", "video": "black"}, "silent"),
                                         ({}, "ok")])
def test_steno_capture_json_prints_the_verdict_and_exits_zero(tmp_path, capsys, kind, remote):
    """GIVEN a recording with its sources off, or on
    WHEN `steno capture --json` checks it
    THEN it prints the verdict as JSON
    THEN it exits 0 either way"""
    media = obs_like(tmp_path / "rec.mkv", **kind)
    assert cli.main(["capture", "--json", str(media)]) == 0
    assert json.loads(capsys.readouterr().out)["remote"] == remote


def test_steno_capture_reads_a_file_whose_name_looks_like_a_protocol(tmp_path, monkeypatch,
                                                                      capsys):
    """GIVEN a healthy recording named like an ffmpeg protocol, given as a relative path
    WHEN `steno capture` checks it
    THEN it measures that file, not what the protocol names"""
    monkeypatch.chdir(tmp_path)
    obs_like(tmp_path / "cache:rec.mkv")
    assert cli.main(["capture", "--json", "cache:rec.mkv"]) == 0
    assert verdict(json.loads(capsys.readouterr().out)) == ("ok", "ok")


def test_steno_capture_refuses_a_missing_file(tmp_path):
    """GIVEN no such file
    WHEN `steno capture` is asked about it
    THEN it exits naming the problem"""
    with pytest.raises(SystemExit, match="no such file"):
        cli.main(["capture", str(tmp_path / "missing.mkv")])


def test_a_short_clip_silent_throughout_reads_all_silent(tmp_path):
    """GIVEN a 6-second recording whose call track is digitally silent
    WHEN it is assessed
    THEN its call audio reads silent
    THEN the silent share reads 100%, not 0%"""
    out = capture.assess(obs_like(tmp_path / "short.mkv", output="silent", seconds=6))
    assert out["remote"] == "silent"
    assert out["remote_silent"] == 1.0


def test_a_call_silent_for_most_of_it_keeps_its_real_share(tmp_path, monkeypatch):
    """GIVEN a recording whose call audio worked for the first quarter, then went silent
    WHEN it is assessed
    THEN its call audio reads silent
    THEN the silent share is what was measured, not rounded up to 100%"""
    monkeypatch.setattr(capture, "SILENCE_MIN_S", 2)
    out = capture.assess(obs_like(tmp_path / "off.mkv", seconds=16, output_off=(4, 16)))
    assert out["remote"] == "silent"
    assert 0.5 <= out["remote_silent"] < 1.0
