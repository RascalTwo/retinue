# Members

The roster. Everything else these machines run is in a private inventory (a note outside this repo),
which answers a different question.

## What makes something a member

**A member is something I built that works on my behalf.** Two tests, and a thing
has to pass both:

- **I built it.** `voicemode` and `basic-memory` run constantly and are not members —
  they are dependencies.
- **It serves me, not my agents.** `dream` and `viz-server` are mine and run
  unattended, but their output only means something inside an agent session, so they
  belong to `ai-setup`. Delete every AI agent from this machine and a member keeps
  working: `mediapause` still pauses the music, `steno` still catalogs recordings,
  `mailroom` still triages the inbox.

An LLM inside a member is an implementation detail, the same way a regex is. That is
why `mailroom` is here and `dream` is not.

## The roster

| Member | Machine | In this repo | Runs via | What it does |
|---|---|---|---|---|
| **mailroom** — `steward` + `herald` | Mac | ✅ `members/mailroom` | LaunchAgents `com.r2.mailroom.steward` / `.herald` | Sorts every message `now`/`day`/`week`/`never` and says it out loud in plain English. `steward` holds the ONLY Gmail credentials and spools to a file queue; `herald` owns Discord and cannot read mail |
| **mediapause** | Mac + PC | ✅ `members/mediapause` — both machines run it from here | `com.mediapause.daemon` · Startup `mediapause.lnk` | Pauses media on both machines while dictating, and resumes when you stop |
| **steno** | Mac + PC | ✅ `members/steno` (code only) | `com.steno.sweep` (60s) · PC `\steno-sync` (5m), `\steno-sweep` (hourly) | Catalogs screen recordings by sha256 and never re-transcribes a moved file. ⚠️ see Open Items — ingesting recordings with a dead audio track |
| **google-calendar-to-timeline-studio** | Mac | ✅ `members/google-calendar-to-timeline-studio` | by `usher` | Puts my Google Calendar meetings into my Timeline Studio plan as planned tasks; status in `~/.local/state/google-calendar-to-timeline-studio/last-run.json` |
| **work-calendar-to-personal-calendar** | Mac | ✅ `members/work-calendar-to-personal-calendar` | by `usher` | Copies my work meetings, with real details, into a calendar on my personal Google account so my phone and Pebble can show them; status in the plan's notice and `~/.local/state/work-calendar-to-personal-calendar/last-run.json` |
| **usher** | Mac | ✅ `members/usher` | `com.r2.usher` (15m, 06–18) · `com.r2.usher.webex` (started by usher) | Runs my calendar syncs in order: asks three times a workday before copying Webex meetings to my work calendar, then runs the two members above; status in the plan's notice and `~/.local/state/usher/last-run.json` |
| **switchboard** | PC (reaches the Mac over ssh) | ✅ `members/switchboard` | PC `switchboard` (logon), and `live` (logon, its socket; see its README) | Carries what I dictate on my Pebble or phone to Claude Code sessions on either machine, and their answers back as notifications. Its `live` process hears and sees what I show my phone's Live screen, answers aloud, and keeps the conversation on the PC |
| **concierge** | NAS | ✅ `members/concierge` | homelab `nas-apps/concierge` (always on) | The voice hub: the public door to switchboard on the PC, and the phone page for talking to Claude like the watch does |
| **pantry** | NAS | ✅ `members/pantry` | homelab `nas-apps/pantry` (always on, tailnet only) | A picture-first phone app over Grocy: places, Everything and search, with how much is left |
| **caretaker** | PC | ✅ `members/caretaker` | `caretaker-close-idle` (5m) · `herdr-server` (logon) | My home lab assistant: a long-lived Claude Code session that looks after the NAS, Home Assistant, Lightsail and the PC, reached through a skill or by voice via the Operator |
| **lookout** | Mac | ✅ `members/lookout` | `com.r2.lookout` (always on) | Reads a work Slack workspace's alert channels (named in its config) through my signed-in Slack tab and hands each alert to one long-lived Claude tab that diagnoses it, never fixes it |
| **basic-memory-sync** | Mac + PC | ✅ `members/basic-memory-sync` | Mac `com.basicmemory.sync` (5m) · PC `\BasicMemory-Sync` (5m) | Keeps both Basic Memory libraries editable offline; the PC coordinates Git merges and marks conflicts for review |
| **bg-rotate** | Mac | ✅ `members/bg-rotate` | `com.r2.bg-rotate` (06:00 workdays + login) | Changes my Zoom, Webex and Google Meet call background every workday to a random image from a folder, showing each once per cycle |
| **porter** | Mac | ✅ `members/porter` | `com.r2.porter` (18:00 workdays) | Moves my finished screen recordings to the home PC's Recordings share once steno and clerk are done with them, checking every copy before deleting it from the Mac; log in `~/Library/Logs/porter.log` |
| **outrider** | Mac | ✅ `members/outrider` | `com.r2.outrider` (05:00 workdays) | Reads today's working location from my work calendar and DMs me, through herald, when to leave each way so the low sun isn't in my eyes; log in `~/.local/state/outrider/outrider.log` |

**`steno` carries its catalog in a separate private repo.** Only the code is a
member. [`README.md`](README.md) has the reasoning; the short version is that 1.8 GB
of meeting transcripts belongs nowhere near a repo that gets published.

| | Mac | PC |
|---|---|---|
| catalog | `~/steno-data` | a folder on the PC's data drive |
| bare remote | — | a bare repo beside it (both push here) |
| `STENO_DATA` | baked into the launchd plist | baked into both scheduled tasks |

`STENO_DATA` is the data repo's **root**, not its `records/` directory: the git
operations need the repo. Unset, steno exits rather than reporting an empty catalog —
which is what re-transcribing 7,000 recordings would look like on the way in.

**These syncs solve different write patterns.** Steno's catalog has two writers that
commit independent records, so both push to a bare repo and the five-minute PC job
merges their branches. Retinue has one writer, so the Mac pushes to a bare repo on the PC
and the PC pulls `--ff-only` every fifteen minutes. Basic Memory has two independent
writers that may edit the same note: each device commits offline on its own branch,
and only the PC coordinator merges into `main`. It uses the PC's local Ollama model
for same-note conflicts, with a deterministic `Needs review` fallback that preserves
both exact versions if the model omits or changes either one. The memory corpus has
its own bare repo and is kept out of retinue's code history.

**`transcribe-media` is not a member**, though `steno` cannot work without it. It is
an `ai-setup` skill — on the Mac `~/.claude/skills/transcribe-media` is a symlink into
`ai-setup/skills/`, installed by that repo's installer. A thing `steno` depends on is
a dependency, not a sibling. It is listed in the private inventory.

## Entry requirement

A member must be its own git repo before it moves in — `git subtree add` fetches
from one. No exceptions: `mediapause` had no history, so it got a `git init` first
rather than becoming a special case.

Moving a member is cheap, but see the grant rule in [`README.md`](README.md) before
moving anything holding a macOS permission. Members should resolve their own paths
relative to their binary so a move needs no rebuild — `mediapause` walks up looking
for `config.json`, and its plist is a template rather than one person's home
directory.
