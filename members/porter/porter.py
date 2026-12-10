#!/usr/bin/env python3
"""porter: carries finished screen recordings from this Mac to the home PC's Recordings share.

A recording moves only once steno has transcribed it here and the record has sat for a while, so
clerk has seen it too: clerk reads only this Mac's records, and a moved file's record goes to the PC.
Each file is copied, checked by sha256, and only then deleted from the Mac.

Usage: porter.py [--dry-run]   --dry-run says what would move and moves nothing.
Config: env vars, or KEY=value lines in ~/.config/porter/env (PORTER_CONFIG names another file); env wins.
Required: PORTER_SHARE (smb:// URL mounted when PORTER_DEST is missing) and PORTER_LAN (the PC's LAN
address prefix as `tailscale status` shows it, e.g. "direct 192.168.1.": Tailscale must reach it directly
there, so 20 GB never goes over a hotspot; set it empty to skip the check).
Optional: PORTER_SOURCE, PORTER_DEST, STENO_DATA, STENO_MACHINE.
"""
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

CONFIG = Path(os.environ.get("PORTER_CONFIG", "~/.config/porter/env")).expanduser()
if CONFIG.exists():
    for line in CONFIG.read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())
for key in ("PORTER_SHARE", "PORTER_LAN"):
    if key not in os.environ:
        sys.exit(f"porter: set {key} in {CONFIG} (see README)")

SOURCE = Path(os.environ.get("PORTER_SOURCE", "~/Movies")).expanduser()
DEST = Path(os.environ.get("PORTER_DEST", "/Volumes/raw/Recordings"))
SHARE = os.environ["PORTER_SHARE"]
LAN = os.environ["PORTER_LAN"]
# steno keys records by Python's platform.node().split(".")[0].lower(), as clerk does.
MACHINE = os.environ.get("STENO_MACHINE") or socket.gethostname().split(".")[0].lower()
RECORDS = Path(os.environ.get("STENO_DATA", "~/steno-data")).expanduser() / "records" / MACHINE
SETTLE = 10 * 60  # seconds a steno record must age; clerk ticks every 5 minutes
SPARE = 1 << 30  # leave 1 GB free on the PC


def log(message):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def on_lan():
    status = subprocess.run(["/opt/homebrew/bin/tailscale", "status"], capture_output=True, text=True).stdout
    return any(LAN in line for line in status.splitlines() if SHARE.split("@")[-1].split(".")[0] in line)


def mounted():
    if DEST.is_dir():
        return True
    subprocess.run(["/usr/bin/open", "-g", SHARE])  # Finder mounts it with the keychain password
    for _ in range(60):
        time.sleep(1)
        if DEST.is_dir():
            return True
    return False


def why_not(path):
    """Why this recording must stay for now, or None when it can move."""
    record = RECORDS / f"{str(path).lstrip('/')}.json"
    if not record.exists():
        return "steno has not transcribed it"
    if time.time() - record.stat().st_mtime < SETTLE:
        return "steno record is too new for clerk"
    if subprocess.run(["/usr/sbin/lsof", "-t", str(path)], capture_output=True).stdout:
        return "still open (recording?)"
    return None


def carry(path):
    dest = DEST / path.name
    size = path.stat().st_size
    if dest.exists():
        # A file already there is never overwritten: identical means a past run copied it and died before deleting.
        if dest.stat().st_size == size and sha256(dest) == sha256(path):
            path.unlink()
            log(f"already on the PC, deleted here: {path.name}")
            return True
        log(f"SKIP {path.name}: a different file has that name on the PC")
        return False
    if shutil.disk_usage(DEST).free < size + SPARE:
        log(f"SKIP {path.name}: PC share is full")
        return False
    partial = DEST / f".{path.name}.porter-partial"
    try:
        shutil.copy2(path, partial)
        if sha256(partial) != sha256(path):
            raise IOError("checksum mismatch after copy")
        partial.rename(dest)
    except Exception as e:
        partial.unlink(missing_ok=True)
        log(f"FAILED {path.name}: {e}; kept on the Mac")
        return False
    path.unlink()
    log(f"moved {path.name} ({size / 1e9:.2f} GB)")
    return True


def main():
    dry = "--dry-run" in sys.argv
    if LAN and not on_lan():
        log(f"not on the home network ('{LAN}' not in tailscale status); nothing moved")
        return 0
    if not mounted():
        log(f"could not mount {SHARE} (PC off or asleep?); nothing moved")
        return 1
    moved = kept = 0
    for path in sorted(SOURCE.glob("*.mkv")):
        reason = why_not(path)
        if reason:
            log(f"keep {path.name}: {reason}")
            kept += 1
        elif dry:
            log(f"would move {path.name} ({path.stat().st_size / 1e9:.2f} GB)")
        elif carry(path):
            moved += 1
    log(f"done: {moved} moved, {kept} kept{' (dry run)' if dry else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
