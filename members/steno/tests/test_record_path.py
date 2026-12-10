#!/usr/bin/env python3
"""Record addresses must be creatable, and checkoutable, on BOTH machines.

Given a media path from either machine, when its record path is derived, then
it contains nothing Windows silently mangles. The colon case is not theoretical:
Windows turns `G:raw.json` into a file `G` with a hidden alternate data stream.

Run: python3 tests/test_record_path.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import steno  # noqa: E402

PC = "a-desktop"
MAC = "a-laptop"

# Anything here would either be rejected by Windows or, worse, silently
# rewritten into something else.
FORBIDDEN = set('<>:"|?*')


def test_windows_drive_letter_becomes_a_directory():
    got = steno.record_relpath(PC, r"D:\media\2026-07-13 08-46-38.mkv")
    assert got == f"{PC}/D/media/2026-07-13 08-46-38.mkv.json", got
    assert ":" not in got


def test_mac_absolute_path_keeps_its_shape():
    got = steno.record_relpath(MAC, "/home/you/Movies/clip.mkv")
    assert got == f"{MAC}/home/you/Movies/clip.mkv.json", got


def test_duplicate_basenames_stay_distinct():
    """`output2` appears four times in the archive as different recordings."""
    a = steno.record_relpath(MAC, "/home/you/Movies/projA/output2.mp4")
    b = steno.record_relpath(MAC, "/home/you/Movies/projB/output2.mp4")
    assert a != b, "records addressed by basename would collide"


def test_characters_windows_forbids_are_encoded():
    """~/Movies holds YouTube downloads, whose titles carry these freely."""
    got = steno.record_relpath(MAC, '/home/j/Movies/what? "yes" <ok> a|b *x*.mp4')
    assert not (FORBIDDEN & set(got)), f"unencoded forbidden character in {got}"
    assert "%3F" in got and "%22" in got and "%7C" in got, got


def test_trailing_dot_and_space_do_not_collide():
    """Windows silently strips both, which would fold two recordings into one."""
    plain = steno.record_relpath(MAC, "/home/j/Movies/talk.mp4")
    dotted = steno.record_relpath(MAC, "/home/j/Movies/talk.mp4.")
    spaced = steno.record_relpath(MAC, "/home/j/Movies/talk.mp4 ")
    assert len({plain, dotted, spaced}) == 3, (plain, dotted, spaced)


def test_encoding_is_reversible():
    """A literal % must not be confused with an escape we introduced."""
    a = steno.record_relpath(MAC, "/home/j/Movies/100%.mp4")
    b = steno.record_relpath(MAC, "/home/j/Movies/100%25.mp4")
    assert a != b, "a literal % collided with its own escape sequence"


def test_dotdot_cannot_escape_the_records_directory():
    got = steno.record_relpath(MAC, "/home/j/../../etc/passwd.mkv")
    assert ".." not in got.split("/"), got
    assert got.startswith(f"{MAC}/"), got


def test_a_record_path_is_usable_on_this_machine():
    """The derived path must actually be creatable, not merely look fine."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for media in (r"D:\media\clip.mkv", '/home/j/Movies/q? "x".mp4'):
            target = Path(tmp) / "records" / steno.record_relpath(PC, media)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("{}", encoding="utf-8")
            assert target.is_file(), f"could not create {target}"


if __name__ == "__main__":
    for name, test in sorted(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"  ok  {name}")
    print("ok")
