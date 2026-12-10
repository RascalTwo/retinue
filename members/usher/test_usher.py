# python3 test_usher.py: what ends up on the calendar, on screen and on the plan's notice. No network.
# The outside world is stand-ins under a throwaway HOME: scripts for osascript, launchctl, open, lsappinfo and uv, and an in-memory gws.
import datetime as dt
import json
import os
import shutil
import stat
import tempfile
import time
import types
from pathlib import Path

T = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(T)
(T / "bin").mkdir()
os.environ["PATH"] = f"{T / 'bin'}:{os.environ['PATH']}"

import usher  # noqa: E402  (after HOME moves, so nothing here can touch the real state)

real_gws = usher.gws
SLEPT = []
usher.time = types.SimpleNamespace(sleep=SLEPT.append, monotonic=time.monotonic)
OUT = usher.WEBEX_DATA
OUT.mkdir(parents=True)
CALLS, QUEUE, ACTION = T / "calls", T / "queue", T / "dialog"
QUEUE.mkdir()

STUBS = {
    # The dialog prints what the real one prints, from the file the test wrote. No file means it failed.
    "osascript": 'echo "dialog" >> "$HOME/calls"\ncat "$HOME/dialog" || exit 1\n',
    "open": 'echo "open $*" >> "$HOME/calls"\n',
    "lsappinfo": """if [ "$1" = front ]; then echo ASN:0x0-1:; else printf '[ NULL ]  ASN:0x0-1: (in front)\\n    bundleID="%s"\\n    bundle path=[ NULL ]\\n' "$(cat "$HOME/front")"; fi\n""",
    # Plays the next queued extractor run through launchd's real states; the result only appears once it's done: a week.json, or an ERROR in the log and no file.
    "launchctl": r"""data="$HOME/.local/share/webex-calendar/out"
case "$1" in
kickstart)
 echo kickstart >> "$HOME/calls"
 f=$(ls "$HOME/queue" | sort | head -1)
 [ -n "$f" ] || exit 9
 mv "$HOME/queue/$f" "$HOME/running"; echo "$f" > "$HOME/running.name";;
print)
 [ -f "$HOME/running" ] || { printf '\tstate = not running\n'; exit 0; }
 f=$(cat "$HOME/running.name")
 case "$f" in *.hang) printf '\tstate = running\n'; exit 0;; esac
 if [ ! -f "$HOME/spawned" ]; then : > "$HOME/spawned"; printf '\tstate = xpcproxy\n'; exit 0; fi
 case "$f" in *.fail) echo "  1.0s ERROR list still loading" >> "$data/progress.log";; *) cp "$HOME/running" "$data/week.json";; esac
 rm -f "$HOME/running" "$HOME/running.name" "$HOME/spawned"
 printf '\tstate = not running\n';;
kill)
 echo kill >> "$HOME/calls"; rm -f "$HOME/running" "$HOME/running.name" "$HOME/spawned";;
esac
""",
    "uv": 'n=$(basename "$(dirname "$3")")\necho "step $n" >> "$HOME/calls"\necho "ran" \nif [ -f "$HOME/fail-$n" ]; then exit 3; fi\n',
}
for name, body in STUBS.items():
    (T / "bin" / name).write_text("#!/bin/sh\n" + body)
    (T / "bin" / name).chmod(0o755)
(T / "front").write_text("com.example.editor")

CFG = {**usher.DEFAULTS, "uv": str(T / "bin/uv"), "excludeTitles": ["Hand copied"], "timelineConfig": str(T / "timeline.json")}
(T / "timeline.json").write_text('{"base": "http://plan", "token": "t"}')
usher.CONF.mkdir(parents=True)
(usher.CONF / "config.json").write_text(json.dumps({"timelineConfig": str(T / "timeline.json")}))
SYNC, SKIP, TIMED_OUT = "button returned:Sync now, gave up:false\n", "button returned:Skip, gave up:false\n", "button returned:, gave up:true\n"
MON = dt.datetime(2026, 11, 9, 7, 0).astimezone()


class FakeGws:
    """Honours what the job relies on: ids, patch merging, and Google not storing the default transparency."""

    def __init__(self, events=()):
        self.cal = {e["id"]: e for e in events}
        self.writes, self.refuse, self.next = [], lambda body: False, 0

    def __call__(self, cfg, *args):
        op, params = args[2], json.loads(args[args.index("--params") + 1])
        if op == "list":
            return json.dumps({"items": list(self.cal.values())}) + "\n"
        assert params["sendUpdates"] == "none" and cfg["account"] == "work"
        body = json.loads(args[args.index("--json") + 1]) if "--json" in args else None
        if body and self.refuse(body):
            raise RuntimeError("gws calendar events: 400 refused")
        self.writes.append(op)
        body = {k: v for k, v in (body or {}).items() if k != "transparency"}
        if op == "delete":
            del self.cal[params["eventId"]]
        elif op == "patch":
            self.cal[params["eventId"]] |= body
        else:
            self.next += 1
            self.cal[f"new{self.next}"] = {"id": f"new{self.next}", **body}
        return "{}"

    def titles(self):
        return sorted(e["summary"] for e in self.cal.values())


class FakePlan:
    def __init__(self, notice=""):
        self.notice = notice

    def __call__(self, tl, method, path, body=None):
        if method == "GET":
            return {"doc": {"notice": self.notice}}
        self.notice = body["cmds"][0]["patch"]["notice"]
        return {}


def t(day, hm):
    return f"2026-11-{day:02}T{hm}:00-06:00"


def wx(title="Standup", day=9, start="09:00", end="09:30", link="https://zoom/1", **kw):
    return {"title": title, "date": f"2026-11-{day:02}", "allDay": False, "start": t(day, start), "end": t(day, end), "link": link, "organizer": "Org", **kw}


def mirror(id, title="Standup", day=9, start="09:00", end="09:30", link="https://zoom/1", organizer="Org", **kw):
    return {"id": id, "summary": f"[Webex] {title}", "start": {"dateTime": t(day, start), "timeZone": "America/Chicago"},
            "end": {"dateTime": t(day, end), "timeZone": "America/Chicago"}, "location": link, "colorId": "6", "reminders": {"useDefault": True},
            "description": f"MIRRORED-FROM-WEBEX | {link} | {t(day, start)}\nOrganizer: {organizer}", **kw}


def native(id, title="Standup", day=9, start="09:00", end="09:30", **kw):
    return {"id": id, "summary": title, "start": {"dateTime": t(day, start)}, "end": {"dateTime": t(day, end)}, **kw}


def queue(*runs):
    for i, run in enumerate(runs):
        if run in ("fail", "hang"):
            (QUEUE / f"{i}.{run}").write_text("")
        else:
            (QUEUE / f"{i}.json").write_text(json.dumps(run))


def extract(*events, list_end="2026-12-04", errors=()):
    return {"extractedAt": t(9, "07:00"), "listEnd": list_end, "range": {"from": "2026-11-09", "days": 30}, "events": list(events), "errors": list(errors)}


def calls():
    return CALLS.read_text().splitlines() if CALLS.exists() else []


def fresh(*events, dialog=None, notice=""):
    """A clean slate: this run's calendar, no state, no queue, no call log."""
    shutil.rmtree(usher.STATE, ignore_errors=True)
    usher.STATE.mkdir(parents=True)
    for p in [*QUEUE.iterdir(), *(f for f in T.glob("fail-*")), *(OUT.glob("*"))]:
        p.unlink()
    (OUT / "progress.log").write_text("")
    CALLS.unlink(missing_ok=True)
    ACTION.unlink(missing_ok=True)
    if dialog:
        ACTION.write_text(dialog)
    usher.gws = FakeGws(events)
    usher.ts = FakePlan(notice)
    return usher.gws


def webex(*events, google=(), **kw):
    """The Webex step on these Webex rows and calendar events. Returns (the fake calendar, what it reported)."""
    g = fresh(*google)
    queue(extract(*events, **kw))
    return g, usher.webex_step(CFG)


# ---- what the Webex step writes

# GIVEN a Webex meeting nothing on the calendar matches  WHEN the step runs  THEN the mirror has the skill's exact shape
g, problem = webex(wx(rooms=["Room A"], description="Password: hunter2"))
m = g.cal["new1"]
assert problem is None and g.writes == ["insert"]
assert m["summary"] == "[Webex] Standup" and m["location"] == "https://zoom/1" and m["colorId"] == "6" and m["reminders"] == {"useDefault": True}
assert m["start"] == {"dateTime": t(9, "09:00"), "timeZone": "America/Chicago"} and m["end"] == {"dateTime": t(9, "09:30"), "timeZone": "America/Chicago"}
assert m["description"] == f"MIRRORED-FROM-WEBEX | https://zoom/1 | {t(9, '09:00')}\nOrganizer: Org\nRooms: Room A"
assert "attendees" not in m and "hunter2" not in json.dumps(m)
print("create ok")

# GIVEN the mirror that step just made  WHEN it runs again  THEN it writes nothing
queue(extract(wx(rooms=["Room A"])))
g.writes.clear()
assert usher.webex_step(CFG) is None and g.writes == []
print("second pass ok")

# GIVEN Webex's trailing whitespace on a title  WHEN the mirror matches otherwise  THEN nothing changes
g, _ = webex(wx(title="Standup  "), google=[mirror("a")])
assert g.writes == []
print("trim ok")

# GIVEN a mirror  WHEN Webex's title, end or organizer differs  THEN that same event is patched
for change, check in (({"title": "Renamed"}, lambda m: m["summary"] == "[Webex] Renamed"), ({"end": "10:00"}, lambda m: m["end"]["dateTime"] == t(9, "10:00")),
                      ({"organizer": "Boss"}, lambda m: "Organizer: Boss" in m["description"])):
    g, _ = webex(wx(**change), google=[mirror("a")])
    assert g.writes == ["patch"] and check(g.cal["a"]), change
print("update ok")

# GIVEN two meetings a day on one link  WHEN one is renamed  THEN that one's mirror is patched, and nothing is ambiguous
g, problem = webex(wx(title="Renamed"), wx(title="Later", start="14:00", end="14:30"), google=[mirror("a"), mirror("b", title="Later", start="14:00", end="14:30")])
assert problem is None and g.writes == ["patch"] and g.cal["a"]["summary"] == "[Webex] Renamed"
print("rename beside another meeting ok")

# GIVEN a mirror whose location was edited by hand  WHEN the step runs  THEN it's put back
g, _ = webex(wx(), google=[mirror("a", location="somewhere else")])
assert g.writes == ["patch"] and g.cal["a"]["location"] == "https://zoom/1"

# GIVEN a meeting moved within its day, with the same link  WHEN the step runs  THEN its mirror moves, header included
g, _ = webex(wx(start="14:00", end="14:30"), google=[mirror("a")])
assert g.writes == ["patch"] and g.cal["a"]["start"]["dateTime"] == t(9, "14:00") and t(9, "14:00") in g.cal["a"]["description"]
print("moved by link ok")

# GIVEN a meeting both moved and renamed within its day  WHEN the link still matches  THEN its mirror moves
g, _ = webex(wx(title="Renamed", start="14:00", end="14:30"), google=[mirror("a")])
assert g.writes == ["patch"] and g.cal["a"]["summary"] == "[Webex] Renamed"
print("moved and renamed ok")

# GIVEN a meeting moved within its day whose link also changed  WHEN the title still matches  THEN its mirror moves
g, _ = webex(wx(start="14:00", end="14:30", link="https://zoom/2"), google=[mirror("a")])
assert g.writes == ["patch"] and g.cal["a"]["location"] == "https://zoom/2"
print("moved by title ok")

# GIVEN a meeting moved to another day  WHEN no mirror shares that date  THEN the old mirror goes and a new one comes
g, _ = webex(wx(day=10), google=[mirror("a")])
assert sorted(g.writes) == ["delete", "insert"] and "a" not in g.cal
print("moved days ok")

# GIVEN mirrors and other events  WHEN a mirror matches no Webex row, before listEnd  THEN only that mirror is deleted
other = wx(title="Keep", start="11:00", end="11:30", link="https://zoom/9")
g, _ = webex(other, google=[mirror("gone", title="Gone", start="10:00", end="10:30", link="https://zoom/8"), mirror("kept", title="Keep", start="11:00", end="11:30", link="https://zoom/9"),
                            native("mine", title="Gone", start="10:00", end="10:30")])
assert g.writes == ["delete"] and set(g.cal) == {"kept", "mine"}
print("delete ok")

# GIVEN unmatched mirrors on, after and one day before listEnd  WHEN the step runs  THEN only the one before it is deleted
g, _ = webex(other, list_end="2026-11-20", google=[mirror("on", title="A", day=20, link="https://a"), mirror("past", title="B", day=25, link="https://b"), mirror("before", title="C", day=19, link="https://c"), mirror("kept", title="Keep", start="11:00", end="11:30", link="https://zoom/9")])
assert set(g.cal) == {"on", "past", "kept"}
print("listEnd ok")

# GIVEN a mirror that began before the extract's first day  WHEN it matches no row  THEN it stays
g, _ = webex(other, google=[mirror("old", title="Old", day=8, link="https://old"), mirror("kept", title="Keep", start="11:00", end="11:30", link="https://zoom/9")])
assert g.writes == []
print("before window ok")

# GIVEN a native event at the same time  WHEN it has the same title, or carries the link  THEN no mirror is made
for e in (native("n"), native("n", title="Sync", location="https://zoom/1; room 4"), native("n", title="Sync", description="join https://zoom/1 now"),
          native("n", title="Sync", hangoutLink="https://zoom/1"), native("n", title="Sync", conferenceData={"entryPoints": [{"uri": "https://zoom/1"}]})):
    g, _ = webex(wx(), google=[e])
    assert g.writes == [], e
print("native ok")

# GIVEN a native event with the same title at another time, or the same time with neither title nor link  WHEN the step runs  THEN a mirror is made
for e in (native("n", start="10:00", end="10:30"), native("n", end="10:00"), native("n", title="Other")):
    g, _ = webex(wx(), google=[e])
    assert g.writes == ["insert"], e
g, _ = webex(wx(link=""), google=[native("n", title="Other", description="anything")])
assert g.writes == ["insert"]
print("not native ok")

# GIVEN a meeting both native and mirrored, on listEnd itself  WHEN the step runs  THEN the mirror goes and the native event stays
g, _ = webex(wx(), list_end="2026-11-09", google=[native("n"), mirror("a")])
assert g.writes == ["delete"] and set(g.cal) == {"n"}
print("native beats mirror ok")

# GIVEN two mirrors that could be the one Webex meeting  WHEN the step runs  THEN nothing is written and the notice's text has no title
pair = [mirror("a", start="10:00", end="10:30"), mirror("b", start="11:00", end="11:30")]
g, problem = webex(wx(), google=pair)
assert g.writes == [] and "1 ambiguous" in problem and "Standup" not in problem
assert json.loads((usher.STATE / "ambiguous.json").read_text()) == ["2026-11-09 Standup"]
print("ambiguous mirrors ok")

# GIVEN two Webex meetings that could be the one mirror  WHEN the step runs  THEN nothing is written or deleted
g, problem = webex(wx(start="10:00", end="10:30"), wx(start="11:00", end="11:30"), google=[mirror("a", start="14:00", end="14:30")])
assert g.writes == [] and "2 ambiguous" in problem
print("ambiguous meetings ok")

# GIVEN an ambiguous run that's since cleared  WHEN the step runs  THEN no problem is left
g, problem = webex(wx(), google=[mirror("a")])
assert problem is None and json.loads((usher.STATE / "ambiguous.json").read_text()) == []

# GIVEN two meetings at one time on one link, each mirrored  WHEN the step runs  THEN each pairs by title and nothing changes
g, problem = webex(wx(title="A"), wx(title="B"), google=[mirror("a", title="A"), mirror("b", title="B")])
assert problem is None and g.writes == []
print("same link and time ok")

# GIVEN an all-day row and an excluded title  WHEN the step runs  THEN neither is mirrored
g, _ = webex({"title": "Holiday", "date": "2026-11-09", "allDay": True}, wx(title=" Hand copied "), other)
assert g.titles() == ["[Webex] Keep"]
print("skips ok")

# ---- when the step must not write

mine = [mirror("a"), native("n", title="Other", start="15:00", end="15:30")]
for bad in (extract(wx(title="New"), errors=[{"title": "x"}]), extract()):
    g = fresh(*mine)
    queue(bad)
    problem = usher.webex_step(CFG)
    assert g.writes == [] and "nothing written" in problem, bad
print("incomplete extract ok")

# GIVEN a good extract from last time, and an extractor that now fails twice  WHEN the step runs  THEN it retries once, and the old file isn't used
g = fresh(*mine)
(OUT / "week.json").write_text(json.dumps(extract(wx(title="Stale"))))
queue("fail", "fail", extract(wx(title="Never")))
problem = usher.webex_step(CFG)
assert g.writes == [] and problem == "Webex: list still loading" and calls().count("kickstart") == 2 and not (OUT / "week.json").exists()
print("failed extract ok")

# GIVEN an extractor that fails once  WHEN it's retried  THEN the second result is used
g = fresh()
queue("fail", extract(wx()))
SLEPT.clear()
assert usher.webex_step(CFG) is None and g.writes == ["insert"] and calls().count("kickstart") == 2 and usher.RETRY_WAIT in SLEPT
print("retry ok")

# GIVEN an extractor that never finishes  WHEN the timeout passes  THEN it's stopped on both tries, and nothing is written
g = fresh()
queue("hang", "hang")
timeout, usher.WX_TIMEOUT = usher.WX_TIMEOUT, -1
problem = usher.webex_step(CFG)
usher.WX_TIMEOUT = timeout
assert g.writes == [] and calls().count("kill") == 2 and problem == "Webex: the extractor gave no result", (problem, calls())
print("hung extractor ok")

# GIVEN one write Google refuses  WHEN the step runs  THEN the others land, and it's reported
g = fresh()
g.refuse = lambda body: "Bad" in body["summary"]
queue(extract(wx(title="Bad"), other))
problem = usher.webex_step(CFG)
assert g.titles() == ["[Webex] Keep"] and "1 of 2 writes failed" in problem
print("refused write ok")

# GIVEN another app in front  WHEN the step runs  THEN Webex is opened first and that app comes back
fresh()
queue(extract(wx()))
usher.webex_step(CFG)
c = calls()
assert c[0] == "open -a Webex" and c[1] == "kickstart" and c[-1] == "open -b com.example.editor", c
# GIVEN Webex already in front  WHEN the step ends  THEN nothing is reactivated
(T / "front").write_text("Cisco-Systems.Spark")
fresh()
queue(extract(wx()))
usher.webex_step(CFG)
assert calls() == ["open -a Webex", "kickstart"], calls()
(T / "front").write_text("com.example.editor")
print("focus ok")

# ---- the schedule


def at(day, hm):
    h, m = map(int, hm.split(":"))
    return dt.datetime(2026, 11, day, h, m).astimezone()


STEP_CALLS = ["step work-calendar-to-personal-calendar", "step google-calendar-to-timeline-studio"]


def run_tick(when):
    """A scheduled run. Returns just what it did."""
    CALLS.unlink(missing_ok=True)
    usher.tick(CFG, when)
    return calls()


# GIVEN a Monday  WHEN it's outside 06:00-18:00  THEN nothing runs at all; on the edges it does
fresh()
ACTION.write_text(SKIP)  # 18:00 has slots due, and asks
for hm, ran in (("05:59", False), ("06:00", True), ("18:00", True), ("18:01", False)):
    assert bool(run_tick(at(9, hm))) == ran, hm
print("window ok")

# GIVEN a weekend morning past every slot  WHEN usher runs  THEN no dialog, and both steps run in order
fresh()
assert run_tick(at(7, "16:00")) == STEP_CALLS
print("weekend ok")

# GIVEN a workday before the first slot  WHEN usher runs  THEN it only runs the steps
fresh(dialog=SKIP)
assert run_tick(at(9, "06:45")) == STEP_CALLS
# WHEN the slot arrives  THEN it asks  AND Skip doesn't extract
assert run_tick(at(9, "07:00")) == ["dialog"] + STEP_CALLS
# WHEN the next run comes  THEN it doesn't ask again
assert run_tick(at(9, "07:15")) == STEP_CALLS
# WHEN the next slot arrives, and the dialog times out  THEN it asks once and doesn't extract
ACTION.write_text(TIMED_OUT)
assert run_tick(at(9, "11:30")) == ["dialog"] + STEP_CALLS
print("skip and timeout ok")

# GIVEN a Mac asleep through two slots  WHEN it wakes at noon  THEN it asks once, not twice
fresh(dialog=SKIP)
assert run_tick(at(9, "12:00")) == ["dialog"] + STEP_CALLS
assert run_tick(at(9, "12:15")) == STEP_CALLS
# WHEN the last slot of the day is also missed, and tomorrow begins  THEN it doesn't carry over
assert run_tick(at(10, "06:45")) == STEP_CALLS
# WHEN tomorrow's first slot arrives  THEN it asks
assert run_tick(at(10, "07:00")) == ["dialog"] + STEP_CALLS
print("missed slots ok")

# GIVEN Sync now  WHEN the slot arrives  THEN Webex runs first, and the steps follow
g = fresh(dialog=SYNC)
queue(extract(wx()))
done = run_tick(at(9, "07:00"))
assert done == ["dialog", "open -a Webex", "kickstart", "open -b com.example.editor"] + STEP_CALLS and g.writes == ["insert"], done
print("sync now ok")

# GIVEN a dialog that fails to show  WHEN the slot arrives  THEN the steps still run, and the notice says so
fresh()
done = run_tick(at(9, "07:00"))
assert done == ["dialog"] + STEP_CALLS and "⚠️" in usher.ts.notice and "dialog" in usher.ts.notice
print("dialog failure ok")

# ---- failures on the notice

# GIVEN the first step failing  WHEN usher runs  THEN the second still runs, and the notice names the first  AND other lines survive
fresh(notice="⌚🔄 Mon 9:00 AM\nFreeze Friday")
(T / "fail-work-calendar-to-personal-calendar").write_text("")
assert run_tick(at(7, "09:15")) == STEP_CALLS
assert usher.ts.notice == "⌚🔄 Mon 9:00 AM\nFreeze Friday\n🎟️⚠️ Sat 9:15 AM: work-calendar-to-personal-calendar exited 3", usher.ts.notice
assert json.loads((usher.STATE / "last-run.json").read_text())["ok"] is False
# WHEN it recovers  THEN its line clears, in place
(T / "fail-work-calendar-to-personal-calendar").unlink()
run_tick(at(7, "09:30"))
assert usher.ts.notice == "⌚🔄 Mon 9:00 AM\nFreeze Friday\n🎟️🔄 Sat 9:30 AM", usher.ts.notice
print("step failure ok")

# GIVEN a failed Webex run  WHEN later runs don't touch Webex  THEN the failure stays on the notice
fresh(dialog=SYNC)
queue("fail", "fail")
run_tick(at(9, "07:00"))
run_tick(at(9, "07:15"))
assert "⚠️" in usher.ts.notice and "Webex: list still loading" in usher.ts.notice
# WHEN the next Webex run works  THEN it clears
queue(extract(wx()))
run_tick(at(9, "11:30"))
assert "⚠️" not in usher.ts.notice, usher.ts.notice
print("webex failure stays ok")

# GIVEN a plan that can't be reached  WHEN usher reports  THEN the run still finishes
fresh()


def down(*a, **k):
    raise OSError("plan down")


usher.ts = down
assert run_tick(at(7, "09:45")) == STEP_CALLS
print("plan down ok")

# ---- on demand

# GIVEN any time at all  WHEN `usher webex` runs  THEN no dialog, no steps, and the notice reports it
g = fresh()
queue(extract(wx()))
assert usher.main(["webex"]) == 0 and g.writes == ["insert"]
assert "dialog" not in calls() and "step" not in " ".join(calls()) and "🎟️🔄" in usher.ts.notice
# GIVEN a failing extractor  WHEN `usher webex` runs  THEN it exits non-zero and remembers the failure
fresh()
queue("fail", "fail")
assert usher.main(["webex"]) == 1 and "list still loading" in usher.ts.notice and "list still loading" in usher.load_state()["webexProblem"]
print("on demand ok")

# GIVEN the last extract  WHEN `usher webex --dry-run` runs  THEN it writes nothing and never touches Webex
g = fresh()
(OUT / "week.json").write_text(json.dumps(extract(wx())))
assert usher.main(["webex", "--dry-run"]) == 0 and g.writes == [] and calls() == []
# GIVEN an unknown command  WHEN it runs  THEN it does nothing
assert usher.main(["nope"]) == 2 and calls() == []
print("dry run ok")

# GIVEN a run already holding the lock  WHEN another starts  THEN it does nothing: the scheduled one quietly, `usher webex` with an error
import fcntl  # noqa: E402

g = fresh(dialog=SYNC)
queue(extract(wx()))
with (usher.STATE / "lock").open("w") as held:
    fcntl.flock(held, fcntl.LOCK_EX)
    assert usher.main(["webex"]) == 1 and usher.main([]) == 0 and calls() == [] and g.writes == []
print("lock ok")

# GIVEN launchd's read-only working directory, and a gws that saves its response in the cwd as the real one does
stub = T / "bin/gws-real"
stub.write_text('#!/bin/sh\n: > download.html || exit 5\necho saved\n')
stub.chmod(0o755)
locked = T / "locked"
locked.mkdir()
locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
os.chdir(locked)
# WHEN a delete runs through the job's own gws call
out = real_gws({**CFG, "gws": str(stub)}, "calendar", "events", "delete")
# THEN it succeeds, and leaves nothing in the working directory
assert out == "saved\n" and os.listdir(locked) == []
os.chdir(T)
print("read-only cwd ok")

locked.chmod(0o755)
shutil.rmtree(T)
print("all ok")
