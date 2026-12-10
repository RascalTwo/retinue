# outrider

Rides ahead and checks the road. At 05:00 on workdays it reads where my work calendar says I'm working today, works out when the sun will be low and in my eyes on that drive from home and back, and sends me two departure times each way through herald: one to beat the glare, one to wait it out. Deterministic, no model.

## What it does

- **Where I'm going:** the work calendar's working location for today, looked up in `offices` in `~/.config/outrider/config.json` (label → name and route). `Home` or no entry: sends nothing. A label not in `offices`: says it has no route for it. When a day has two entries, the one-off one beats the weekly recurring one, as Google shows it.
- **The roads:** `~/.config/outrider/routes/<name>.json`, the driving route from home as OSRM returned it once (coordinates plus seconds per segment). The trip home is the same roads reversed. OSRM drives at the limit with no traffic, so the drive is padded up to the next 15 minutes (36 → 45) and every segment stretched to match.
- **The sun:** NOAA's solar position formulas with refraction, in the `timezone` from the config. A stretch of road has glare when the sun is above the horizon, at most 25° up, and within 30° of the heading.
- **The advice:** for each departure time (every 5 minutes, 04:30–11:00 and 13:00–21:00) it adds up the minutes of glare. A drive with 8 or more is worth dodging. "On the road by" is the last time before that with a minute or less; "leave at … or later" is the first one after.
- **How it reaches me:** a `commute` entry in `../mailroom/queue/now/`, which herald sends verbatim with a ☀️ within a minute. If the calendar can't be read, it says so rather than staying quiet, since silence would read as "no glare today".

Not modelled beyond that padding: traffic jams, clouds, hills, trees, buildings.

## Set it up

My routes and offices are private, so none ship. `examples/` holds a made-up one: a 21-minute drive across Seattle to an "Eastside Office". Copy it to start, then replace it with yours:

```bash
mkdir -p ~/.config/outrider && cp -r examples/config.json examples/routes ~/.config/outrider/
```

`config.json` is `{"timezone": "America/Los_Angeles", "offices": {"<calendar working-location label>": {"name": "<what to call it>", "route": "<file in routes/, no .json>"}}}`. A missing config or route stops the run with a message naming the file.

## Files

| Path | |
|---|---|
| `~/.config/outrider/config.json`, `~/.config/outrider/routes/` | Your timezone, offices and routes (`OUTRIDER_CONFIG` points elsewhere). |
| `~/.config/google-calendar-to-timeline-studio/token.json` | The calendar login, borrowed from that member. A plain file on purpose: gws keeps its login in the keychain and deletes it when the keychain is unreachable. |
| `~/.local/state/outrider/outrider.log` | Every run's output. |

## Run it

```bash
./outrider.py --dry-run                    # print today's message, send nothing
./outrider.py --date 2026-12-15 --dry-run  # any other day
OUTRIDER_CONFIG=examples ./outrider.py --date 2026-12-15 --location "Eastside Office" --dry-run  # the sample, no calendar login
./test_outrider.py                         # sun, location choice, advice, on the sample; no network
```

## Add an office

Get its route from your home (`https://router.project-osrm.org/route/v1/driving/<lon>,<lat>;<lon>,<lat>?overview=full&geometries=geojson&annotations=duration`), keep `geometry.coordinates` as `coords` and `legs[0].annotation.duration` as `durations` in `~/.config/outrider/routes/<name>.json`, and add its calendar label to `offices` in the config.

## Load the job

```bash
d=$PWD s=~/.local/state/outrider l=com.r2.outrider
mkdir -p "$s"  # launchd creates the log file, never its folder
sed -e "s#{uv}#$(command -v uv)#" -e "s#{script}#$d/outrider.py#" -e "s#{state}#$s#" daemon/$l.plist > ~/Library/LaunchAgents/$l.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/$l.plist
launchctl kickstart gui/$(id -u)/$l   # run once now
```
