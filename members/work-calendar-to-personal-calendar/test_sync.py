# python3 test_sync.py: what ends up in the mirror calendar, against an in-memory stand-in for gws. No network.
import datetime as dt
import json
import os
import stat
import tempfile

import sync

real_gws = sync.gws

NOW = dt.datetime(2026, 11, 6, 12, tzinfo=dt.timezone.utc)
CFG = {**sync.DEFAULTS, "calendarId": "mirror"}


class FakeGws:
    """Honours the parts of the Calendar API the job relies on: the window, ids, and PUT replacing the event."""

    def __init__(self, source=()):
        self.cals = {"primary": {e["id"]: e for e in source}, "mirror": {}}
        self.writes, self.refuse, self.next_id = [], lambda body: False, 0

    def __call__(self, cfg, account, *args):
        op, params = args[2], json.loads(args[args.index("--params") + 1])
        cal = self.cals[params["calendarId"]]
        if op == "list":
            if self.refuse(None):
                raise RuntimeError("gws calendar events list: 500")
            items = [e for e in cal.values() if params["timeMin"] < at(e["end"]) and at(e["start"]) < params["timeMax"]]
            return json.dumps({"items": items}) + "\n"
        self.writes.append(op)
        body = json.loads(args[args.index("--json") + 1]) if "--json" in args else None
        if body and self.refuse(body):
            raise RuntimeError("gws calendar events: 400 bad event")
        if op == "delete":
            del cal[params["eventId"]]
        elif op == "update":
            cal[params["eventId"]] = {"id": params["eventId"], **body}
        else:
            self.next_id += 1
            cal[f"m{self.next_id}"] = {"id": f"m{self.next_id}", **body}
        return "{}"

    def mirrored(self):
        return sorted(e["summary"] for e in self.cals["mirror"].values())


def at(t):
    return dt.datetime.fromisoformat(t.get("dateTime") or t["date"] + "T00:00:00+00:00").astimezone(dt.timezone.utc).isoformat()


def ev(id, day=7, **kw):
    return {"id": id, "summary": id, "status": "confirmed", "start": {"dateTime": f"2026-11-{day:02}T09:00:00-06:00", "timeZone": "America/Chicago"},
            "end": {"dateTime": f"2026-11-{day:02}T09:30:00-06:00", "timeZone": "America/Chicago"}, "htmlLink": "https://work/" + id, "etag": id, **kw}


def sync_once(fake):
    sync.gws = fake
    return sync.run(CFG, NOW)


# GIVEN a work calendar with a meeting of every kind
meet = {"conferenceId": "abc", "entryPoints": [{"entryPointType": "video", "uri": "https://meet/abc"}], "createRequest": {"requestId": "x"}}
fake = FakeGws([
    ev("plain", location="Room 1", description="MIRRORED-FROM-WEBEX | https://x.webex.com/m | 2026\nkelpie: viz", attendees=[{"self": True, "responseStatus": "tentative"}, {"email": "guest@example.com"}]),
    ev("linked", conferenceData=meet, hangoutLink="https://meet/abc"),
    ev("declined", attendees=[{"self": True, "responseStatus": "declined"}]),
    ev("location", eventType="workingLocation"),
    ev("allday") | {"start": {"date": "2026-11-07"}, "end": {"date": "2026-11-08"}},
    ev("outside", day=7) | {"start": {"dateTime": "2027-02-01T09:00:00-06:00"}, "end": {"dateTime": "2027-02-01T09:30:00-06:00"}},
])
# WHEN the job runs
result = sync_once(fake)
# THEN only the timed, not-declined meetings inside the window are copied
assert fake.mirrored() == ["linked", "plain"], fake.mirrored()
assert result["changes"] == {"insert": 2}, result
by_name = {e["summary"]: e for e in fake.cals["mirror"].values()}
# AND the copy keeps what the phone and Timeline Studio read, and invites nobody
plain = by_name["plain"]
assert plain["location"] == "Room 1" and plain["description"].endswith("kelpie: viz") and plain["start"]["timeZone"] == "America/Chicago"
assert "attendees" not in plain
assert plain["extendedProperties"]["private"]["sourceId"] == "plain" and plain["extendedProperties"]["private"]["rsvp"] == "tentative"
assert plain["extendedProperties"]["private"]["sourceLink"] == "https://work/plain"
# AND a meeting's existing link is copied, without asking Google to create a new meeting
assert by_name["linked"]["conferenceData"]["entryPoints"][0]["uri"] == "https://meet/abc"
assert "createRequest" not in by_name["linked"]["conferenceData"]
print("copy ok")

# GIVEN nothing changed  WHEN it runs again  THEN it writes nothing
fake.writes.clear()
assert sync_once(fake)["changes"] == {} and fake.writes == []
print("idempotent ok")

# GIVEN a meeting renamed, moved and stripped of its link, and another cancelled
src = fake.cals["primary"]
src["linked"] = ev("linked", day=9) | {"summary": "renamed"}
src["plain"]["status"] = "cancelled"
# WHEN it runs
sync_once(fake)
# THEN the copy follows in place and the cancelled one goes
assert fake.mirrored() == ["renamed"], fake.mirrored()
renamed = next(iter(fake.cals["mirror"].values()))
assert renamed["start"]["dateTime"].startswith("2026-11-09") and "conferenceData" not in renamed
print("update and cancel ok")

# GIVEN the user answers a meeting  WHEN it runs  THEN a decline removes the copy and an accept brings it back
src["linked"]["attendees"] = [{"self": True, "responseStatus": "declined"}]
sync_once(fake)
assert fake.mirrored() == []
src["linked"]["attendees"] = [{"self": True, "responseStatus": "accepted"}]
sync_once(fake)
assert fake.mirrored() == ["renamed"]
print("rsvp ok")

# GIVEN an event the job didn't make on the mirror calendar  WHEN it runs  THEN it's left alone
fake = FakeGws([ev("a")])
fake.cals["mirror"]["hand"] = ev("hand")
sync_once(fake)
assert fake.mirrored() == ["a", "hand"], fake.mirrored()
print("foreign ok")

# GIVEN a stale far-future copy whose source has moved into the window, so a second copy exists
fake = FakeGws([ev("a")])
sync_once(fake)
stale = {**next(iter(fake.cals["mirror"].values())), "id": "stale"}
fake.cals["mirror"]["stale"] = stale
# WHEN it runs  THEN one copy is left
sync_once(fake)
assert fake.mirrored() == ["a"], fake.mirrored()
print("duplicate ok")


def raises(fn, contains):
    try:
        fn()
    except RuntimeError as e:
        assert contains in str(e), e
        return
    raise AssertionError("did not raise")


# GIVEN the source reads as empty with copies in place  WHEN it runs  THEN it fails and removes nothing
fake = FakeGws([ev("a")])
sync_once(fake)
fake.cals["primary"].clear()
raises(lambda: sync_once(fake), "read as empty")
assert fake.mirrored() == ["a"]
# GIVEN a failed read  WHEN it runs  THEN it fails and removes nothing
fake.cals["primary"]["a"] = ev("a")
fake.refuse = lambda body: body is None
raises(lambda: sync_once(fake), "500")
assert fake.mirrored() == ["a"]
print("failed read ok")

# GIVEN one event Google refuses  WHEN it runs  THEN the rest still copy and the run reports the failure
fake = FakeGws([ev("bad"), ev("good")])
fake.refuse = lambda body: body and body["summary"] == "bad"
raises(lambda: sync_once(fake), "1 of 2 writes failed")
assert fake.mirrored() == ["good"], fake.mirrored()
# AND the next run retries it
fake.refuse = lambda body: False
sync_once(fake)
assert fake.mirrored() == ["bad", "good"]
print("partial failure ok")

# GIVEN launchd's read-only working directory, and a gws that saves its response in the cwd as the real one does
sandbox = tempfile.mkdtemp()
stub = os.path.join(sandbox, "gws")
with open(stub, "w") as f:
    f.write('#!/bin/sh\n: > download.html || exit 5\necho saved\n')
os.chmod(stub, 0o755)
locked = os.path.join(sandbox, "locked")
os.mkdir(locked)
os.chmod(locked, stat.S_IRUSR | stat.S_IXUSR)
os.chdir(locked)
# WHEN a delete runs through the job's own gws call
out = real_gws({**CFG, "gws": stub}, "personal", "calendar", "events", "delete")
# THEN it succeeds, and leaves nothing in the working directory
assert out == "saved\n" and os.listdir(locked) == []
print("read-only cwd ok")

# GIVEN a notice with other writers' lines  WHEN this job's line changes  THEN only its own line does
when = dt.datetime(2026, 11, 6, 14, 5)
line = sync.status_line(when)
assert line == "⌚🔄 Fri 2:05 PM", line
assert sync.status_line(when, error="boom") == "⌚⚠️ Fri 2:05 PM: boom"
assert sync.with_line("📅🔄 Fri 2:00 PM\n⌚⚠️ Fri 1:50 PM: boom\nFreeze Friday", line) == "📅🔄 Fri 2:00 PM\nFreeze Friday\n" + line
print("notice ok")
