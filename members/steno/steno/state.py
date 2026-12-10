"""This machine: its config, its scratch state, its gear, and the requests a human
leaves for the next sweep (retry, priority)."""

import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

from .paths import (GEARS_FILE, PRIORITY_FILE, REPO, RETRY_FILE, STATE_FILE, TURBO_FILE,
                    atomic_write)


# A file that fails this many times is set aside rather than retried forever.
# `steno status` lists them; `steno retry` puts them back in the queue.
MAX_ATTEMPTS = 3


def set_aside(state):
    """The failures no sweep will retry, path -> failure entry.

    Everything that counts a backlog has to subtract these. A recording with no
    audio track can never be transcribed, so leaving it in "queued" pins the
    number above zero forever and the progress bar stops meaning anything —
    `steno status` already reports them on their own `failed` line.
    """
    return {path: failure for path, failure in state.get("failed", {}).items()
            if failure.get("count", 0) >= MAX_ATTEMPTS}


# --- machine, config, state -----------------------------------------------


def machine_id():
    """Config files and record directories are keyed by this."""
    return platform.node().split(".")[0].lower()


def load_config(repo=REPO, machine=None):
    path = repo / "config" / f"{machine or machine_id()}.json"
    if not path.is_file():
        sys.exit(f"steno: no config for this machine at {path}\n"
                 f"       copy config/example.json to {path.name} and fill it in")
    config = json.loads(path.read_text(encoding="utf-8"))
    config.setdefault("machine", machine or machine_id())
    return config


def load_state(repo=REPO):
    path = repo / STATE_FILE
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass  # a truncated state file is scratch; rebuild rather than die
    return {"pending": {}, "absent": [], "last_sweep": None}


def save_state(state, repo=REPO):
    """Atomically: `steno ui` and `steno status` read it while the sweep rewrites it, and a
    half-written file reads as no state at all."""
    atomic_write(repo / STATE_FILE, json.dumps(state, indent=1))


def read_lines(path):
    if not path.is_file():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")]



def log(message):
    print(f"[steno] {message}", file=sys.stderr, flush=True)


# --- gear: each stage off, normal or turbo; battery; priority -------------

# What the daemon does, each with its own gear on each machine.
STAGES = ("transcribe", "embed-transcript", "embed-frames", "speaker-diarization")
# off: the daemon never runs it (the command by hand still does). normal: paused on
# battery, low priority. turbo: runs on battery too, at normal priority.
GEARS = ("off", "normal", "turbo")


def gears(repo=REPO):
    """This machine's gear for every stage, {stage: gear}; a stage the file leaves out is
    normal. Before `.steno.gears` there was one turbo, `.steno.turbo`, for transcription and
    the speaker pass: it still reads as exactly that until the first `set_gear`."""
    path = repo / GEARS_FILE
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
    elif (repo / TURBO_FILE).exists():
        saved = {"transcribe": "turbo", "speaker-diarization": "turbo"}
    else:
        saved = {}
    bad = {stage: g for stage, g in saved.items() if stage not in STAGES or g not in GEARS}
    if bad:
        raise ValueError(f"{path}: unknown stage or gear {bad}; stages are {', '.join(STAGES)}, "
                         f"gears {', '.join(GEARS)}")
    return {stage: saved.get(stage, "normal") for stage in STAGES}


def gear(stage, repo=REPO):
    return gears(repo)[stage]


def set_gear(stage, to, repo=REPO):
    """Set one stage's gear on this machine and return every stage's.

    Gitignored, like `.steno.turbo` before it: a laptop on battery and a desktop that is
    always plugged in want different gears. The first write folds the old sentinel in and
    deletes it, so the two can never disagree.
    """
    if stage not in STAGES or to not in GEARS:
        raise ValueError(f"no stage {stage!r} or gear {to!r}")
    now = {**gears(repo), stage: to}
    atomic_write(repo / GEARS_FILE, json.dumps(now, indent=1) + "\n")
    (repo / TURBO_FILE).unlink(missing_ok=True)
    return now


def runs_now(stage, repo=REPO):
    """Whether the daemon may run `stage` now: never when off, always in turbo, in normal
    only off battery. Read afresh each call, so a sweep that asks before every file follows
    a change within one file instead of needing a restart."""
    to = gear(stage, repo)
    return to == "turbo" or (to == "normal" and not on_battery())


def on_battery():
    """True only when running on battery. A desktop is always False."""
    if sys.platform == "darwin":
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
        return "Battery Power" in out
    if os.name == "nt":
        status = _windows_power()
        return status is not None and status.ACLineStatus == 0
    return False


NO_BATTERY = {"battery": False, "charging": None, "percent": None}


def pmset_power(out):
    """`pmset -g batt` output -> {battery, charging, percent}. A Mac with no battery
    lists no InternalBattery line."""
    found = re.search(r"InternalBattery\S*\s[^\n]*?(\d+)%;\s*([^;\n]+)", out)
    if not found:
        return dict(NO_BATTERY)
    return {"battery": True, "percent": int(found[1]),
            "charging": found[2].strip() in ("charging", "finishing charge")}


def power():
    """This machine's battery: {battery, charging, percent}. No battery (a desktop, or
    a platform we cannot ask) is battery False with the other two None."""
    if sys.platform == "darwin":
        return pmset_power(subprocess.run(["pmset", "-g", "batt"], capture_output=True,
                                          text=True).stdout)
    if os.name == "nt":
        status = _windows_power()
        if status is None or status.BatteryFlag & 128 or status.BatteryFlag == 255:
            return dict(NO_BATTERY)
        percent = status.BatteryLifePercent
        return {"battery": True, "charging": bool(status.BatteryFlag & 8),
                "percent": None if percent == 255 else percent}
    return dict(NO_BATTERY)


def _windows_power():
    """GetSystemPowerStatus's SYSTEM_POWER_STATUS, or None if the call fails."""
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):  # pyright: ignore[reportAttributeAccessIssue]
        return None
    return status


def child_priority(low):
    """Popen's (preexec_fn, creationflags) for a child that starts below normal priority
    when `low`, without lowering this process, which may still have a stage in turbo."""
    if not low:
        return None, 0
    if os.name == "nt":
        return None, 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
    return (lambda: os.nice(10)), 0


def lower_priority():
    """Keep the machine responsive; the backlog is measured in weeks, not minutes. For this
    whole process, for good: only for a normal stage with nothing in turbo after it."""
    try:
        if hasattr(os, "nice"):
            os.nice(10)
        elif os.name == "nt":
            import ctypes
            BELOW_NORMAL = 0x00004000
            ctypes.windll.kernel32.SetPriorityClass(
                ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL)
    except OSError:
        pass



# --- requests for the next sweep ------------------------------------------


def request_retry(repo=REPO, paths=None):
    """Leave a sentinel; let the sweep clear the ledger. Returns how many had failed.

    Deliberately writes no state. A sweep holds `.steno-state.json` in memory for
    as long as it runs and rewrites the whole thing after every file, so a retry
    that edited state directly was simply overwritten — it reported success and
    silently did nothing. The sweep owns that file; this only asks.

    `paths` asks for just those files, one per line of the sentinel; none asks for all,
    as an empty sentinel. An ask for all is never narrowed by a later ask for some.
    """
    failures = load_state(repo).get("failed", {})
    sentinel = repo / RETRY_FILE
    if paths is None:
        atomic_write(sentinel, "")
        return len(failures)
    asked = read_lines(sentinel)
    if sentinel.exists() and not asked:
        return len(failures)                 # everything is already asked for
    wanted = asked + [p for p in paths if p not in asked]
    atomic_write(sentinel, "\n".join(wanted) + "\n")   # half a list reads as "all"
    return sum(1 for p in paths if p in failures)


def retry_requested(repo=REPO):
    """What a pending retry asks for: None (no request), [] (everything), or paths."""
    sentinel = repo / RETRY_FILE
    return read_lines(sentinel) if sentinel.exists() else None


def priority_list(repo=REPO):
    """The recordings `steno first` nominated, in order, as (path, still_exists)."""
    return [(line, Path(line).is_file()) for line in read_lines(repo / PRIORITY_FILE)]


def clear_priority(repo=REPO):
    path = repo / PRIORITY_FILE
    if path.exists():
        path.unlink()


def add_priority(repo, files):
    """Nominate recordings for the next sweep to take before anything else.

    Writes a list; it does not transcribe. **That is the point.** The daemon
    stays the only process that ever transcribes, so this needs no lock and
    cannot race a running sweep — see DESIGN.md, *Concurrency 1 is the
    scheduler's*. A hand-run `steno sweep` would race; this does not.

    Paths are absolute and machine-local, so the file is gitignored — a path
    that means something here means nothing on the other machine.

    Returns (added, whole list). Raises FileNotFoundError for a path that is not a file.
    """
    path = repo / PRIORITY_FILE
    existing = read_lines(path)
    added = []
    for f in files:
        target = Path(f).resolve()
        if not target.is_file():
            raise FileNotFoundError(target)
        if str(target) not in existing:
            existing.append(str(target))
            added.append(target)
    path.write_text("\n".join(existing) + "\n", encoding="utf-8")
    return added, existing
