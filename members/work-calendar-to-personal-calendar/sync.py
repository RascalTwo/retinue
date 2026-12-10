#!/usr/bin/env -S uv run --script
# /// script
# dependencies = []
# ///
"""Work Google Calendar -> a dedicated calendar on the personal account. Deterministic, no model.

usage: sync.py [--dry-run]
Writes only to `calendarId`, and only to events it created (they carry a `sourceId`).
"""
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

CONF = Path.home() / ".config/work-calendar-to-personal-calendar"
STATE = Path.home() / ".local/state/work-calendar-to-personal-calendar"  # last-run.json + sync.log
DEFAULTS = {
    "sourceAccount": "work",
    "sourceCalendar": "primary",
    "mirrorAccount": "personal",
    # "calendarId": the dedicated calendar. Required, and never a default: see the README's setup.
    "days": 30,
    "timelineConfig": "~/.config/timeline-studio/config.json",
    "gws": "/opt/homebrew/bin/gws",
}
# Attendees stay out on purpose: Google adds an event to its guests' calendars even with sendUpdates=none.
COPIED = ("summary", "start", "end", "status", "location", "description", "conferenceData", "transparency", "reminders", "visibility")


def self_attendee(e):
    return next((a for a in e.get("attendees", []) if a.get("self")), {})


def keep(e):
    """The same skips as google-calendar-to-timeline-studio: only real, timed, not-declined meetings."""
    return (e.get("status") != "cancelled" and e.get("eventType", "default") == "default"
            and "dateTime" in e["start"] and self_attendee(e).get("responseStatus") != "declined")


def copy_of(e):
    body = {k: e[k] for k in COPIED if k in e}
    if "conferenceData" in body:  # a createRequest would make a new meeting instead of copying this one's link
        body["conferenceData"] = {k: v for k, v in body["conferenceData"].items() if k != "createRequest"}
    meta = {"sourceId": e["id"], "sourceLink": e.get("htmlLink", ""), "rsvp": self_attendee(e).get("responseStatus", "none")}
    # Compared by hash because Google normalises what it stores, which would look like a change on every run.
    meta["hash"] = hashlib.sha256(json.dumps([body, meta], sort_keys=True).encode()).hexdigest()
    return body | {"extendedProperties": {"private": meta}}


def meta_of(e):
    return e.get("extendedProperties", {}).get("private", {})


def plan(source, mirror):
    """Pure diff: both calendars' events in the window -> [(op, mirror event id, body)]."""
    mine = [m for m in mirror if meta_of(m).get("sourceId")]
    if mine and not source:  # always has events in practice, so an empty read isn't "everything was cancelled"
        raise RuntimeError(f"source calendar read as empty, keeping the {len(mine)} mirrored events")
    want = {e["id"]: copy_of(e) for e in source if keep(e)}
    seen, ops = set(), []
    for m in mine:
        sid = meta_of(m)["sourceId"]
        if sid not in want or sid in seen:  # seen: a copy stranded past the window when its source moved closer
            ops.append(("delete", m["id"], None))
        else:
            seen.add(sid)
            if meta_of(m).get("hash") != meta_of(want[sid])["hash"]:
                ops.append(("update", m["id"], want[sid]))
    return ops + [("insert", None, w) for sid, w in want.items() if sid not in seen]


def gws(cfg, account, *args):
    env = {**os.environ, "GOOGLE_APPLICATION_CREDENTIALS": "/dev/null/none",
           "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(Path.home() / f".config/gws-{account}")}
    # gws saves a delete's empty response to ./download.html and refuses --output outside the cwd. launchd's cwd is
    # read-only /, where that fails (exit 5) after Google has already deleted the event.
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run([cfg["gws"], *args], env=env, capture_output=True, text=True, timeout=120, cwd=cwd)
    if r.returncode:
        raise RuntimeError(f"gws {' '.join(args[:3])}: {' '.join((r.stdout or r.stderr).split())}")
    return r.stdout


def list_events(cfg, account, calendar, now):
    params = {"calendarId": calendar, "singleEvents": True, "orderBy": "startTime", "maxResults": 250,
              "timeMin": now.isoformat(), "timeMax": (now + dt.timedelta(days=cfg["days"])).isoformat()}
    out = gws(cfg, account, "calendar", "events", "list", "--page-all", "--params", json.dumps(params))
    return [e for page in filter(None, out.splitlines()) for e in json.loads(page).get("items", [])]


def write(cfg, op, event_id, body):
    params = {"calendarId": cfg["calendarId"], "sendUpdates": "none"}
    if event_id:
        params["eventId"] = event_id
    args = ["calendar", "events", op, "--params"]
    if op == "delete":
        return gws(cfg, cfg["mirrorAccount"], *args, json.dumps(params))
    return gws(cfg, cfg["mirrorAccount"], *args, json.dumps(params | {"conferenceDataVersion": 1}), "--json", json.dumps(body))


def run(cfg, now, dry_run=False):
    source = list_events(cfg, cfg["sourceAccount"], cfg["sourceCalendar"], now)
    mirror = list_events(cfg, cfg["mirrorAccount"], cfg["calendarId"], now)
    ops = plan(source, mirror)
    counts = dict(Counter(op for op, _, _ in ops))
    print(now.astimezone().strftime("%Y-%m-%d %H:%M"), f"{len(source)} source, {len(mirror)} mirror ->", counts or "no changes")
    if dry_run:
        for op, _, body in ops:
            print(" ", op, (body or {}).get("summary", ""))
        return None
    errors = []
    for op, event_id, body in ops:  # one refused event must not hold up every meeting after it
        try:
            write(cfg, op, event_id, body)
        except Exception as e:
            errors.append(str(e))
    if errors:  # what did apply stays applied, and the next run retries the rest
        raise RuntimeError(f"{len(errors)} of {len(ops)} writes failed, first: {errors[0]}")
    return {"source": len(source), "mirror": len(mirror), "changes": counts}


SYNCED, FAILED = "⌚🔄", "⌚⚠️"


def with_line(notice, line):
    """The plan's notice with this job's own line replaced (or added); every other line kept."""
    rest = [l for l in (notice or "").split("\n") if l and not l.startswith((SYNCED, FAILED))]
    return "\n".join(rest + [line])


def status_line(at, error=None):
    when = at.strftime("%a %-I:%M %p")
    return f"{FAILED} {when}: {error[:200]}" if error else f"{SYNCED} {when}"


def ts(tl, method, path, body=None):
    import urllib.request
    req = urllib.request.Request(tl["base"] + path, method=method, data=body and json.dumps(body).encode(), headers={
        "x-timeline-token": tl["token"], "x-timeline-by": "work-calendar-mirror", "User-Agent": "curl/8",
        "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def note(cfg, line):
    """Best effort: the mirror matters more than reporting on it."""
    try:
        tl = json.loads(Path(cfg["timelineConfig"]).expanduser().read_text())
        notice = with_line(ts(tl, "GET", "/api/plan")["doc"].get("notice"), line)
        ts(tl, "POST", "/api/commands", {"cmds": [{"type": "patchDoc", "patch": {"notice": notice}}]})
    except Exception as e:
        print("notice not updated:", e)


def main():
    f = CONF / "config.json"
    cfg = DEFAULTS | (json.loads(f.read_text()) if f.exists() else {})
    dry_run = "--dry-run" in sys.argv
    at, status = dt.datetime.now().astimezone(), None
    try:
        r = run(cfg, dt.datetime.now(dt.timezone.utc), dry_run)
        status = r and {"at": at.isoformat(timespec="seconds"), "ok": True, **r}
        if r:
            note(cfg, status_line(at))
    except Exception as e:
        status = {"at": at.isoformat(timespec="seconds"), "ok": False, "error": f"{type(e).__name__}: {e}"}
        if not dry_run:
            note(cfg, status_line(at, error=status["error"]))
        raise
    finally:
        if status and not dry_run:
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / "last-run.json").write_text(json.dumps(status, indent=1) + "\n")


if __name__ == "__main__":
    main()
