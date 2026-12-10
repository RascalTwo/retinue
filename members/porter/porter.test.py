#!/usr/bin/env python3
"""porter.py against temp dirs: only settled, closed, transcribed recordings move, verified; nothing
on the PC is overwritten. Touches no share or network. Run: python3 members/porter/porter.test.py"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

here = Path(__file__).resolve().parent
t = Path(tempfile.mkdtemp())
src, dest, data = t / "Movies", t / "PC", t / "steno"
src.mkdir(), dest.mkdir()
records = data / "records" / "test-mac" / str(src).lstrip("/")
records.mkdir(parents=True)


def recording(name, body, record_age=None):
    (src / name).write_bytes(body)
    if record_age is not None:
        record = records / f"{name}.json"
        record.write_text("{}")
        os.utime(record, (time.time() - record_age,) * 2)


recording("a done.mkv", b"a" * 5000, record_age=3600)
recording("b untranscribed.mkv", b"b")
recording("c fresh record.mkv", b"c", record_age=60)
recording("d open.mkv", b"d", record_age=3600)
recording("e already there.mkv", b"e", record_age=3600)
(dest / "e already there.mkv").write_bytes(b"e")
recording("f clash.mkv", b"mine", record_age=3600)
(dest / "f clash.mkv").write_bytes(b"theirs")

env = dict(os.environ, PORTER_SOURCE=str(src), PORTER_DEST=str(dest), PORTER_LAN="", PORTER_SHARE="smb://alice@my-pc.my-tailnet.ts.net/raw",
           PORTER_CONFIG=str(t / "none"),
           STENO_DATA=str(data), STENO_MACHINE="test-mac")
run = lambda *args: subprocess.run([sys.executable, str(here / "porter.py"), *args], env=env,
                                   capture_output=True, text=True).stdout
fail = 0


def check(name, ok):
    global fail
    print(("ok - " if ok else "FAIL - ") + name)
    fail |= not ok


with open(src / "d open.mkv", "rb"):  # held open, as OBS holds a recording in progress
    dry = run("--dry-run")
    check("a dry run moves nothing", "would move a done.mkv" in dry and (src / "a done.mkv").exists())
    out = run()

check("a settled recording moves intact", not (src / "a done.mkv").exists()
      and (dest / "a done.mkv").read_bytes() == b"a" * 5000)
check("an untranscribed recording stays", (src / "b untranscribed.mkv").exists())
check("a recording clerk may not have seen stays", (src / "c fresh record.mkv").exists())
check("an open recording stays", (src / "d open.mkv").exists() and not (dest / "d open.mkv").exists())
check("an identical copy already there just deletes the Mac's", not (src / "e already there.mkv").exists())
check("a different file on the PC is never overwritten", (src / "f clash.mkv").exists()
      and (dest / "f clash.mkv").read_bytes() == b"theirs")
check("no partial files left behind", not list(dest.glob(".*")))
check("the log says what happened", "done: 2 moved, 3 kept" in out)
bare = subprocess.run([sys.executable, str(here / "porter.py")], env={k: v for k, v in env.items() if k != "PORTER_SHARE"},
                      capture_output=True, text=True)
check("a missing PORTER_SHARE fails naming it", bare.returncode != 0 and "PORTER_SHARE" in bare.stderr)
if fail:
    print(out)
subprocess.run(["rm", "-rf", str(t)])
sys.exit(fail)
