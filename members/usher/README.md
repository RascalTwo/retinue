# Usher

Runs my calendar syncs in order, so a meeting that lands in Webex reaches my work calendar, my phone, my Pebble and my Timeline Studio plan. Deterministic, no model.

Every 15 minutes from 06:00 to 18:00, one run does:

1. **Webex to work calendar**, on workdays at 7:00, 11:30 and 3:30 only, and only if I press **Sync now**. Reading Webex takes over the keyboard and mouse for about 3 minutes, so a dialog asks first, and no answer skips it. A slot missed while the Mac slept asks once at the next run that day and doesn't carry to the next day. If Webex is closed, it opens it after I press Sync now.
2. [`work-calendar-to-personal-calendar`](../work-calendar-to-personal-calendar/README.md).
3. [`google-calendar-to-timeline-studio`](../google-calendar-to-timeline-studio/README.md).

One step failing doesn't stop the others. Steps 2 and 3 stay their own members, with their own config, logs and notice lines; usher only calls them. Nothing reaches the watch or the plan between 18:00 and 06:00, by choice.

`usher webex` runs step 1 now, without asking and at any hour. `usher webex --dry-run` shows what the last extract would change, without touching Webex or the calendar.

## The Webex step

Webex has no event ids, and it shows every Outlook meeting, including Zoom and Meet ones. So a meeting is identified by its link and start time, and only events whose description starts with `MIRRORED-FROM-WEBEX` are ever changed. Every write carries `sendUpdates: none`.

| Webex row | Action |
|---|---|
| A non-mirror event has the same start and end, and the same title or join link | Skip it, and delete any mirror of it: native beats mirror |
| A mirror has the same link and start | Update it if anything differs |
| A mirror has the same link or title on the same date | Move it |
| Nothing matches | Create a mirror |
| Unmatched mirror, dated before the list's last day | Delete it: the meeting was cancelled |
| Unmatched mirror, on or after the list's last day | Keep it: the list may just end there |
| More than one event could be the match | Skip them all and note it |

All-day rows, multi-day events (Webex lists them on every day, each opening its first day) and titles in `excludeTitles` are ignored. Webex desktop shows only 30 days ahead, so `--days 30` is as far as the mirror can reach. Webex's description stays out of the mirror because it can hold passwords.

An extract with any unreadable row, an empty extract or a failed extractor writes nothing, since a partial read would delete live mirrors. The extractor gets one retry, because Webex fills in its calendar over a minute or so after it starts.

## Is it working?

Each run rewrites its own line of the Timeline Studio plan's notice: `🎟️🔄 Fri 2:05 PM`, or `🎟️⚠️ Fri 2:05 PM: <what's wrong>`. An old time means usher isn't running. A Webex problem stays there until the next Webex run. The notice is readable by anyone with the plan's link, so ambiguous titles stay in `~/.local/state/usher/ambiguous.json`, beside `last-run.json` and `usher.log`.

## Setup

Reads and writes through the work `gws` login from the `google` skill (`~/.config/gws-work`). Config is `~/.config/usher/config.json`; the keys and their defaults are `DEFAULTS` in `usher.py`.

1. Build the extractor, and load both jobs. `com.r2.usher.webex` never starts by itself; usher kickstarts it.

   ```bash
   d=$PWD s=~/.local/state/usher w=~/.local/share/webex-calendar
   mkdir -p "$s" "$w/out" ~/.local/bin
   swiftc -O wx.swift -o "$w/wx"
   ln -sf "$d/usher.py" ~/.local/bin/usher
   sed -e "s#{wx}#$w/wx#" -e "s#{state}#$s#" daemon/com.r2.usher.webex.plist > ~/Library/LaunchAgents/com.r2.usher.webex.plist
   sed -e "s#{uv}#$(command -v uv)#" -e "s#{script}#$d/usher.py#" -e "s#{state}#$s#" daemon/com.r2.usher.plist > ~/Library/LaunchAgents/com.r2.usher.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.r2.usher.webex.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.r2.usher.plist
   ```

2. Grant Accessibility to the `wx` binary itself: **System Settings > Privacy & Security > Accessibility > +**, then press **Cmd-Shift-G** and paste `~/.local/share/webex-calendar/wx`. launchd starts `wx` directly so that nothing else needs the grant; started from `usher.py`, macOS would hold `uv` responsible. Rebuilding `wx` changes its hash and loses the grant ([why](../../README.md)): remove the old entry with **-** and add it again.

Test the rules with `python3 test_usher.py` (no network).
