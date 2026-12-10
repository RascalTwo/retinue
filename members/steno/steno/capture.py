"""What a recording's call-audio track and screen video carried: `capture` on its record.

On this Mac OBS writes a:0 All (mix), a:1 Output (call/system audio) and a:2 Input (mic).
The user switches OBS's screen and system-audio sources off on purpose (on battery, or for
in-person and solo work), so a silent Output or a black screen is normal: this is
information about the file, not a fault. The sweep runs `assess` when it transcribes;
`steno capture <media>` runs it on any file. stdlib + ffmpeg.
"""

import datetime
import math
import re
import subprocess
import time
from pathlib import Path

OUTPUT_TRACK, INPUT_TRACK = 1, 2          # audio stream index: a:1 Output, a:2 Input
# speakers.SILENT (150/32768) in dBFS: a track whose peak stays under it is silent. An
# Output with its source off measures -91 dB, digital zero.
SILENT_DB = round(20 * math.log10(150 / 32768), 1)
BLACK_YMAX = 16                           # limited-range black: a keyframe no brighter is black
# assess: a finished recording is "silent"/"black" when that much of it is, and "partial"
# when it ends silent/black for TAIL_S or more. Video is also "partial" from
# PARTIAL_BLACK. The call track is not: nobody remote talking is digital silence too, and a
# 13-minute call with its audio on throughout measured 26% silent.
SILENT_FRACTION = BLACK_FRACTION = 0.5
PARTIAL_BLACK = 0.2
TAIL_S = 5 * 60
TAIL_SLACK_S = 2                          # a stream may end this much before the container
SILENCE_MIN_S = 60                        # silences shorter than this are just nobody talking


def _file(path):
    """`path` as an ffmpeg input that can only be a file: a name like `http:x.mkv` or
    `concat:a|b` would otherwise be read as a protocol."""
    return f"file:{Path(path).absolute()}"


def _streams(path):
    """(audio stream count, has video, duration or None) from ffprobe."""
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
         "-of", "default=nw=1:nk=1", _file(path)], capture_output=True, text=True, timeout=60)
    words = probe.stdout.split()
    try:
        duration = float(words[-1])
    except (ValueError, IndexError):
        duration = None
    return words.count("audio"), "video" in words, duration


def _measure(path, audio, video):
    """One ffmpeg pass: peak of Output and Input, their long silences, keyframe brightness.

    Returns {output_max, input_max, output_silent_s, output_last_silence, keyframes,
    black_keyframes, black_from}; a track that does not exist is None. output_last_silence
    is the last long silence as [start, end], end None if the stream ended inside it;
    black_from is when the run of black keyframes the video ends on began, None if it ends
    bright. Video decodes keyframes only, which is most of the cost.
    """
    graph, roles, labels = [], [], []      # roles[i] names the i-th filter in the graph

    def chain(spec, filters, label):
        graph.append(f"{spec}{','.join(f for _, f in filters)}[{label}]")
        roles.extend(role for role, _ in filters)
        labels.append(label)

    if audio > OUTPUT_TRACK:
        chain(f"[0:a:{OUTPUT_TRACK}]", [("output", "volumedetect"), ("output-silence",
              f"silencedetect=n={SILENT_DB}dB:d={SILENCE_MIN_S}")], "o")
    if audio > INPUT_TRACK:
        chain(f"[0:a:{INPUT_TRACK}]", [("input", "volumedetect")], "i")
    if video:
        chain("[0:v:0]", [("video", "signalstats"),
                          ("ymax", "metadata=print:key=lavfi.signalstats.YMAX")], "v")
    out = {"output_max": None, "input_max": None, "output_silent_s": None,
           "output_last_silence": None, "keyframes": 0, "black_keyframes": 0,
           "black_from": None}
    if not graph:
        return out
    argv = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin",
            "-skip_frame:v", "nokey", "-i", _file(path), "-filter_complex", ";".join(graph)]
    for label in labels:
        argv += ["-map", f"[{label}]"]
    argv += ["-f", "null", "-"]
    run = subprocess.run(argv, capture_output=True, timeout=600)
    silent, last, at = 0.0, None, None
    for line in run.stderr.decode("utf-8", "replace").splitlines():
        found = re.search(r"\[Parsed_\w+?_(\d+) @ [^\]]+\] (.*)", line)
        if not found or int(found[1]) >= len(roles):
            continue
        role, text = roles[int(found[1])], found[2]
        if role in ("output", "input") and (peak := re.match(r"max_volume: (-?[\d.]+) dB", text)):
            out[f"{role}_max"] = float(peak[1])
        elif role == "output-silence" and (began := re.match(r"silence_start: (-?[\d.]+)", text)):
            last = [max(0.0, float(began[1])), None]
        elif role == "output-silence" and (gap := re.search(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", text)):
            silent += float(gap[2])
            last = [float(gap[1]) - float(gap[2]), float(gap[1])]
        elif role == "ymax" and (when := re.search(r"pts_time:(-?[\d.]+)", text)):
            at = float(when[1])
        elif role == "ymax" and (ymax := re.search(r"YMAX=(\d+)", text)):
            black = int(ymax[1]) <= BLACK_YMAX
            out["keyframes"] += 1
            out["black_keyframes"] += black
            out["black_from"] = (out["black_from"] if out["black_from"] is not None else at) \
                if black else None
    if out["output_max"] is not None:
        out["output_silent_s"] = silent
        out["output_last_silence"] = last
    return out


def _audio(peak):
    return "absent-track" if peak is None else "silent" if peak <= SILENT_DB else "ok"


def assess(media, now=None):
    """A finished recording's capture: {remote, video, checked, remote_silent, video_black}.

    remote is "silent" when the Output track is silent (in stretches of a minute or more)
    for at least SILENT_FRACTION of the recording, "partial" when less but the recording
    ends with TAIL_S of it, "absent-track" when there is no Output track. video is
    "black" when BLACK_FRACTION of its keyframes are, "partial" from PARTIAL_BLACK or when
    it ends black for TAIL_S, "none" without video. The two fractions say how much.
    """
    audio, video, duration = _streams(media)
    got = _measure(media, audio, video)
    remote, fraction = _audio(got["output_max"]), None
    if got["output_silent_s"] is not None and duration:
        fraction = round(min(1.0, got["output_silent_s"] / duration), 2)
        start, end = got["output_last_silence"] or (duration, duration)
        quiet_tail = (end is None or end >= duration - TAIL_SLACK_S) and \
            duration - start >= TAIL_S
        if fraction >= SILENT_FRACTION:
            remote = "silent"
        elif remote == "ok" and quiet_tail:
            remote = "partial"
    if got["output_max"] is not None and got["output_max"] <= SILENT_DB:
        # The peak never rose above the threshold: silent throughout. silencedetect only
        # counts stretches of SILENCE_MIN_S, so a shorter clip would otherwise read 0%.
        # Only then: a call that died partway is "silent" by share but not 100% silent.
        fraction = 1.0
    black = round(got["black_keyframes"] / got["keyframes"], 2) if got["keyframes"] else None
    black_tail = got["black_from"] is not None and duration is not None and \
        duration - got["black_from"] >= TAIL_S
    return {"remote": remote,
            "video": "none" if not video else "ok" if black is None else
                     "black" if black >= BLACK_FRACTION else
                     "partial" if black >= PARTIAL_BLACK or black_tail else "ok",
            "checked": datetime.datetime.fromtimestamp(time.time() if now is None else now)
                       .astimezone().isoformat(timespec="seconds"),
            "remote_silent": fraction, "video_black": black}

