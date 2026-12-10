# python3 test_sync.py — the diff rules, on fixture events. No network.
import datetime as dt
from pathlib import Path
from sync import DEFAULTS, plan_commands

cfg = {**DEFAULTS, "color": "work", "mirrorColor": "client"}

now = dt.datetime(2026, 10, 5, 12, tzinfo=dt.timezone.utc)


def ev(id, h, **kw):
    return {"id": id, "htmlLink": "https://cal/" + id, "summary": id, "status": "confirmed", "start": {"dateTime": f"2026-10-06T{h:02}:00:00-05:00"},
            "end": {"dateTime": f"2026-10-06T{h:02}:30:00-05:00"}, **kw}


def task(id, start, stop, **kw):
    return {"id": "gcal-" + id, "ref": "gcal:" + id, "planned": [{"start": start, "stop": stop}], **kw}


events = [
    ev("new", 9, hangoutLink="https://meet.google.com/x"),
    ev("moved", 10),
    ev("declined", 11, attendees=[{"self": True, "responseStatus": "declined"}]),
    ev("allday", 0) | {"start": {"date": "2026-10-06"}, "end": {"date": "2026-10-07"}},
    ev("wl", 13, eventType="workingLocation"),
    ev("mirror", 14, description="MIRRORED-FROM-WEBEX | https://x.webex.com/m | 2026", summary="[Webex] Sync"),
    ev("dupe", 15, hangoutLink="https://meet.google.com/hand"),
]
doc = {"shapes": [], "tasks": [
    task("moved", "2026-10-06T14:00:00.000Z", "2026-10-06T14:30:00.000Z"),
    task("declined", "2026-10-06T16:00:00.000Z", "2026-10-06T16:30:00.000Z"),
    task("past", "2026-10-01T14:00:00.000Z", "2026-10-01T14:30:00.000Z"),
    task("logged", "2026-10-07T14:00:00.000Z", "2026-10-07T14:30:00.000Z", sessions=[{}]),
    {"id": "gcal-to-ts-sync-skill"},
    {"id": "hand", "url": "https://meet.google.com/hand"},
]}
cmds = plan_commands(events, doc, now, cfg)
by = lambda t: [c for c in cmds if c["type"] == t]

assert cmds[0]["type"] == "patchDoc" and cmds[0]["patch"]["shapes"][-1]["id"] == "meeting"
added = {c["task"]["id"]: c["task"] for c in by("addTask")}
assert set(added) == {"gcal-new", "gcal-mirror"}, added  # no all-day, workingLocation, declined, or hand-made dupe
assert added["gcal-new"]["planned"] == [{"start": "2026-10-06T14:00:00.000Z", "stop": "2026-10-06T14:30:00.000Z"}]
assert added["gcal-new"]["url"] == "https://meet.google.com/x" and added["gcal-new"]["dur"] == 30
assert added["gcal-mirror"]["color"] == ["client"] and added["gcal-mirror"]["url"] == "https://x.webex.com/m"
assert plan_commands([ev("bare", 9)], {"shapes": [cfg["shape"]], "tasks": []}, now, cfg)[0]["task"]["url"] == "https://cal/bare"
assert added["gcal-mirror"]["label"] == "📅 [Webex] Sync"
assert [c["planned"][0]["start"] for c in by("setPlanned")] == ["2026-10-06T15:00:00.000Z"]  # moved 9->10 CDT
assert {c["id"] for c in by("removeTask")} == {"gcal-declined"}  # never past, logged, or not-ours
assert plan_commands([], {"shapes": [cfg["shape"]], "tasks": []}, now, cfg) == []
# A title rule beats the calendar's colour, mirror or not; the first match wins.
ruled = {**cfg, "colorRules": [{"match": "eadv", "color": "bank"}, {"match": "sync", "color": "later"}]}
got = {c["task"]["id"]: c["task"]["color"] for c in plan_commands([ev("x", 9, summary="eAdv Refinement"), ev("m", 10, summary="[Webex] Sync", description="MIRRORED-FROM-WEBEX | x"), ev("p", 11)], {"shapes": [cfg["shape"]], "tasks": []}, now, ruled) if c["type"] == "addTask"}
assert got == {"gcal-x": ["bank"], "gcal-m": ["later"], "gcal-p": ["work"]}, got
print("ok")

# The notice: only the sync's own line changes; everything else in it is kept.
from sync import status_line, with_line
at = dt.datetime(2026, 10, 5, 14, 5)
line = status_line(at)
assert line == "📅🔄 Mon 2:05 PM", line
assert status_line(at, error="HTTPError: 401") == "📅⚠️ Mon 2:05 PM: HTTPError: 401"
assert with_line(None, line) == line
assert with_line("Code freeze Oct 20\n📅🔄 Sun 9:00 AM", line) == "Code freeze Oct 20\n" + line
assert with_line("📅⚠️ Sun 9:00 AM: boom\nKeep me", line) == "Keep me\n" + line
assert with_line("📅 Team offsite Friday", line) == "📅 Team offsite Friday\n" + line
print("notice ok")

# A server that refuses the notice (older than `notice`) must not fail the run.
import sync
def refuse(*a, **k):
    raise RuntimeError("patchDoc may not touch \"notice\"")
sync.ts, real = refuse, sync.ts
sync.note({"base": "x", "token": "y"}, line)  # must not raise
sync.ts = real
print("refused ok")

# `kelpie: <project>` makes an event agent work in that Kelpie project's colour, signed off.
import tempfile
proj = Path(tempfile.mkdtemp())
(proj / "ai-setup.md").write_text("---\ncolor: ai\n---\n")
kcfg = {**cfg, "kelpieProjects": str(proj)}
marked = ev("weekly", 8, description="Pull upstream and rebuild.<br>Kelpie: ai-setup<br>Ask before reinstalling &amp; pushing.")
[add] = [c["task"] for c in plan_commands([marked], {"shapes": [cfg["shape"]], "tasks": []}, now, kcfg)]
assert add["shape"] == "agent" and add["color"] == ["ai"] and "planned" not in add, add
assert add["notBefore"] == "2026-10-06T13:00:00.000Z" and add["due"] == "2026-10-06T13:30:00.000Z" and add["refinedAt"]
assert add["desc"].startswith("Pull upstream and rebuild.\nAsk before reinstalling & pushing.") and "Kelpie:" not in add["desc"], add["desc"]
unknown = ev("odd", 8, description="kelpie: nope")
assert plan_commands([unknown], {"shapes": [cfg["shape"]], "tasks": []}, now, kcfg)[0]["task"]["shape"] == "meeting"
# A meeting that gains the marker becomes agent work and is signed off again after its edits.
was = task("weekly", "2026-10-06T13:00:00.000Z", "2026-10-06T13:30:00.000Z", label="📅 weekly", desc=cfg["desc"], dur=30,
           url="https://cal/weekly", color=["work"], shape="meeting")
ups = plan_commands([marked], {"shapes": [cfg["shape"]], "tasks": [was]}, now, kcfg)
assert [c["type"] for c in ups][-1] == "setRefined" and {"setPlanned", "setNotBefore", "setDue", "setTaskChannel"} <= {c["type"] for c in ups}, ups
# Once in step, nothing is rewritten.
done = {**{k: v for k, v in was.items() if k != "planned"}, **add}
assert plan_commands([marked], {"shapes": [cfg["shape"]], "tasks": [done]}, now, kcfg) == []
(proj / "viz.md").write_text("---\nrepos: []\n---\n")
viz = ev("v", 8, description="kelpie: viz")
assert plan_commands([viz], {"shapes": [cfg["shape"]], "tasks": []}, now, kcfg)[0]["task"]["color"] == ["viz"]
print("kelpie ok")

# An event from a gws calendar carries that calendar's colour.
assert plan_commands([ev("home", 9, _color="personal")], {"shapes": [cfg["shape"]], "tasks": []}, now, cfg)[0]["task"]["color"] == ["personal"]
print("gws colour ok")

# Reading the work copy from the hub.
import json
import os
import sync as sync_module
from sync import fetch_events


def stand_in_gws(items):
    """A gws that answers like the real one: a page of events on stdout, whichever calendar is asked for."""
    d = Path(tempfile.mkdtemp())
    (d / "page.json").write_text(json.dumps({"items": items}))
    (d / "gws").write_text(f'#!/bin/sh\ncat "{d}/page.json"\n')
    os.chmod(d / "gws", 0o755)
    return str(d / "gws")


hub = {**cfg, "calendarId": None, "gwsCalendars": [{"account": "personal", "calendarId": "copy", "color": "copy-colour"}]}
# GIVEN no token login at all, so reading the work calendar directly would raise
sync_module.CONF = Path(tempfile.mkdtemp())
# AND a copy that remembers its source event
copy = ev("copy-id", 9, htmlLink="https://personal/copy", extendedProperties={"private": {"sourceId": "work-id", "sourceLink": "https://work/page"}})
own = ev("own-id", 10, htmlLink="https://personal/own")
# WHEN the hub is read
events = fetch_events({**hub, "gws": stand_in_gws([copy, own])}, now)
tasks = {c["task"]["id"]: c["task"] for c in plan_commands(events, {"shapes": [cfg["shape"]], "tasks": []}, now, cfg)}
# THEN the copy's task has the source's id, ref and link, and an ordinary event is untouched
assert set(tasks) == {"gcal-work-id", "gcal-own-id"}, tasks
assert tasks["gcal-work-id"]["ref"] == "gcal:work-id" and tasks["gcal-work-id"]["url"] == "https://work/page"
assert tasks["gcal-own-id"]["url"] == "https://personal/own" and tasks["gcal-work-id"]["color"] == ["copy-colour"]
# AND an existing task for that source event is left as it is
assert plan_commands(events[:1], {"shapes": [cfg["shape"]], "tasks": [tasks["gcal-work-id"]]}, now, cfg) == []
print("hub ok")

# GIVEN the dedicated copy calendar reads as empty  WHEN it's read  THEN the run fails, so no task is removed
try:
    fetch_events({**hub, "gws": stand_in_gws([])}, now)
except RuntimeError as e:
    assert "read as empty" in str(e), e
else:
    raise AssertionError("an empty copy calendar must fail the run")
# GIVEN a main calendar with nothing on it  WHEN it's read  THEN that is a normal, empty answer
assert fetch_events({**hub, "gws": stand_in_gws([]), "gwsCalendars": [{"account": "personal", "color": "personal"}]}, now) == []
print("empty copy ok")
