#!/usr/bin/env -S uv run --script
# /// script
# dependencies = ["google-auth[requests]"]
# ///
"""Google Calendar -> Timeline Studio. Deterministic, no model. One atomic command batch per run.

usage: sync.py [--dry-run]
Owns only tasks whose `ref` starts with `gcal:`. Never deletes past meetings (outside the window),
finished tasks, or tasks with logged sessions.
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

CONF = Path.home() / ".config/google-calendar-to-timeline-studio"
STATE = Path.home() / ".local/state/google-calendar-to-timeline-studio"  # last-run.json + sync.log
DEFAULTS = {
    "calendarId": "primary",  # read through token.json; null reads only gwsCalendars
    "days": 30,
    "timelineConfig": "~/.config/timeline-studio/config.json",
    "lane": "L1",
    "shape": {"id": "meeting", "label": "Meeting", "shape": "pill"},
    "color": None,  # Project colour id from the plan; None = no colour
    "mirrorPrefix": "MIRRORED-FROM-WEBEX",  # usher's Webex mirrors
    "mirrorColor": None,
    # Title rules that beat the calendar's colour, first match wins: [{"match": "<regex, any case>", "color": "<id>"}].
    "colorRules": [],
    "labelPrefix": "📅 ",
    "desc": "From Google Calendar; synced hourly, edits here are overwritten.",
    # An event whose notes have a `kelpie: <project>` line is agent work: For `agentShape`, in that Kelpie
    # project's colour, not before the event's start, due at its end (Kelpie takes the earliest deadline
    # first), and signed off (the marker is the human's sign-off).
    "kelpieProjects": "~/.config/kelpie/projects",
    "agentShape": "agent",
    # More calendars, read through the gws CLI's own login per account (the google skill's
    # ~/.config/gws-<account>), each with the Project colour its meetings get.
    "gwsCalendars": [],  # e.g. [{"account": "personal", "color": "personal"}]
    "gws": "/opt/homebrew/bin/gws",
}
# Fields the sync keeps in step, and the command that changes each.
UPDATES = {
    "label": lambda i, v: {"type": "renameTask", "id": i, "label": v},
    "desc": lambda i, v: {"type": "setTaskDesc", "id": i, "desc": v},
    "dur": lambda i, v: {"type": "setDuration", "id": i, "dur": v},
    "url": lambda i, v: {"type": "setTaskUrl", "id": i, "url": v},
    "color": lambda i, v: {"type": "setTaskColors", "id": i, "colors": v},
    "shape": lambda i, v: {"type": "setTaskChannel", "id": i, "channel": "shape", "value": v},
    "planned": lambda i, v: {"type": "setPlanned", "id": i, "planned": v or []},
    "notBefore": lambda i, v: {"type": "setNotBefore", "id": i, "notBefore": v},
    "due": lambda i, v: {"type": "setDue", "id": i, "due": v},
}


def iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def link(e, cfg):
    d = e.get("description") or ""
    if d.startswith(cfg["mirrorPrefix"]):
        return d.split("|")[1].strip() if "|" in d else ""
    if e.get("hangoutLink"):
        return e["hangoutLink"]
    for p in (e.get("conferenceData") or {}).get("entryPoints", []):
        if p.get("entryPointType") == "video":
            return p["uri"]
    loc = (e.get("location") or "").strip()
    return loc if loc.startswith("http") and " " not in loc else e.get("htmlLink", "")


def kelpie(e, cfg):
    """(project colour, the notes without the marker) for an event marked `kelpie: <project>`, else None."""
    text = re.sub(r"<br\s*/?>|</(p|div|li)>", "\n", e.get("description") or "", flags=re.I)
    lines = html.unescape(re.sub(r"<[^>]+>", "", text)).split("\n")
    m = next((m for m in (re.fullmatch(r"\s*kelpie:\s*([\w-]+)\s*", l, re.I) for l in lines) if m), None)
    if not m:
        return None
    f = Path(cfg["kelpieProjects"]).expanduser() / f"{m[1].lower()}.md"
    if not f.exists():
        print(f"{e.get('summary')!r}: no Kelpie project {m[1]!r} in {f.parent}; kept as a meeting")
        return None
    color = re.search(r"^color:\s*(\S+)", f.read_text(), re.M)  # as Kelpie does: the file's name when unset
    return (color[1] if color else f.stem), "\n".join(l for l in lines if l is not m.string).strip()


def wanted(e, cfg):
    """The task an event should be, or None to skip it."""
    me = next((a for a in e.get("attendees", []) if a.get("self")), {})
    if (e.get("status") == "cancelled" or e.get("eventType", "default") != "default"
            or "dateTime" not in e["start"] or me.get("responseStatus") == "declined"):
        return None
    start, stop = iso(e["start"]["dateTime"]), iso(e["end"]["dateTime"])
    mins = int((dt.datetime.fromisoformat(stop[:-1]) - dt.datetime.fromisoformat(start[:-1])).total_seconds() // 60)
    if mins <= 0:
        return None
    mirror = (e.get("description") or "").startswith(cfg["mirrorPrefix"])
    w = {
        "id": "gcal-" + e["id"], "ref": "gcal:" + e["id"],
        "label": cfg["labelPrefix"] + (e.get("summary") or "(no title)"),
        "desc": cfg["desc"], "dur": mins, "url": link(e, cfg),
        "color": [c for c in [rule_color(e, cfg) or (cfg["mirrorColor"] if mirror else e.get("_color", cfg["color"]))] if c],
        "shape": cfg["shape"]["id"], "planned": [{"start": start, "stop": stop}], "notBefore": None, "due": None,
    }
    agent = kelpie(e, cfg)
    if agent:
        # Not planned: it is the agent's work, not a block of the human's time.
        w |= {"color": [agent[0]], "desc": (agent[1] + "\n\n" + cfg["desc"]).strip(), "shape": cfg["agentShape"],
              "planned": None, "notBefore": start, "due": stop, "refinedAt": iso(now_iso())}
    return w


def rule_color(e, cfg):
    t = e.get("summary") or ""
    return next((r["color"] for r in cfg["colorRules"] if re.search(r["match"], t, re.I)), None)


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def plan_commands(events, doc, now, cfg):
    """Pure diff: Google events + TS doc -> command list."""
    end = now + dt.timedelta(days=cfg["days"])
    tasks = doc["tasks"]
    mine = {t["id"]: t for t in tasks if str(t.get("ref", "")).startswith("gcal:")}
    taken = {t.get("url") for t in tasks if t["id"] not in mine and t.get("url")}
    want = {w["id"]: w for w in filter(None, (wanted(e, cfg) for e in events)) if not (w["url"] and w["url"] in taken)}
    cmds = []
    if cfg["shape"]["id"] not in {s["id"] for s in doc.get("shapes", [])}:
        cmds.append({"type": "patchDoc", "patch": {"shapes": doc.get("shapes", []) + [cfg["shape"]]}})
    for i, w in want.items():
        t = mine.get(i)
        if t is None:
            task = {k: v for k, v in w.items() if v is not None}
            cmds.append({"type": "addTask", "task": {**task, "lane": cfg["lane"], "noQueue": True, "deps": []}})
        elif not t.get("done"):
            # `or None`: an absent field and an empty one are the same, so neither is rewritten every run.
            ups = [f(i, w[k]) for k, f in UPDATES.items() if (t.get(k) or None) != (w[k] or None)]
            # A new label, description or duration clears the sign-off on the server: give it back.
            if w.get("refinedAt") and (ups or not t.get("refinedAt")):
                ups.append({"type": "setRefined", "id": i, "refinedAt": w["refinedAt"]})
            cmds += ups
    for i, t in mine.items():
        p = t.get("planned") or ([{"start": t["notBefore"], "stop": t["notBefore"]}] if t.get("notBefore") else [])
        live = p and iso(p[-1]["stop"]) > iso(now.isoformat()) and iso(p[0]["start"]) < iso(end.isoformat())
        if i not in want and live and not t.get("done") and not t.get("sessions"):
            cmds.append({"type": "removeTask", "id": i})
    return cmds


SYNCED, FAILED = "📅🔄", "📅⚠️"


def with_line(notice, line):
    """The plan's notice with this sync's own line replaced (or added); every other line kept."""
    rest = [l for l in (notice or "").split("\n") if l and not l.startswith((SYNCED, FAILED))]
    return "\n".join(rest + [line])


def status_line(at, error=None):
    when = at.strftime("%a %-I:%M %p")
    return f"{FAILED} {when}: {error[:200]}" if error else f"{SYNCED} {when}"


def as_source(e):
    """A work-calendar-to-personal-calendar copy under its source's id and link, so its task stays the same task."""
    p = e.get("extendedProperties", {}).get("private", {})
    return {**e, "id": p.get("sourceId", e["id"]), "htmlLink": p.get("sourceLink", e.get("htmlLink", ""))}


def fetch_token_calendar(cfg, params):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials
    s = AuthorizedSession(Credentials.from_authorized_user_file(CONF / "token.json"))
    params = dict(params)
    out = []
    while True:
        r = s.get(f"https://www.googleapis.com/calendar/v3/calendars/{cfg['calendarId']}/events", params=params, timeout=60)
        r.raise_for_status()
        j = r.json()
        out += j.get("items", [])
        if not j.get("nextPageToken"):
            break
        params["pageToken"] = j["nextPageToken"]
    return out


def fetch_events(cfg, now):
    params = {"singleEvents": "true", "orderBy": "startTime", "maxResults": 250, "timeMin": now.isoformat(),
              "timeMax": (now + dt.timedelta(days=cfg["days"])).isoformat()}
    out = fetch_token_calendar(cfg, params) if cfg["calendarId"] else []
    for c in cfg["gwsCalendars"]:
        env = {**os.environ, "GOOGLE_APPLICATION_CREDENTIALS": "/dev/null/none",
               "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(Path.home() / f".config/gws-{c['account']}")}
        # A failed read raises: an empty calendar would look like every meeting was cancelled.
        r = subprocess.run([cfg["gws"], "calendar", "events", "list", "--page-all", "--params",
                            json.dumps({**params, "calendarId": c.get("calendarId", "primary")})],
                           env=env, capture_output=True, text=True, timeout=120, check=True)
        items = [e for page in filter(None, r.stdout.splitlines()) for e in json.loads(page).get("items", [])]
        # A main calendar can really be empty, but a dedicated one going empty means it was cleared, not that every meeting was cancelled.
        if c.get("calendarId") and not items:
            raise RuntimeError(f"calendar {c.get('color')!r} on {c['account']!r} read as empty")
        out += [{**as_source(e), "_color": c.get("color")} for e in items]
    return out


def ts(tl, method, path, body=None):
    import urllib.request
    req = urllib.request.Request(tl["base"] + path, method=method, data=body and json.dumps(body).encode(), headers={
        "x-timeline-token": tl["token"], "x-timeline-by": "gcal-sync", "User-Agent": "curl/8",
        "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def main():
    f = CONF / "config.json"
    cfg = {**DEFAULTS, **(json.loads(f.read_text()) if f.exists() else {})}
    tl = json.loads(Path(cfg["timelineConfig"]).expanduser().read_text())
    now = dt.datetime.now(dt.timezone.utc)
    events = fetch_events(cfg, now)
    cmds = plan_commands(events, ts(tl, "GET", "/api/plan")["doc"], now, cfg)
    counts = dict(Counter(c["type"] for c in cmds))

    print(now.astimezone().strftime("%Y-%m-%d %H:%M"), f"{len(events)} events ->", counts or "no changes")
    if "--dry-run" in sys.argv:
        for c in cmds:
            print(" ", c["type"], c.get("id") or c.get("task", {}).get("id", ""), c.get("task", {}).get("label", c.get("label", "")))
        return None
    if cmds:
        print(ts(tl, "POST", "/api/commands", {"cmds": cmds}))
    note(tl, status_line(now.astimezone()))
    return {"events": len(events), "changes": counts}


def note(tl, line):
    """Rewrite this sync's line in the plan's notice. Its own request, after the changes, and best
    effort: a server that refuses it (older than `notice`) must not cost the meetings their update."""
    try:
        doc = ts(tl, "GET", "/api/plan")["doc"]
        ts(tl, "POST", "/api/commands", {"cmds": [{"type": "patchDoc", "patch": {"notice": with_line(doc.get("notice"), line)}}]})
    except Exception as e:
        print("notice not updated:", e)


def report_failure(error):
    """Best effort: put the failure on the page, where it is seen."""
    try:
        f = CONF / "config.json"
        cfg = {**DEFAULTS, **(json.loads(f.read_text()) if f.exists() else {})}
        note(json.loads(Path(cfg["timelineConfig"]).expanduser().read_text()),
             status_line(dt.datetime.now().astimezone(), error=error))
    except Exception:
        pass


if __name__ == "__main__":
    at, status = dt.datetime.now().astimezone().isoformat(timespec="seconds"), None
    try:
        r = main()
        status = r and {"at": at, "ok": True, **r}
    except Exception as e:
        status = {"at": at, "ok": False, "error": f"{type(e).__name__}: {e}"}
        if "--dry-run" not in sys.argv:
            report_failure(status["error"])
        raise
    finally:
        if status:
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / "last-run.json").write_text(json.dumps(status, indent=1) + "\n")
