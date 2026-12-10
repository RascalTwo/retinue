"""Is something else using the PC's graphics card? When it is, Live gives the card back (conversation.set_busy).

Four readings, taken every POLL_S seconds, no list of games needed:
- the busy file: its being there says busy (the override, and how a test simulates a game);
- busy-programs.txt: a program name per line that always means busy (the override for a game the rest misses);
- Windows' own "a full-screen program is in front" answer (SHQueryUserNotificationState: a full-screen game, a presentation);
- the 3D engine: one program using it hard. Live's own work (Gemma, the ear) runs on the CUDA engine, never the 3D one, so it can't trigger this.
A full-screen program using the 3D engine even a little, or any program using it a lot, is busy. Measured at rest on the PC: nothing above 6 percent.

It enters busy after ENTER bad readings in a row and leaves after LEAVE good ones, so alt-tabbing out of a game for a moment doesn't bring Gemma back. See docs/adr/."""

import asyncio
import csv
import logging
import os
import re
import subprocess

log = logging.getLogger("live")
WINDOWS = os.name == "nt"
POLL_S = 5
ENTER, LEAVE = 2, 6  # readings in a row: busy after about 10 s, free after about 30 s
HARD_3D, FULLSCREEN_3D = 30, 10  # percent of the 3D engine used by one program; with a full-screen program in front
FULLSCREEN = (2, 3, 4)  # Windows' states: a full-screen program, a full-screen Direct3D program, a presentation
STATE = os.environ.get("LIVE_STATE", os.path.join(os.path.expanduser("~"), ".agents", "state", "switchboard", "live"))
FLAG, PROGRAMS = os.path.join(STATE, "busy"), os.path.join(STATE, "busy-programs.txt")
ENGINE = re.compile(r"pid_(\d+)_.*engtype_3D", re.I)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def judge(flag=False, program="", fullscreen=False, top3d=0.0):
    """Why the PC is busy, or None. The readings are separate from the rule so it can be tested alone."""
    if flag:
        return "the busy file is there"
    if program:
        return f"{program} is running"
    if top3d >= HARD_3D:
        return f"a program is using the graphics card hard ({top3d:.0f}%)"
    if fullscreen and top3d >= FULLSCREEN_3D:
        return f"a full-screen program is using the graphics card ({top3d:.0f}%)"
    return None


class Debounce:
    """Busy after ENTER bad readings in a row, free after LEAVE good ones. feed() returns the new state when it changes, else None."""

    def __init__(self, enter=ENTER, leave=LEAVE):
        self.enter, self.leave, self.busy, self.streak, self.why = enter, leave, False, 0, ""

    def feed(self, why):
        if bool(why) == self.busy:
            self.streak = 0
            if self.busy and why:
                self.why = why
            return None
        self.streak += 1
        if self.streak < (self.leave if self.busy else self.enter):
            return None
        self.busy, self.streak, self.why = not self.busy, 0, why or ""
        return self.busy


async def watch(sample, on_change, poll=POLL_S, enter=ENTER, leave=LEAVE):
    """Reads sample() (a reason or None; blocking, so in a thread) every `poll` seconds and awaits on_change(busy, why) when the state really changes. A reading that fails changes nothing."""
    d = Debounce(enter, leave)
    while True:
        try:
            changed = d.feed(await asyncio.to_thread(sample))
            if changed is not None:
                await on_change(changed, d.why)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("reading whether the PC is busy failed")
        await asyncio.sleep(poll)


def top_3d(out):
    """The most any one program uses the 3D engine, in percent, from `typeperf "\\GPU Engine(*engtype_3D)\\Utilization Percentage" -sc 1`."""
    rows = [r for r in csv.reader(out.splitlines()) if len(r) > 1]
    if len(rows) < 2:
        return 0.0
    per = {}
    for name, v in zip(rows[0][1:], rows[1][1:]):
        if (m := ENGINE.search(name)) and v.strip():
            per[m[1]] = per.get(m[1], 0.0) + float(v)
    return max(per.values(), default=0.0)


def names(path=PROGRAMS):
    """The program names in busy-programs.txt: one per line, blank lines and # lines ignored."""
    try:
        with open(path, encoding="utf-8") as f:
            return {w.strip().lower() for w in f if w.strip() and not w.startswith("#")}
    except OSError:
        return set()


def running(wanted):
    """The first of these program names that is running, or ''."""
    if not wanted:
        return ""
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    return next((n for n in (r[0].lower() for r in csv.reader(out.splitlines()) if r) if n in wanted), "")


def fullscreen_in_front():
    """Windows says a full-screen program is in front. Only trusted with a window in front: a process with no desktop (a service, an ssh session) is always told 'busy'."""
    import ctypes

    if not ctypes.windll.user32.GetForegroundWindow():
        return False
    state = ctypes.c_int()
    return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in FULLSCREEN


def sample():
    """One reading of the real PC, as a reason or None."""
    program = running(names()) if WINDOWS else ""
    flag = os.path.exists(FLAG)
    if not WINDOWS:
        return judge(flag=flag, program=program)
    out = subprocess.run(
        ["typeperf", r"\GPU Engine(*engtype_3D)\Utilization Percentage", "-sc", "1"],
        capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW,
    ).stdout  # fmt: skip
    return judge(flag, program, fullscreen_in_front(), top_3d(out))
