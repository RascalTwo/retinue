#!/usr/bin/env -S uv run --script
# /// script
# dependencies = []
# ///
"""Runs the calendar syncs in order: Webex -> work calendar -> personal calendar -> Timeline Studio. Deterministic, no model.

usage: usher.py                     one scheduled run (launchd, every 15 minutes)
       usher.py webex               the Webex step now, without asking
       usher.py webex --dry-run     what the last extract would change; reads Webex's file, writes nothing
"""
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

CONF = Path.home() / ".config/usher"
STATE = Path.home() / ".local/state/usher"  # state.json + last-run.json + usher.log
WEBEX_DATA = Path.home() / ".local/share/webex-calendar/out"
DEFAULTS = {
    "window": ["06:00", "18:00"],
    "slots": ["07:00", "11:30", "15:30"],  # when to offer the Webex step, workdays only
    "account": "work",
    "calendarId": "primary",
    "excludeTitles": [],
    "titlePrefix": "[Webex]",
    "colorId": "6",
    "timeZone": "America/Chicago",
    "timelineConfig": "~/.config/timeline-studio/config.json",
    "gws": "/opt/homebrew/bin/gws",
    "uv": "/opt/homebrew/bin/uv",
}
MEMBERS = Path(__file__).resolve().parent.parent
STEPS = ("work-calendar-to-personal-calendar", "google-calendar-to-timeline-studio")
STEP_TIMEOUT = 900
PREFIX = "MIRRORED-FROM-WEBEX"
# Its own launchd job, not a child of this script: macOS would hold uv responsible for a child, so the Accessibility grant would have to go to uv.
WX_JOB = "com.r2.usher.webex"
WX_TIMEOUT = 300
RETRY_WAIT = 45  # Webex fills in its calendar over a minute or so after a start
ASK = ('display dialog "Sync Webex to your work calendar? It takes over the keyboard and mouse for about 3 minutes." '
       'with title "usher" buttons {"Skip", "Sync now"} giving up after 120')  # no default button: a stray Return must not start it


def instant(s):
    return dt.datetime.fromisoformat(s)


def mirror_of(w, cfg):
    link = w.get("link") or ""
    lines = [f"{PREFIX} | {link} | {w['start']}"]
    if w.get("organizer"):
        lines.append(f"Organizer: {w['organizer']}")
    if w.get("rooms"):
        lines.append("Rooms: " + ", ".join(w["rooms"]))
    return {"summary": f"{cfg['titlePrefix']} {w['title']}", "start": {"dateTime": w["start"], "timeZone": cfg["timeZone"]},
            "end": {"dateTime": w["end"], "timeZone": cfg["timeZone"]}, "location": link, "description": "\n".join(lines),
            "transparency": "opaque", "colorId": cfg["colorId"], "reminders": {"useDefault": True}}


def mirror_link(m):
    return m["description"].split("\n")[0].removeprefix(f"{PREFIX} | ").rpartition(" | ")[0]


def join_links(e):
    uris = [p.get("uri", "") for p in (e.get("conferenceData") or {}).get("entryPoints", [])]
    return " ".join([e.get("location", ""), e.get("hangoutLink", ""), e.get("description", ""), *uris])


def is_native(w, e):
    return ("dateTime" in e["start"] and instant(e["start"]["dateTime"]) == instant(w["start"])
            and instant(e["end"]["dateTime"]) == instant(w["end"])
            and ((e.get("summary") or "").strip() == w["title"] or (w.get("link") and w["link"] in join_links(e))))


def changed(m, want):
    return (m.get("summary") != want["summary"] or instant(m["start"]["dateTime"]) != instant(want["start"]["dateTime"])
            or instant(m["end"]["dateTime"]) != instant(want["end"]["dateTime"])
            or (m.get("location") or "") != want["location"] or m["description"] != want["description"])


def plan(extract, google, cfg):
    """Pure diff: a finished Webex extract + Google's events in the same window -> ([(op, event id, body)], [ambiguous titles])."""
    if extract["errors"] or not extract["events"]:  # a partial read would delete live mirrors
        raise RuntimeError(f"extract incomplete ({len(extract['errors'])} rows unreadable, {len(extract['events'])} read), nothing written")
    webex = [{**w, "title": w["title"].strip()} for w in extract["events"] if not w["allDay"]]
    webex = [w for w in webex if w["title"] not in cfg["excludeTitles"]]
    is_mirror = lambda e: (e.get("description") or "").startswith(PREFIX)
    others = [e for e in google if not is_mirror(e)]
    # A mirror that began before the window is past, not cancelled.
    mirrors = [m for m in google if is_mirror(m) and m["start"]["dateTime"][:10] >= extract["range"]["from"]]
    title_of = lambda m: m["summary"].removeprefix(cfg["titlePrefix"]).strip()
    ops, ambiguous = [], []

    native = [w for w in webex if any(is_native(w, e) for e in others)]
    webex = [w for w in webex if w not in native]
    for m in mirrors[:]:  # native beats mirror, even past listEnd: here the list did show the meeting
        if any(instant(m["start"]["dateTime"]) == instant(w["start"]) and (title_of(m) == w["title"] or (w.get("link") and mirror_link(m) == w["link"])) for w in native):
            ops.append(("delete", m["id"], None))
            mirrors.remove(m)

    # Tightest identity first. A key pairs only when it names exactly one event on each side; anything else waits for a looser key.
    keys = (
        (lambda w: (w.get("link") or "", instant(w["start"])), lambda m: (mirror_link(m), instant(m["start"]["dateTime"]))),
        (lambda w: w.get("link") and (w["link"], w["date"]), lambda m: mirror_link(m) and (mirror_link(m), m["start"]["dateTime"][:10])),
        (lambda w: (w["title"], w["date"]), lambda m: (title_of(m), m["start"]["dateTime"][:10])),
    )
    for wkey, mkey in keys:
        wgroups, mgroups = {}, {}
        for w in webex:
            wgroups.setdefault(wkey(w), []).append(w)
        for m in mirrors:
            mgroups.setdefault(mkey(m), []).append(m)
        for k, ws in wgroups.items():
            ms = mgroups.get(k, [])
            if k and len(ws) == 1 and len(ms) == 1:
                want = mirror_of(ws[0], cfg)
                if changed(ms[0], want):
                    ops.append(("patch", ms[0]["id"], want))
                webex.remove(ws[0])
                mirrors.remove(ms[0])

    # Whatever still shares a link or title on a date could be either meeting: never guess between them.
    shares = lambda w, m: m["start"]["dateTime"][:10] == w["date"] and (title_of(m) == w["title"] or (w.get("link") and mirror_link(m) == w["link"]))
    held = [m for m in mirrors if any(shares(w, m) for w in webex)]
    for w in webex:
        if any(shares(w, m) for m in held):
            ambiguous.append(f"{w['date']} {w['title']}")
        else:
            ops.append(("insert", None, mirror_of(w, cfg)))
    for m in mirrors:
        if m not in held and m["start"]["dateTime"][:10] < extract["listEnd"]:  # past listEnd the list may simply have ended
            ops.append(("delete", m["id"], None))
    return ops, ambiguous


def gws(cfg, *args):
    env = {**os.environ, "GOOGLE_APPLICATION_CREDENTIALS": "/dev/null/none",
           "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(Path.home() / f".config/gws-{cfg['account']}")}
    # gws saves a delete's empty response to ./download.html, and launchd's cwd is read-only /.
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run([cfg["gws"], *args], env=env, capture_output=True, text=True, timeout=120, cwd=cwd)
    if r.returncode:
        raise RuntimeError(f"gws {' '.join(args[:3])}: {' '.join((r.stdout or r.stderr).split())}")
    return r.stdout


def read_google(cfg, extract):
    start = dt.datetime.fromisoformat(extract["range"]["from"]).astimezone()
    params = {"calendarId": cfg["calendarId"], "singleEvents": True, "orderBy": "startTime", "maxResults": 250, "timeZone": cfg["timeZone"],
              "timeMin": start.isoformat(), "timeMax": (start + dt.timedelta(days=extract["range"]["days"])).isoformat()}
    out = gws(cfg, "calendar", "events", "list", "--page-all", "--params", json.dumps(params))
    return [e for page in filter(None, out.splitlines()) for e in json.loads(page).get("items", [])]


def write(cfg, op, event_id, body):
    params = {"calendarId": cfg["calendarId"], "sendUpdates": "none"} | ({"eventId": event_id} if event_id else {})
    tail = ["--json", json.dumps(body)] if body else []
    gws(cfg, "calendar", "events", op, "--params", json.dumps(params), *tail)


def frontmost():
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    out = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True).stdout
    m = re.search(r'bundleID="([^"]+)"', out)
    return m and m[1]


def run_wx():
    """One extractor run: True if it produced an extract."""
    target = f"gui/{os.getuid()}/{WX_JOB}"
    (WEBEX_DATA / "week.json").unlink(missing_ok=True)  # a run that fails must not leave the last run's meetings looking fresh
    subprocess.run(["launchctl", "kickstart", target], check=True, capture_output=True)
    deadline = time.monotonic() + WX_TIMEOUT
    # Not "while running": a job just kickstarted first reports other states, such as xpcproxy.
    while "\tstate = not running" not in subprocess.run(["launchctl", "print", target], capture_output=True, text=True).stdout:
        if time.monotonic() > deadline:
            subprocess.run(["launchctl", "kill", "SIGTERM", target], capture_output=True)
            break
        time.sleep(2)
    return (WEBEX_DATA / "week.json").exists()


def extract_webex():
    prev = frontmost()
    try:
        for attempt in range(2):
            # Starts Webex if it's closed, and brings back its window if that's closed.
            subprocess.run(["open", "-a", "Webex"], check=True, capture_output=True)
            time.sleep(RETRY_WAIT if attempt else 0.8)
            if run_wx():
                return json.loads((WEBEX_DATA / "week.json").read_text())
    finally:
        if prev and prev != "Cisco-Systems.Spark":
            subprocess.run(["open", "-b", prev], capture_output=True)
    log = (WEBEX_DATA / "progress.log").read_text().splitlines()
    raise RuntimeError(next((l.split("ERROR", 1)[1].strip() for l in reversed(log) if "ERROR" in l), "the extractor gave no result"))


def apply(cfg, ops):
    errors = []
    for op, event_id, body in ops:  # one refused event must not hold up the rest; the next Webex run retries it
        try:
            write(cfg, op, event_id, body)
        except Exception as e:
            errors.append(str(e))
    if errors:
        raise RuntimeError(f"{len(errors)} of {len(ops)} writes failed, first: {errors[0]}")


def webex_step(cfg):
    """Extract, diff and write. Returns what the notice should say is wrong, or None."""
    try:
        extract = extract_webex()
        ops, ambiguous = plan(extract, read_google(cfg, extract), cfg)
        print(f"webex: {len(extract['events'])} read ->", dict(Counter(op for op, _, _ in ops)) or "no changes", flush=True)
        apply(cfg, ops)
    except Exception as e:
        return f"Webex: {e}"
    (STATE / "ambiguous.json").write_text(json.dumps(ambiguous, indent=1) + "\n")
    # The notice is read by everyone with the plan's link, so titles stay in the local file.
    return f"Webex: {len(ambiguous)} ambiguous, skipped; see {STATE / 'ambiguous.json'}" if ambiguous else None


def run_steps(cfg):
    """Each member keeps its own log and writes its own notice line; a step's failure doesn't stop the next one."""
    problems = []
    for name in STEPS:
        log = Path.home() / f".local/state/{name}/sync.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with log.open("a") as f:
                r = subprocess.run([cfg["uv"], "run", "--script", str(MEMBERS / name / "sync.py")], stdout=f, stderr=f, timeout=STEP_TIMEOUT)
            if r.returncode:
                problems.append(f"{name} exited {r.returncode}")
        except (OSError, subprocess.TimeoutExpired) as e:
            problems.append(f"{name}: {e}")
    return problems


def ask():
    r = subprocess.run(["osascript", "-e", "activate", "-e", ASK], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"dialog: {r.stderr.strip()}")
    return "button returned:Sync now" in r.stdout


def in_window(cfg, now):
    return cfg["window"][0] <= now.strftime("%H:%M") <= cfg["window"][1]


def due_slots(cfg, now, state):
    """Slots passed today and not yet asked about. Missed slots ask once together, and don't carry to the next day."""
    if now.weekday() >= 5:
        return []
    asked = state.get("asked", []) if state.get("date") == now.date().isoformat() else []
    return [s for s in cfg["slots"] if s <= now.strftime("%H:%M") and s not in asked]


def load_state():
    f = STATE / "state.json"
    return json.loads(f.read_text()) if f.exists() else {}


def save_state(state):
    (STATE / "state.json").write_text(json.dumps(state, indent=1) + "\n")


def tick(cfg, now):
    if not in_window(cfg, now):
        return
    state = load_state()
    slots = due_slots(cfg, now, state)
    if slots:
        today = now.date().isoformat()
        asked = state.get("asked", []) if state.get("date") == today else []
        save_state(state | {"date": today, "asked": asked + slots})  # before asking: a crash must not ask about these again
        state = load_state()
        try:
            if ask():
                state["webexProblem"] = webex_step(cfg)
                save_state(state)
        except Exception as e:
            state["webexProblem"] = f"Webex: {e}"
            save_state(state)
    problems = run_steps(cfg)
    report(cfg, now, [p for p in [state.get("webexProblem")] if p] + problems)


SYNCED, FAILED = "🎟️🔄", "🎟️⚠️"


def with_line(notice, line):
    """The plan's notice with this job's own line replaced (or added); every other line kept."""
    rest = [l for l in (notice or "").split("\n") if l and not l.startswith((SYNCED, FAILED))]
    return "\n".join(rest + [line])


def status_line(at, problems):
    when = at.strftime("%a %-I:%M %p")
    return f"{FAILED} {when}: {'; '.join(problems)[:200]}" if problems else f"{SYNCED} {when}"


def ts(tl, method, path, body=None):
    import urllib.request
    req = urllib.request.Request(tl["base"] + path, method=method, data=body and json.dumps(body).encode(), headers={
        "x-timeline-token": tl["token"], "x-timeline-by": "usher", "User-Agent": "curl/8", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def note(cfg, line):
    """Best effort: the syncs matter more than reporting on them."""
    try:
        tl = json.loads(Path(cfg["timelineConfig"]).expanduser().read_text())
        notice = with_line(ts(tl, "GET", "/api/plan")["doc"].get("notice"), line)
        ts(tl, "POST", "/api/commands", {"cmds": [{"type": "patchDoc", "patch": {"notice": notice}}]})
    except Exception as e:
        print("notice not updated:", e)


def report(cfg, now, problems):
    (STATE / "last-run.json").write_text(json.dumps({"at": now.isoformat(timespec="seconds"), "ok": not problems, "problems": problems}, indent=1) + "\n")
    note(cfg, status_line(now, problems))


def main(args):
    f = CONF / "config.json"
    cfg = DEFAULTS | (json.loads(f.read_text()) if f.exists() else {})
    now = dt.datetime.now().astimezone()
    if args == ["webex", "--dry-run"]:
        extract = json.loads((WEBEX_DATA / "week.json").read_text())
        ops, ambiguous = plan(extract, read_google(cfg, extract), cfg)
        print("extract of", extract["extractedAt"], "->", dict(Counter(op for op, _, _ in ops)) or "no changes")
        for op, _, body in ops:
            print(" ", op, (body or {}).get("summary", ""))
        for title in ambiguous:
            print("  ambiguous", title)
        return 0
    if args not in ([], ["webex"]):
        print(__doc__)
        return 2
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "lock").open("w") as lock:
        try:  # two runs would fight over the mouse and could write the same mirror twice
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("usher is already running")
            return 1 if args else 0
        if not args:
            tick(cfg, now)
            return 0
        problem = webex_step(cfg)
        save_state(load_state() | {"webexProblem": problem})
        report(cfg, now, [problem] if problem else [])
        print(problem or "webex ok")
        return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
