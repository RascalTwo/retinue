# Google Calendar to Timeline Studio

Puts my Google Calendar meetings into my Timeline Studio plan as planned tasks, so the scheduler works around them. One-way and deterministic (no model). [`usher`](../usher/README.md) runs it. Each run sends one atomic command batch.

## What it does

- One task per timed meeting in the next 30 days: id `gcal-<eventId>` (recurring meetings
  use the instance id), label `📅 <title>`, one planned stretch, `noQueue`, the `meeting`
  shape (added to the plan on the first run).
- Skipped: all-day events, non-default event types (working location, out of office,
  focus time), declined, cancelled, and events whose link is already a hand-made task's
  `url`. Maybe and unanswered meetings are kept.
- Link: Meet or video link, else the Webex link from a [`usher`](../usher/README.md)
  mirror, else an http `location`, else the event's Google page.
- More calendars: each `gwsCalendars` entry (`{"account": "personal", "color": "personal"}`) is read through the `gws` CLI's own login for that account (`~/.config/gws-<account>`, set up by the google skill), and its meetings get that entry's colour. A failed read fails the run rather than removing that calendar's tasks.
- Work meetings: read from the copy [`work-calendar-to-personal-calendar`](../work-calendar-to-personal-calendar/README.md) keeps on the personal account, listed in `gwsCalendars` with its `calendarId`, and with the top-level `calendarId` set to `null` so the work calendar isn't read directly. A copy's task keeps its source event's id and link. A dedicated calendar reading as empty fails the run, because that means it was cleared, not that every meeting was cancelled.
- Colour: the first `colorRules` entry (`{"match": "<regex>", "color": "<id>"}`, any case) whose `match` is in the title, else `mirrorColor` for Webex mirrors, the `gwsCalendars` entry's colour for its events, `color` otherwise. The sync rewrites a meeting's colour every run, so a rule is how a meeting keeps a project its calendar doesn't give it.
- Agent work: an event whose notes have a line `kelpie: <project>` (a file in `~/.config/kelpie/projects/`) becomes a task For **Agent** in that project's colour (its `color:`, else the file name, as Kelpie reads it), not before the event's start and due at its end, with no planned stretch, the rest of the notes as its description, and signed off: the marker is the human's sign-off, so each week's copy goes straight to Kelpie's build queue, which takes the earliest deadline first. An unknown project leaves it a meeting and says so in the log.
- A moved, renamed or relinked meeting updates its task; one gone from the window is
  removed. It owns only tasks whose `ref` starts with `gcal:`, and never removes past
  meetings, finished tasks, or tasks with logged sessions.
- Status on the page: each run rewrites its own line of the plan's notice
  (`📅🔄 Mon 3:40 AM`, or `📅⚠️ Mon 3:40 AM: <error>`) and leaves the rest alone.

## Files

| Path | |
|---|---|
| `~/.config/google-calendar-to-timeline-studio/` (0700) | `client.json` (OAuth client), `token.json` (refresh token), optional `config.json` (keys and defaults: `DEFAULTS` in `sync.py`) |
| `~/.local/state/google-calendar-to-timeline-studio/` | `last-run.json` (`at`, `ok`, counts or `error`), `sync.log` |

The Timeline Studio URL and token come from the file named by `timelineConfig`.

## Setup

Steps 1 and 2 are only for reading a calendar directly (`calendarId`), which `outrider` still relies on through `token.json`.

1. In a Google Cloud project: enable the Google Calendar API, set the OAuth consent
   screen to **Internal** (an External app in testing gets refresh tokens that expire in
   7 days), create a **Desktop app** OAuth client, and save its JSON as `client.json`.
   The secret is shown only at creation.
2. `./login.py`: pick the account, click Allow. Re-run it if the log shows `invalid_grant`.
3. `./sync.py --dry-run` prints the commands without writing. [`usher`](../usher/README.md) has the schedule.

Test the rules with `python3 test_sync.py` (no network).
