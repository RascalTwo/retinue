#!/usr/bin/env -S uv run --script
# /// script
# dependencies = ["numpy"]
# ///
# ./test_outrider.py — sun math, location choice and advice, on fixtures. No network.
import datetime as dt
import os
from pathlib import Path
from zoneinfo import ZoneInfo

# The made-up Seattle sample, so the test needs no one's real routes.
os.environ["OUTRIDER_CONFIG"] = str(Path(__file__).resolve().parent / "examples")

import numpy as np

from outrider import EVENING, MORNING, advise, briefing, glare_minutes, load_route, sun, working_location

TZ = ZoneInfo("America/Los_Angeles")

# Sun: sunrise-sunset.org gives Seattle sunrise 7:38 AM, sunset 6:08 PM on 2026-10-22.
midnight = dt.datetime(2026, 10, 22, tzinfo=TZ).timestamp()
_, el = sun(midnight + np.arange(1440) * 60.0, 47.6062, -122.3321)
up = np.where(el > -0.27)[0]
assert abs(up[0] - (7 * 60 + 38)) <= 2 and abs(up[-1] - (18 * 60 + 8)) <= 2, (up[0], up[-1])

# Location: the one-off entry for the day beats the weekly recurring one, whichever came first.
recurring_client = {"recurringEventId": "r", "updated": "2026-10-30",
                    "workingLocationProperties": {"type": "officeLocation", "officeLocation": {"label": "Annex"}}}
one_off_hall = {"updated": "2026-10-19",
                "workingLocationProperties": {"type": "officeLocation", "officeLocation": {"label": "Main Office"}}}
assert working_location([recurring_client, one_off_hall]) == "Main Office"
assert working_location([{"workingLocationProperties": {"type": "homeOffice", "homeOffice": {}}}]) == "homeOffice"
assert working_location([]) is None

# Advice: the clear times on either side of the bad stretch.
deps = range(0, 50, 5)
assert advise(deps, [0, 0, 2, 9, 12, 9, 3, 1, 0, 0]) == (5, 35, 15, 30, 12)
assert advise(deps, [0, 3, 0, 0, 0, 0, 0, 0, 0, 0]) is None

# The drive is padded up to the next 15 minutes: 21 -> 30.
assert round(load_route("seattle", False)[1].sum()) == 30 * 60

# The sample route on 2026-10-22 at that padded pace: clear up to a 7:15 departure and again from 10:45.
day = dt.date(2026, 10, 22)
before, after, *_ = advise(MORNING, glare_minutes(day, load_route("seattle", False), MORNING, TZ))
assert (before, after) == (7 * 60 + 15, 10 * 60 + 45), (before, after)
assert advise(EVENING, glare_minutes(day, load_route("seattle", True), EVENING, TZ)) is not None
assert len(briefing(day, "Eastside Office", "seattle", TZ)) < 1500

print("ok")
