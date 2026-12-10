# retinue

> **retinue** *(n.)* — a body of personal attendants, each with one job, serving one person.

retinue is the home of the sixteen small services that work on my behalf, all in one repo: one carries what I say into my watch to Claude Code sessions on two computers, one sorts my email into "now", "later" and "never" and says what matters out loud, one transcribes every screen recording I make and never does the same recording twice, one keeps a Claude session awake to look after my home server. They run on a Mac, a Windows PC, a NAS, and a phone and watch. They are not a monorepo: each member is an independent project with its own README, tests and config, and they only meet through files, HTTP and ssh. This repo holds the roster, the shared plumbing, and the tour.

**Take the tour:** <https://rascaltwo.github.io/retinue/> is a clickable map of every member by where it runs and who it talks to, with a card for each (what it does, why it's built that way, the clever bit). Its sibling is [ai-setup](https://github.com/RascalTwo/ai-setup), the public setup of agent rules and skills these members lean on, with its own [tour](https://rascaltwo.github.io/ai-setup/rascal-ai-setup-tour/).

## What's here

The most interesting first. Each member's folder has its own README; [`MEMBERS.md`](MEMBERS.md) is the full roster with how each one is run.

| Member | Runs on | What it does for me | The trick |
|---|---|---|---|
| [`switchboard`](members/switchboard/) | PC (reaches the Mac over ssh) | Carries what I dictate on my Pebble watch or phone to Claude Code sessions, and their answers back as notifications; its `live` process hears and sees what I show my phone and answers aloud | The same file runs on both computers (the Mac runs no service); every message takes the first lane that fits: a reply, a name I said, a classifier that is 90% sure, else a standing "Operator" session |
| [`concierge`](members/concierge/) | NAS | The public door to switchboard, and a phone page for talking to Claude the way the watch does | It stores nothing: conversations come from Claude Code's own transcripts; the secret is checked twice, at the door and again at switchboard |
| [`mailroom`](members/mailroom/) | Mac | Sorts every email `now` / `day` / `week` / `never` and says it in plain English on Discord | Two services split by power: `steward` alone holds the Gmail credentials, `herald` alone talks to Discord, and a file queue of raw messages is all they share |
| [`steno`](members/steno/) | Mac + PC | Catalogs and transcribes my screen recordings, with speakers labelled | Identity is a sha256: move a file between machines and the transcript follows it, no re-transcribing |
| [`recall`](members/recall/) | Mac + PC | Searches my past chats and recordings by meaning and by exact words at once | Each machine owns its own part and peers copy it read-only over ssh, so there is no shared database to corrupt |
| [`caretaker`](members/caretaker/) | PC | My home lab assistant: a long-lived Claude Code session that looks after the NAS, Home Assistant and the rest | It opens on demand, closes after 55 idle minutes so the next one starts on the current setup, and is the only agent allowed to touch Home Assistant |
| [`mediapause`](members/mediapause/) | Mac + PC | Pauses music on both computers while I dictate, and resumes after | It doesn't watch the hotkey (that drifted); it polls the OS's own "who is using the mic" record, so it can't get out of step |
| [`lookout`](members/lookout/) | Mac | Reads a Slack workspace's alert channels and hands each alert to one Claude tab that diagnoses it and never fixes it | No Slack app and no token on disk: it runs inside my already signed-in Slack browser tab |
| [`pantry`](members/pantry/) | NAS (tailnet only) | A picture-first phone app over my Grocy inventory: scan, add, use up, move, undo | Says "¾ left" by using the difference, then opening, and fills in unknown barcodes through a chain of product databases |
| [`outrider`](members/outrider/) | Mac | At 05:00 tells me when to leave so the low sun isn't in my eyes on the drive | NOAA solar formulas against the real road geometry, no model |
| [`usher`](members/usher/) | Mac | Runs my calendar syncs in order, asking before it reads Webex | Webex has no event ids, so a meeting is identified by link and start time and only events it marked as mirrors are ever changed |
| [`work-calendar-to-personal-calendar`](members/work-calendar-to-personal-calendar/) | Mac | Copies work meetings onto my personal calendar so my phone and watch can show them | Guests are never copied, because Google would add the copy to their calendars too |
| [`google-calendar-to-timeline-studio`](members/google-calendar-to-timeline-studio/) | Mac | Puts my meetings into my task planner so it plans around them | An event note `kelpie: <project>` turns a calendar slot into agent work |
| [`porter`](members/porter/) | Mac | Moves finished recordings to the PC at 18:00 | Copy, compare sha256, then delete, and only after steno is done with the file |
| [`basic-memory-sync`](members/basic-memory-sync/) | Mac + PC | Keeps both copies of my notes editable offline | A Git branch per device, one coordinator merges, and a conflict keeps both versions under "Needs review" |
| [`bg-rotate`](members/bg-rotate/) | Mac | Changes my video-call background every workday | It rewrites the file each app already points at, even Chrome's database blob for Meet |

## Why this name

The naming was already there, across years of unrelated projects, before anyone noticed the pattern:

| | |
|---|---|
| **steward** | manages the household |
| **herald** | announces |
| **steno** | takes dictation |
| **scribe** | writes it down |
| **hermes** | carried the messages (deceased) |
| **wayfinder** | guides |
| **fleet** | marshals the others |

They're staff. `retinue` is the collective noun for exactly that, so it's the one name that explains why `herald` and `steward` are siblings. `mailroom` is the member that `steward` and `herald` jointly are: a mail room is a *place*, staffed by a steward and a herald, so it can't claim to be the container.

## What this repo is (and isn't)

**One repo, not a monorepo.** A member merges in with `git subtree add`, history and all, and lives under `members/`. Afterwards there is one `.git`, one `git log`, one `git status`, and the member's own repo is deleted, because its commits are already here. The coherence lives in the roster and the tour rather than in the tree: each member has its own language, tests and deploy.

Deliberately **not** git submodules. They buy pinned reproducibility, which is not a thing personal daemons need, in exchange for detached-HEAD and `--recursive` friction, and the whole point is that this feels like one repo, which is the one thing submodules never do.

**`steno` is in, but only its code.** It was a catalog that used git as its sync protocol: 8,113 of its 8,909 commits touched only `records/`, which is 1.8 GB of meeting transcripts. Merging that whole would have buried the hand-written commits under eight thousand machine-written ones, dragged hundreds of megabytes of private transcripts into a repo destined to be published, and broken the five-minute two-machine sync.

So it was split. The code is a member like any other, with the records purged from *history*, not merely deleted. The catalog is its own private repo that both machines still sync bidirectionally, found through `STENO_DATA`. **The rule that produced this: a member whose history is generated state is not a drawer. Split the state out or keep it a neighbour.**

**`shared/` is the one exception to independence:** code more than one member runs, imported by path. Today that is `herdr_session.py`, the long-lived Claude tab code used by switchboard, caretaker and lookout.

**A member is something I built that works on my behalf, and that serves me, not my agents.** An LLM inside a member is an implementation detail, the same way a regex is: delete every AI agent from the machine and `mediapause` still pauses the music, `steno` still catalogs recordings, `mailroom` still triages the inbox. That is why `mailroom` is here and tools whose output only means something inside an agent session belong in [ai-setup](https://github.com/RascalTwo/ai-setup).

## How they fit together

```
                          ┌──────────┐
   Gmail ────────────────►│ steward  │  classifies now/day/week/never
                          └────┬─────┘  (only holder of Gmail creds)
                               │ queue/ (raw RFC-822)
                          ┌────▼─────┐
   outrider ─────────────►│  herald  │  ──► Discord briefings
   (also writes the queue)└──────────┘     (no Gmail access, by design)

   screen recordings ────►┌──────────┐
   (Mac and PC folders)   │  steno   │──► transcripts, sha256 identity,
                          └────┬─────┘    never re-transcribes a moved file
                               │ calls
                        ┌──────▼────────┐
                        │transcribe-media│ (whisper.cpp / mlx, an ai-setup skill)
                        └───────────────┘

   watch / phone ──► concierge (NAS) ──► switchboard (PC) ──► Claude Code sessions
                                              │                (PC and, over ssh, Mac)
                                              └──► answers back as notifications

   dictation hotkey ────►┌────────────┐  Tailscale   ┌────────────┐
                         │ mediapause ├─────────────►│ mediapause │
                         │    Mac     │◄─────────────┤     PC     │
                         └────────────┘              └────────────┘
                          pauses media on BOTH, either direction
```

**The coupling that matters most:** steward → herald is one-way through a file queue. herald cannot read mail; steward cannot post. That separation is deliberate, so keep it.

**Two lessons from macOS, measured not guessed.** The Accessibility permission is bound to a binary's *code hash*, not its path. Moving a member (`mediapause` and `usher`'s `wx` hold such grants) does not break it; rebuilding does, because the hash changes, and then you remove the stale entry with `-` and re-add it, since toggling it off and on does not work. So members resolve their own paths relative to their binary, a move costs nothing, and only a recompile costs a re-grant.

## Config: private values live in each member's own config

Nothing private is in this repo: no addresses, credentials, drive paths or names. Each member reads its own values from the config it already has (environment variables, a `.env`, or `~/.config/<member>/`), and **fails loudly if one is missing**: it stops at start with a message naming the setting and the file to put it in, instead of running on a placeholder that quietly connects to nothing. Most members ship an example (`.env.example`, `env.example`, `config.example.json` or an `examples/` folder) with neutral values such as `my-pc` and `my-tailnet.ts.net`; copy it, fill it in, and the member's own README says the rest. `usher`, the two calendar syncs, `basic-memory-sync` and `bg-rotate` have no example file yet and document their keys in their READMEs instead.

Because the same machine names repeat across members, the same value is written in several configs. That is the cost of members that stay independent.

## How this repo is published

The real history lives on a private trunk branch that is never published. To publish, a script snapshots that tree into one parentless commit, strips the design notes (`docs/adr/`) and rewrites links to them as plain text, then runs `scripts/private-scan.sh` against a private list of values that must never appear (names, hosts, paths) and refuses to publish if anything matches. The public `main` is that single snapshot with no history. The scan only knows what is on its list, so a new kind of private value gets a line the day it first appears.

The tour is built from `viz-pages/` and deployed to GitHub Pages with `viz-pages/deploy.sh`.

## License

[MIT](LICENSE).
