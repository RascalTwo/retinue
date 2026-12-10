# Work calendar to personal calendar

Copies my work meetings, with their real details, into a calendar called `Work` on my personal Google account. My phone's personal profile can read that calendar, and my Pebble's timeline reads the phone. Work sharing to outside addresses stops at free/busy, and the watch can't see work-profile calendars, so a copy is the way in.

One-way and deterministic (no model). [`usher`](../usher/README.md) runs it.

## What it does

- One copy per timed meeting in the next 30 days: title, time, location, notes, meeting link, free/busy, reminders and visibility. Recurring meetings copy as single events.
- Skipped, as in [`google-calendar-to-timeline-studio`](../google-calendar-to-timeline-studio/README.md): all-day events, non-default event types, declined and cancelled. Maybe and unanswered meetings are kept.
- Moved or renamed meetings update their copy; cancelled, declined or removed ones lose it. Webex mirrors already on the work calendar copy like any other event.
- **Guests are never copied.** Google adds an event to its guests' calendars even with `sendUpdates: none`, so colleagues would see my copy.
- Each copy records the source event's id and page link and my RSVP in `extendedProperties.private` (`sourceId`, `sourceLink`, `rsvp`), and a hash of what was copied, which is how a change is detected. Neither the phone nor the watch shows these. [`google-calendar-to-timeline-studio`](../google-calendar-to-timeline-studio/README.md) reads this calendar and uses the id and link so its tasks stay the same.
- It only ever writes to events it created. An event added by hand to the calendar is left alone, but a hand edit to a copy lasts only until the source changes.
- A failed read changes nothing, and neither does a source that reads as empty. One refused write doesn't stop the others; the next run retries it.

## Is it working?

Each run rewrites its own line of the Timeline Studio plan's notice: `⌚🔄 Fri 2:05 PM`, or `⌚⚠️ Fri 2:05 PM: <error>`. An old time there means usher isn't running it, and the calendar on the phone is stale. `~/.local/state/work-calendar-to-personal-calendar/` holds `last-run.json` and `sync.log`.

## Setup

Reads and writes through the `gws` logins from the `google` skill (`~/.config/gws-<account>`). Config is `~/.config/work-calendar-to-personal-calendar/config.json`; `calendarId` is required and the other keys and their defaults are `DEFAULTS` in `sync.py`.

1. Create the calendar and put its id in the config. This must be a dedicated calendar, not your main one:

   ```bash
   gws calendar calendars insert --json '{"summary":"Work","timeZone":"America/Chicago"}'
   ```

2. `./sync.py --dry-run` prints the changes without writing. [`usher`](../usher/README.md) has the schedule.
3. On the phone, turn on Sync for the calendar in Google Calendar. Google Calendar can show it while the Pebble app still can't: if it's missing from the Pebble app's **Settings > Phone > Calendar > Calendars**, force a sync in Android's account settings (**Account sync > Google Calendar**), then tick it there.

Test the rules with `python3 test_sync.py` (no network).
