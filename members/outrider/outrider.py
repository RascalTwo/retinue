#!/usr/bin/env -S uv run --script
# /// script
# dependencies = ["google-auth[requests]", "numpy"]
# ///
"""Tells me when to drive so the sun is not in my eyes. Deterministic, no model.

usage: outrider.py [--date YYYY-MM-DD] [--location LABEL] [--dry-run]
Reads today's working location from my work calendar, checks the sun against that office's route
both ways, and spools the advice to herald's `now` queue as a `commute` entry. Home: says nothing.
"""
import datetime as dt
import json
import math
import os
import sys
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

HERE = Path(__file__).resolve().parent
QUEUE_NOW = HERE.parent / "mailroom/queue/now"
# The calendar member's login: a plain token file, so a locked keychain can't break it (gws can).
TOKEN = Path.home() / ".config/google-calendar-to-timeline-studio/token.json"
CONFIG_DIR = Path(os.environ.get("OUTRIDER_CONFIG") or Path.home() / ".config/outrider")

MAX_ELEV = 25.0  # degrees; above this the visor or roof blocks it
HALF_FOV = 30.0  # degrees either side of the heading that count as "in your eyes"
BAD = 8.0  # minutes of glare on one drive worth dodging
CLEAR = 1.0  # minutes of glare that is as good as none
MORNING = range(4 * 60 + 30, 11 * 60 + 1, 5)  # departure times, minutes after midnight
EVENING = range(13 * 60, 21 * 60 + 1, 5)


def sun(utc_ts, lat, lon):
    """NOAA solar position with refraction. Returns (azimuth, elevation) in degrees."""
    jd = utc_ts / 86400.0 + 2440587.5
    T = (jd - 2451545.0) / 36525.0
    L0 = (280.46646 + T * (36000.76983 + T * 0.0003032)) % 360
    M = np.radians(357.52911 + T * (35999.05029 - 0.0001537 * T))
    e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
    C = (np.sin(M) * (1.914602 - T * (0.004817 + 0.000014 * T))
         + np.sin(2 * M) * (0.019993 - 0.000101 * T) + np.sin(3 * M) * 0.000289)
    omega = np.radians(125.04 - 1934.136 * T)
    lam = np.radians(L0 + C - 0.00569 - 0.00478 * np.sin(omega))
    eps = np.radians(23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60
                     + 0.00256 * np.cos(omega))
    decl = np.arcsin(np.sin(eps) * np.sin(lam))
    y = np.tan(eps / 2) ** 2
    L0r = np.radians(L0)
    eqt = 4 * np.degrees(y * np.sin(2 * L0r) - 2 * e * np.sin(M) + 4 * e * y * np.sin(M) * np.cos(2 * L0r)
                         - 0.5 * y * y * np.sin(4 * L0r) - 1.25 * e * e * np.sin(2 * M))
    ha = np.radians(((utc_ts % 86400) / 60 + eqt + 4 * lon) % 1440 / 4 - 180)
    lat = np.radians(lat)
    elev = 90 - np.degrees(np.arccos(np.clip(
        np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(ha), -1, 1)))
    az = (np.degrees(np.arctan2(np.sin(ha), np.cos(ha) * np.sin(lat) - np.tan(decl) * np.cos(lat))) + 180) % 360
    te = np.tan(np.radians(np.maximum(elev, -0.575)))
    refr = np.where(elev > 85, 0,
           np.where(elev > 5, 58.1 / te - 0.07 / te**3 + 0.000086 / te**5,
           np.where(elev > -0.575, 1735 + elev * (-518.2 + elev * (103.4 + elev * (-12.79 + elev * 0.711))),
                    -20.774 / te))) / 3600
    return az, elev + refr


def fail(msg):
    sys.exit(f"outrider: {msg}")


def load_config():
    """config.json: {"timezone": "Area/City", "offices": {"<calendar label>": {"name": ..., "route": "<file>"}}}."""
    path = CONFIG_DIR / "config.json"
    if not path.is_file():
        fail(f"no config at {path}; copy examples/config.json there (or set OUTRIDER_CONFIG to a folder holding config.json and routes/)")
    cfg = json.loads(path.read_text())
    for key in ("timezone", "offices"):
        if key not in cfg:
            fail(f"set \"{key}\" in {path}")
    return cfg


def load_route(name, home_bound):
    path = CONFIG_DIR / "routes" / f"{name}.json"
    if not path.is_file():
        fail(f"no route at {path}; see Add an office in the README")
    r = json.loads(path.read_text())
    c, d = np.array(r["coords"]), np.array(r["durations"])
    # OSRM assumes the speed limit and no traffic; I drive slower, so pad to the next 15 minutes
    # and stretch every segment to match, keeping the sun lined up with where I'd really be.
    d = d * (math.ceil(d.sum() / 900) * 900 / d.sum())
    if home_bound:
        c, d = c[::-1], d[::-1]
    lon1, lat1, lon2, lat2 = map(np.radians, (c[:-1, 0], c[:-1, 1], c[1:, 0], c[1:, 1]))
    heading = (np.degrees(np.arctan2(np.sin(lon2 - lon1) * np.cos(lat2),
               np.cos(lat1) * np.sin(lat2) - np.sin(lat1) * np.cos(lat2) * np.cos(lon2 - lon1))) + 360) % 360
    mid = (c[:-1] + c[1:]) / 2
    return heading, d, np.cumsum(d) - d / 2, mid


def glare_minutes(day, route, departures, tz):
    """Minutes of the drive with the sun in your eyes, for each departure time."""
    heading, d, t_mid, mid = route
    midnight = dt.datetime.combine(day, dt.time(0), tz).timestamp()
    out = []
    for m in departures:
        az, el = sun(midnight + m * 60 + t_mid, mid[:, 1], mid[:, 0])
        off = np.abs((az - heading + 180) % 360 - 180)
        out.append(float(d[(el > 0) & (el <= MAX_ELEV) & (off <= HALF_FOV)].sum()) / 60)
    return out


def advise(departures, glare):
    """(leave-by, leave-after, worst start, worst end, peak minutes), or None when nothing to dodge."""
    deps = list(departures)
    bad = [i for i, g in enumerate(glare) if g >= BAD]
    if not bad:
        return None
    before = next((deps[i] for i in range(bad[0] - 1, -1, -1) if glare[i] <= CLEAR), None)
    after = next((deps[i] for i in range(bad[-1] + 1, len(deps)) if glare[i] <= CLEAR), None)
    return before, after, deps[bad[0]], deps[bad[-1]] + 5, max(glare)


def clock(m):
    m = int(round(m)) % 1440
    return f"{(m // 60 + 11) % 12 + 1}:{m % 60:02d} {'AM' if m < 720 else 'PM'}"


def line(label, advice, drive, arrive_label):
    if advice is None:
        return f"{label}: no glare worth dodging."
    before, after, start, end, peak = advice
    options = []
    if before is not None:
        options.append(f"on the road by **{clock(before)}** ({arrive_label} {clock(before + drive)})")
    if after is not None:
        options.append(f"leave at **{clock(after)}** or later")
    worst = f"Worst {clock(start)}–{clock(end)}, up to {peak:.0f} of {drive:.0f} min."
    return f"{label}: {' or '.join(options) or 'no clear time in range'}. {worst}"


def briefing(day, place, route_name, tz):
    to_work, home = load_route(route_name, False), load_route(route_name, True)
    drive = float(to_work[1].sum()) / 60
    am = advise(MORNING, glare_minutes(day, to_work, MORNING, tz))
    pm = advise(EVENING, glare_minutes(day, home, EVENING, tz))
    midnight = dt.datetime.combine(day, dt.time(0), tz).timestamp()
    lon, lat = to_work[3][0]  # sunrise and sunset where the drive starts
    _, el = sun(midnight + np.arange(1440) * 60.0, lat, lon)
    up = np.where(el > -0.27)[0]  # top edge of the disc clears the horizon
    return "\n".join([
        f"**{day:%a %b %-d}: {place}** ({drive:.0f} min drive)",
        line("Morning", am, drive, "there"),
        line("Home", pm, drive, "home"),
        f"Sunrise {clock(up[0])} · sunset {clock(up[-1])}",
    ])


def working_location(items):
    """Today's label, `homeOffice`, or None. A one-off entry for the day beats the weekly recurring one."""
    if not items:
        return None
    e = max(items, key=lambda e: (not e.get("recurringEventId"), e.get("updated", "")))
    p = e.get("workingLocationProperties", {})
    return p.get("officeLocation", {}).get("label") or p.get("customLocation", {}).get("label") or p.get("type")


def fetch_location(day, tz):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials

    start = dt.datetime.combine(day, dt.time(0), tz)
    r = AuthorizedSession(Credentials.from_authorized_user_file(TOKEN)).get(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        params={"eventTypes": "workingLocation", "singleEvents": "true",
                "timeMin": start.isoformat(), "timeMax": (start + dt.timedelta(days=1)).isoformat()},
        timeout=60)
    r.raise_for_status()
    return working_location(r.json().get("items", []))


def spool(text):
    """Atomic write into herald's queue, the way `@r2/contracts/spool` does it: .tmp then rename."""
    now = dt.datetime.now(dt.timezone.utc)
    entry = {"id": str(uuid.uuid4()), "receivedAt": now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
             "type": "commute", "commute": {"text": text}}
    QUEUE_NOW.mkdir(parents=True, exist_ok=True)
    name = f"{int(now.timestamp() * 1000)}-{entry['id']}"
    tmp = QUEUE_NOW / f"{name}.tmp"
    tmp.write_text(json.dumps(entry, indent=2, ensure_ascii=False))
    tmp.rename(QUEUE_NOW / f"{name}.json")


def main(argv):
    cfg = load_config()
    tz, offices = ZoneInfo(cfg["timezone"]), cfg["offices"]
    day = dt.date.fromisoformat(argv[argv.index("--date") + 1]) if "--date" in argv else dt.datetime.now(tz).date()
    try:
        # --location LABEL stands in for the calendar's working location (to try a route without a login).
        label = argv[argv.index("--location") + 1] if "--location" in argv else fetch_location(day, tz)
    except Exception as e:  # a silent 5 AM failure would read as "no glare today"
        text = f"Couldn't read today's working location, so no glare times: {e}"[:1500]
    else:
        if label in (None, "homeOffice"):
            print(f"{day}: {label or 'no working location'}, nothing to send")
            return
        if label not in offices:
            text = f"Working at **{label}** today; outrider has no route for it (add it to offices in {CONFIG_DIR / 'config.json'})."
        else:
            office = offices[label]
            text = briefing(day, office["name"], office["route"], tz)
    print(text)
    if "--dry-run" not in argv:
        spool(text)


if __name__ == "__main__":
    main(sys.argv[1:])
