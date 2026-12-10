"""The stored record, and the formats derived from it on demand (never stored)."""

from collections import Counter

# --- the record -----------------------------------------------------------

SEGMENT_KEEP = ("start", "end", "text")


def trim(result, *, sha256, media="present",
         engine="mlx_whisper", model="whisper-large-v3-turbo"):
    """Whisper's raw output -> the stored record (docs/DESIGN.md#the-record).

    Drops tokens/seek/temperature/avg_logprob/compression_ratio/no_speech_prob
    and per-word probability. `words` is absent when Whisper omitted it and an
    empty list when Whisper emitted one; the difference changes subtitle output,
    so it is preserved rather than normalised.
    """
    segments = []
    for seg in result["segments"]:
        out = {key: seg[key] for key in SEGMENT_KEEP}
        if "words" in seg:
            out["words"] = [[w["word"], w["start"], w["end"]] for w in seg["words"]]
        segments.append(out)
    return {
        "text": result["text"],
        "language": result["language"],
        "segments": segments,
        "sha256": sha256,
        # No `locations` field. Where a recording lives is already encoded in the
        # record's own path (records/<machine>/<mirrored media path>.json), and
        # duplicating it bought nothing steno reads while giving adoption a place
        # to write a second machine's path that could go stale on the next move.
        "media": media,
        "engine": engine,
        "model": model,
    }


# --- speaker provenance ---------------------------------------------------
# Optional per segment, like `words` (docs/DESIGN.md#speaker-provenance). Only a human
# names a speaker: the label lives in a machine's overlay (labels.py) and is joined on read.


def speaker_of(seg):
    """The segment's speaker as {name, source, score[, verdict]}, or None."""
    return seg.get("speaker") or None


def set_roster(data):
    """Recompute the file-level `speakers` roster from the segments."""
    roster = Counter(sp["name"] for sp in map(speaker_of, data.get("segments", []))
                     if sp and sp["name"])
    if roster:
        data["speakers"] = [{"name": n, "segments": c} for n, c in roster.most_common()]
    else:
        data.pop("speakers", None)


def probable(seg, groups):
    """The guess for an unnamed line: its voice group's suggestion (voices.suggest), else
    the name highlighted on the call on screen (voices.screen_hints), or None. Never for a
    line a person decided, nor for crosstalk (`voice_alone`), which no single voice owns.
    Rendered, never stored as a speaker."""
    if speaker_of(seg) or seg.get("voice_alone"):
        return None
    g = (groups or {}).get(seg.get("voice_group")) or {}
    return (g.get("suggestion") or g.get("on_screen") or {}).get("name")


def speaker_label(seg, groups=None):
    """"[Name] " when a person named the speaker; for a person's verdict instead,
    "[several people] ", "[unknown person] " or "[not a person] ", so a reviewed line that
    names no one never reads like one nobody has looked at. An unnamed line whose voice the
    library recognises reads "[probably Name, unconfirmed] "; otherwise nothing."""
    sp = speaker_of(seg)
    if not sp:
        name = probable(seg, groups)
        return f"[probably {name}, unconfirmed] " if name else ""
    if sp.get("name"):
        return f"[{sp['name']}] "
    return {"several": "[several people] ", "unknown": "[unknown person] ",
            "reject": "[not a person] "}.get(sp.get("verdict"), "")


# --- derived formats ------------------------------------------------------
# Ported from mlx_whisper/writers.py so output is byte-identical. steno always
# transcribes with highlight_words=False and no max_line_width/count, which
# collapses that module's option handling to the single width below.

MAX_LINE_WIDTH = 1000


def _timestamp(seconds, always_include_hours, decimal_marker):
    milliseconds = round(seconds * 1000.0)
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    seconds, milliseconds = divmod(milliseconds, 1_000)
    hours_marker = f"{hours:02d}:" if always_include_hours or hours else ""
    return f"{hours_marker}{minutes:02d}:{seconds:02d}{decimal_marker}{milliseconds:03d}"


def _cues(segments, groups=None):
    """Yield (start, end, text) per subtitle cue.

    Whisper drives cues off word timings whenever the first segment has any, so
    a later segment carrying `words: []` contributes no cue at all while still
    appearing in txt and tsv. That asymmetry is Whisper's, and reproducing it is
    what makes srt/vtt byte-identical on the 47 archive transcripts with gaps.
    """
    if not segments or "words" not in segments[0]:
        for seg in segments:
            yield (seg["start"], seg["end"],
                   speaker_label(seg, groups) + seg["text"].strip().replace("-->", "->"))
        return

    # A cue never spans segments (seg_break flushes it), so `owner` is its segment.
    cue, line_len, owner = [], 0, None
    for seg in segments:
        for i, (word, start, end) in enumerate(seg.get("words") or []):
            seg_break = i == 0 and bool(cue)
            if line_len and line_len + len(word) <= MAX_LINE_WIDTH and not seg_break:
                line_len += len(word)
            else:
                word = word.strip()
                if seg_break:
                    yield (cue[0][1], cue[-1][2],
                           speaker_label(owner, groups) + "".join(w for w, _, _ in cue))
                    cue = []
                elif line_len:
                    word = "\n" + word
                line_len = len(word.strip())
            cue.append((word, start, end))
            owner = seg
    if cue:
        yield cue[0][1], cue[-1][2], speaker_label(owner, groups) + "".join(w for w, _, _ in cue)


def to_txt(record):
    groups = record.get("voice_groups")
    return "".join(speaker_label(seg, groups) + seg["text"].strip() + "\n"
                   for seg in record["segments"])


def to_vtt(record):
    out = ["WEBVTT\n\n"]
    for start, end, text in _cues(record["segments"], record.get("voice_groups")):
        head = _timestamp(start, False, ".")
        tail = _timestamp(end, False, ".")
        out.append(f"{head} --> {tail}\n{text}\n\n")
    return "".join(out)


def to_srt(record):
    out = []
    for i, (start, end, text) in enumerate(_cues(record["segments"], record.get("voice_groups")), start=1):
        head = _timestamp(start, True, ",")
        tail = _timestamp(end, True, ",")
        out.append(f"{i}\n{head} --> {tail}\n{text}\n\n")
    return "".join(out)


def to_tsv(record):
    rows = ["start\tend\ttext\n"]
    for seg in record["segments"]:
        text = (speaker_label(seg, record.get("voice_groups")) + seg["text"].strip()).replace("\t", " ")
        rows.append(f"{round(1000 * seg['start'])}\t{round(1000 * seg['end'])}\t{text}\n")
    return "".join(rows)


FORMATS = {"txt": to_txt, "srt": to_srt, "tsv": to_tsv, "vtt": to_vtt}
