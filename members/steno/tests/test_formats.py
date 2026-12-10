#!/usr/bin/env python3
"""Step 0's check: the trimmed schema loses nothing the derived formats need.

Given Whisper's own output for a real recording, when the JSON is trimmed to
steno's record and the four formats are regenerated from it, then each is
byte-identical to the file Whisper wrote.

Run: python3 tests/test_formats.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import steno  # noqa: E402

FIXTURE = Path.home() / "Movies" / "2026-07-13 08-46-38.transcript-turbo"
STEM = "2026-07-13 08-46-38"


def test_byte_identical_to_whisper():
    raw = json.loads((FIXTURE / f"{STEM}.json").read_text(encoding="utf-8"))
    record = steno.trim(raw, sha256="0" * 64)

    # The record must survive a JSON round trip unchanged — it is stored, not held.
    record = json.loads(json.dumps(record, ensure_ascii=False))

    for extension, generate in sorted(steno.FORMATS.items()):
        expected = (FIXTURE / f"{STEM}.{extension}").read_text(encoding="utf-8")
        actual = generate(record)
        assert actual == expected, _first_difference(extension, expected, actual)
        print(f"  {extension}: {len(actual):,} bytes identical")


def test_word_gaps_follow_whisper():
    """The fixture has words on every segment; the archive does not.

    47 transcripts have scattered gaps and 16 have none at all, and Whisper
    treats those two cases differently. Guard both, since the fixture cannot.
    """
    words = [{"word": " Hi", "start": 0.0, "end": 0.5}]
    gappy = {
        "text": "x",
        "language": "en",
        "segments": [
            {"start": 0.0, "end": 0.5, "text": " Hi", "words": words},
            {"start": 1.0, "end": 2.0, "text": " Silent", "words": []},
        ],
    }
    record = steno.trim(gappy, sha256="0" * 64)
    assert record["segments"][1]["words"] == [], "an empty words list must stay empty"

    # A words-driven file omits the word-less segment from subtitles entirely...
    assert steno.to_srt(record) == "1\n00:00:00,000 --> 00:00:00,500\nHi\n\n"
    # ...while txt and tsv still carry it, because they read segment text.
    assert steno.to_txt(record) == "Hi\nSilent\n"
    assert steno.to_tsv(record).endswith("1000\t2000\tSilent\n")

    # With no words anywhere, every segment becomes a cue.
    wordless = {
        "text": "x",
        "language": "en",
        "segments": [{"start": 0.0, "end": 0.5, "text": " Hi"}],
    }
    record = steno.trim(wordless, sha256="0" * 64)
    assert "words" not in record["segments"][0], "absent words must stay absent"
    assert steno.to_vtt(record) == "WEBVTT\n\n00:00.000 --> 00:00.500\nHi\n\n"


def _first_difference(extension, expected, actual):
    for i, (want, got) in enumerate(zip(expected, actual)):
        if want != got:
            return (f"{extension} differs at byte {i}:\n"
                    f"  expected {expected[max(0, i - 60):i + 60]!r}\n"
                    f"  actual   {actual[max(0, i - 60):i + 60]!r}")
    return f"{extension} differs in length: expected {len(expected)}, got {len(actual)}"


if __name__ == "__main__":
    if not FIXTURE.is_dir():
        sys.exit(f"fixture missing: {FIXTURE}")
    for name, test in sorted(globals().items()):
        if name.startswith("test_"):
            print(f"{name}:")
            test()
    print("ok")
