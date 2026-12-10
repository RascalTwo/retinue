# steno

A deterministic transcription catalog for personal screen recordings, running on two machines.

It keeps a verbatim record and **nothing else** — no summaries, no client tagging, no action
items. Those are a deliberate later stage, excluded from v1.

## Status — as of 2026-09-25

**Steps 0–4 are done and step 5 is open.** Both daemons are live and the backlog is draining.
Since the rollout, steno has gained cross-machine browsing and search, audio clips, speaker
labelling with human review, and a local web UI (`steno ui`) — all below, under
[UI](#ui) and in [`docs/SPEAKERS.md`](docs/SPEAKERS.md).

| Step | State |
|---|---|
| [0 — repo, schema, CLI](docs/ROLLOUT.md#step-0--repo-schema-cli-skeleton) | **done** — all four derived formats byte-identical to Whisper's own output |
| [1 — port `transcribe-media`](docs/ROLLOUT.md#step-1--port-transcribe-media) | **done** — 4/4 on macOS *and* the PC (whisper.cpp on CUDA) |
| [2 — sweep daemon](docs/ROLLOUT.md#step-2--sweep-daemon-on-the-mac) | **done** — running on `~/Movies` |
| [3 — sync](docs/ROLLOUT.md#step-3--sync) | **done** — all 3 checks green; both machines round-trip records byte-for-byte |
| [4 — PC deployment](docs/ROLLOUT.md#step-4--pc-deployment) | **done** — quality matches the Mac at 98.6%. Reboot check accepted by Joseph, not empirically observed |
| [5 — floodgates](docs/ROLLOUT.md#step-5--open-the-floodgates) | **open.** Both USB roots live on the PC, curated to ~7,000 queued. Its two checks can only be judged as it drains |

**Moving a recording never re-transcribes it, and leaves one record.** Take a file off the Mac,
put it on `D:\media` via USB, and the PC recognises the `sha256` and copies the existing
transcript into its own record — no GPU. The Mac's record goes `media: absent`, and once the
Mac can see the PC's copy it deletes **its own** record. One recording, one record, on the
machine that has the file. Verified end to end on a real 835 MB recording.

**Both daemons are live**, low priority, one transcription at a time.

| | Mac | PC |
|---|---|---|
| Scheduler | launchd agent | Task Scheduler |
| Jobs | `com.steno.sweep` (60 s) — **transcription only** | `steno-sweep` (**1 h**), `steno-sync` (5 min) |
| Watching | `~/Movies` | `D:\Recordings`, `D:\screens`, `D:\media` |
| Engine | `parakeet-mlx`, fallback `mlx_whisper` | `parakeet` (onnx-asr, CUDA) on the RTX 4070 Ti SUPER, fallback `whisper.cpp` |
| Off switch | `launchctl unload ~/Library/LaunchAgents/com.steno.sweep.plist` | `schtasks /Delete /TN steno-sweep /F` (and `steno-sync`) |

The PC sweeps **hourly**, not per minute: new recordings rarely land there, and the interval
only governs how soon an *idle* daemon notices one — a single sweep drains the whole ready
queue, so throughput is untouched. It also stops it re-walking two USB roots every minute.

### Reviewing the state

```sh
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py progress               # how much is left — BOTH machines, one screen
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py status                 # queue, failures, gear, and sync health
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py log -n 25              # catalog events from BOTH machines, newest first
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py absent                 # transcripts whose media is gone everywhere
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py duplicates             # content held by more than one record
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py recordings --machine my-pc --since 2026-01-01 --status absent
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py search "action items"  # every transcript, both machines
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py transcript RECORD      # timestamped lines, [Name] / [Name?]
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py review start           # label speakers segment by segment, then
STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py review commit          #   one commit (docs/SPEAKERS.md#review-sessions)
```

`progress` is the "am I nearly done?" command, and it answers for the machine you are *not*
sitting at:

```
a-laptop    [##########################..]  92.3%   72 done, 6 to go  (live)
a-desktop        [#...........................]   2.5%   176 done, 6,953 to go

TOTAL                  [#...........................]   3.4%   248 of 7,207 recordings
```

This machine is measured live; the other reports what it last published to
`progress/<machine>.json`, so the answer still works while it is asleep.

There is no logging subsystem: every catalog change is a git commit and the repo is shared, so
**git history is the reconciliation log for both machines**, and each commits under its own
machine id. `log` only filters and formats it.

`status` ends with a `sync` line — how long since this machine was last reached, how many
records it still holds alone, and a loud `WEDGED` or `** STALE **` if something broke. **That
line is the thing to look at**, because a repo stuck mid-merge cannot commit at all, which
stops transcription while still looking like a healthy daemon.

Before trusting a change, run `./check` (see [Developing](#developing)).

## Starting a fresh session

Paste this:

> Read `~/retinue/members/steno/README.md`, then `docs/DESIGN.md`, `docs/ENVIRONMENT.md`,
> `docs/GOTCHAS.md`, and `docs/ROLLOUT.md` in that order (and `docs/SPEAKERS.md` before any speaker work).
>
> That's `steno`, a two-machine transcription catalog. Steps 0–4 are built and verified and
> step 5 is open — both daemons are live, the PC is draining a ~7,000 recording backlog, and
> the machines sync themselves. **Nothing is half-built.** Start by running
> `STENO_DATA=~/steno-data python3 ~/retinue/members/steno/steno.py status` on the Mac and
> `steno log` to see what has been happening.
>
> The remaining work is listed under "What's next" in `README.md`. Ask me before starting
> anything that changes what gets transcribed.
>
> The decisions are settled and the reasons are in `GOTCHAS.md`. Don't re-litigate them; if
> something looks wrong, check `GOTCHAS.md` first, because most of those decisions were
> reversed at least once and the second answer is the load-bearing one.
>
> Nothing is blocking. Step 5 is already open and draining — **ask me before changing what
> gets transcribed** (adding or removing a watched root, or an ignore pattern).
>
> There's more detail in basic-memory at `projects/steno/` if you need the raw measurements
> behind a decision, though these five documents are the source of truth.

## Developing

`steno.py` is the CLI and the launchd entry point; the logic is the `steno/` package beside
it, which the CLI and the UI's API only call and print. launchd calls `python3 steno.py
sweep` with the system interpreter, no venv, so **everything the sweep imports is stdlib**
(`import steno` there finds the package, not the script). Two parts need an extra and are
imported only by the commands that use them: `steno/speakers.py` (`speakers`: numpy,
sherpa-onnx, for the voice pass and review enrolment) and `steno/api/` (`ui`:
FastAPI, uvicorn, for `steno ui`). A test sweeps with every extra masked. The uv project
is for development only. Everything runs on Python 3.12: the PC's daemon is
`C:\Python312`, so `requires-python`, ruff's target and pyright's `pythonVersion` are all
3.12, and nothing newer may creep in.

The package, by concern: `paths`, `formats`, `state` (config, gear, power), `gitops`,
`catalog`, `sweeper`, `report` (status and progress), `browse` (listing and search),
`clips`, `labels` (the human-label overlay), `voices` (the voice pass), `review`,
`speakers` (the voice library), `api`. DiariZen itself runs as `workers/diarize.py` under its
own Python ([SPEAKERS.md](docs/SPEAKERS.md#voice-groups)).

Every read command (`status`, `progress`, `recent`, `absent`, `duplicates`, `log`,
`recordings`, `search`, `transcript`, `gear`) takes `--json` and
prints the same data as its text form, as does every `review` action.

```sh
uv sync                  # .venv with the dev tools and both extras' dependencies
./check                  # the one gate, Python and web; what it runs is in its header
cp hooks/pre-commit "$(git rev-parse --git-common-dir)/hooks/pre-commit"   # once per clone
```

- pytest collects `tests/` only; `experiments/` needs `sherpa_onnx` models and is not a suite.
- Coverage also measures python subprocesses (`patch = ["subprocess"]`). Two floors, both
  ratchets (raised as coverage rises, never lowered): `fail_under` in `pyproject.toml` over
  the whole tree, and `LIBRARY_FLOOR` in `./check` over the `steno/` library alone, so the
  CLI and tests cannot carry an untested library.
- The hook is shared by every retinue member and worktree, so it runs `./check` only when
  the staged paths touch `members/steno/` and that worktree has `check`; otherwise it exits 0.
  It checks the working tree, not the index. `tests/conftest.py` strips git's hook env
  (`GIT_DIR`, `GIT_INDEX_FILE`, …) — without it the suite's temp-repo git calls hit retinue.

## UI

`steno ui` serves a local web UI and its HTTP API on `127.0.0.1:8741` (`--port`,
`--no-open`), over the same library calls the CLI makes. It needs the `ui` extra (and
`speakers` for Review to enrol voiceprints), plus a built front end:

```sh
uv sync --extra ui --extra speakers
npm --prefix web ci && npm --prefix web run build   # -> web/dist
uv run python steno.py ui
```

The API is at `/api/*` (OpenAPI at `/docs`); the built front end in `web/dist` is served
at `/` — without a build `steno ui` says so and serves the API alone. Any web page can
make a browser send requests to localhost, so writes (anything but GET/HEAD) must come
from steno's own page (`Sec-Fetch-Site: same-origin`, or an `Origin` equal to the
server's) and carry `X-Steno: 1`, which `web/src/api.ts` adds; `/api/clip` also refuses a
cross-site fetch. Otherwise 403 `cross-site`. Non-browser clients (no `Origin`, no
`Sec-Fetch-Site`) need only the header.

The front end is `web/`: React 19, TypeScript (strict) and Vite, on npm with a committed
lockfile.

```sh
npm --prefix web run dev     # hot reload on :5173, /api proxied to a running `steno ui`
npm --prefix web run api     # regenerate src/api.gen.ts after changing an API model
```

`src/api.gen.ts` is generated from `create_app()`'s OpenAPI document in-process (no
server), and `./check` fails if the committed copy is stale. `./check` also runs `tsc`,
eslint, the `node --test` unit tests, the build, and `web/tests/browser.ts`: headless
Chrome (the installed one, via puppeteer-core) against the real API over a throwaway
catalog built by `tests/ui_fixture.py`, asserting the Status screen's numbers equal the
API's and that one stage's gear round-trips to `.steno.gears` without touching the others.

The Status screen shows this machine live (polled every 5 s while the tab is visible):
done and queued, the file being transcribed and the next few, each stage's gear (set one at a time: there is no all-stages switch), sync, and power (a
laptop's battery and whether it is charging; "always plugged in" for a machine with no
battery). The time-left estimate is queued x the median of the sweep's own last
20 transcription timings (`pace` in `steno status --json`), and there is no estimate
until the sweep has timed two. Other machines show their last published progress and
when it was published (the commit date of their `progress/` file).

Each route declares the CLI command it mirrors (`x-cli`). `ui-gaps.txt` lists the CLI
commands **no screen calls yet** — derived from the `/api` paths `web/src` names, so a
route with no screen still counts as a gap — and `cli-only.txt` those that never should,
with the reason. `tests/test_api.py` fails if either list disagrees with the code, or if
`ui-gaps.txt` outgrows the baseline pinned in its header; `./check` prints it.

Audio (`GET /api/clip`, `steno clip REC START END [--track mix|remote|mic] [-o FILE]`) is
16 kHz mono WAV cut by ffmpeg where the media lives. A record under another machine's
`records/<machine>/` is cut there over `ssh`, streamed to stdout, nothing written remotely;
this machine's config names the ssh host and its shell per machine: `"media_hosts":
{"my-pc": {"host": "my-pc", "shell": "cmd"}}`. The shell (`cmd` for Windows
OpenSSH, `posix` for a Mac or Linux sshd) decides the quoting, never the path's shape; a
bare string (`"my-pc": "my-pc"`, the old form) means `cmd`, and a `cmd` peer
refuses any path that is not a drive letter's, so a Mac peer must say `posix`. Clips cache in `~/.cache/steno/clips/` (`STENO_CLIP_CACHE`), 500 MB, least
recently used evicted. Failures carry a `reason` the UI shows: `peer-unreachable`,
`no-peer-host`, `ffmpeg-missing` (503), `media-absent`, `no-such-record` (404), `past-end`
(422: nothing there to hear, and never cached).

Recordings, Search and Transcript (`/api/recordings`, `/api/search`, `/api/transcript`;
`steno recordings|search|transcript`) cover every machine's records. A recording's date is
read from its path (`2026-09-01 09-00-00.mkv`, `…/20220331/…`), the only date both machines
share; undated records list last and match no date filter. Search matches every word as a
word prefix within one line (segment), case- and accent-insensitively.

Both go through a derived SQLite FTS5 index (`steno/browse.py`), because at real scale
nothing simpler is fast enough: on 2026-09-25 the catalog was 7,290 records, 1.9 GB of JSON,
5.8 M segments, and a full parse took 19 s, `grep -rli` 24 s. The index lives outside both
repos in `~/.cache/steno/index/` (`STENO_INDEX_DIR`), one file per data repo, about 600 MB
at that scale, and is only ever a cache: every call refreshes it by stat (changed records
re-read, vanished ones dropped), so it can be deleted at any time. The first call builds it
(~40 s); after that a listing or a typical search takes ~230 ms, most of it the stat walk. A
query of only very common words (`the`) takes ~3 s. In the Transcript screen a click plays
that line's clip, and a clip that cannot be made shows its `reason` in words.

### Catalog, People, and a recording's actions

With these the UI does everything the CLI does (`ui-gaps.txt` is empty) bar
`cli-only.txt`'s eight. **Catalog** is housekeeping: files set aside after failing, each
retried alone or all at once (`steno retry [FILE...]`: a request the next sweep acts on,
since the sweep owns the ledger), files still being written, the `first` list, ignore
patterns and hashes, media gone, duplicates (a move not yet consolidated is marked), the
event log and the newest recordings here. **Review** names a recording's voices
([SPEAKERS.md](docs/SPEAKERS.md#review)). **People** is the voice library: each person's
voiceprints per machine, a rename everywhere (`people-rename`, with review's rule: a name
matching a known one ignoring case and punctuation becomes that spelling, a new name needs
"a new person"), and deferred enrolments (`review enrol-deferred`). Under each
**transcript**: download as txt/srt/vtt/tsv (`render`), group its voices (`voices`), ignore
the path, drop the transcript, and delete the media file — in a dialog that stays disabled until the file's
exact name is typed, and the API refuses without that name as `confirm`.

A recording's actions are for **this machine's records only**, as in the CLI, which can
only name local files: another machine's record shows them disabled with the reason
(`GET /api/actions`), and the API refuses with 409 `other-machine`. The voice pass and a
rename commit what they write, from the UI and the CLI alike, as the sweep does; a failed
commit puts every file back. While a job works on a recording, drop, delete and ignore of
that recording answer 409 `busy`. Delete takes only a media file under a watched
root, and on macOS moves it to the Trash.

The voice pass (DiariZen: minutes per recording) and deferred enrolment (it may reach the
other machine over ssh) run **as a job** on a thread: the route answers 202 at once and the
page polls `GET /api/job`. One job at a time (each loads a model and reads media flat out);
a restart forgets the job, not its commit. Everything else runs in the request; a rename reads every transcript
(as long as a `grep` over `records/`, ~24 s at 2026-09 scale) and says so while it works.

Status's "with media absent" counts this machine's records marked `media: absent` now (from
the browse index); it used to count the state file's list of paths the sweep had flipped,
which outlives records consolidation deleted (249 against 2, 2026-09-25).

## Using it from an agent

The `steno` skill teaches agents one rule: *under a watched root, ask steno; outside it, use `transcribe-media`.* It lives in ai-setup (`skills/steno/`), published but personal, with the PC's hostname and paths read from the home PC's machine note in basic-memory (section "For ai-setup's personal skills"). It was here, as `steno-transcripts`, from 2026-08-20 to 2026-12-09; why it moved back and was renamed: ai-setup's `docs/adr/2026-12-09-publish-the-retinue-and-sysone-skills-as-personal.md`.

## What's next

Nothing is half-built, and the backlog drains on its own. Open work, none of it started:

1. **Watch step 5's two checks** as the backlog drains — that a multi-day single sweep pass
   stays healthy, and that the PC stays usable while it works. `steno progress` and
   `steno log` are enough.
2. **Try review on a handful of recordings, then let the sweep group voices** (the
   `speaker-diarization` gear, and `"diarizen"` in each machine's config). It is off on the Mac
   and not set up on the PC ([SPEAKERS.md](docs/SPEAKERS.md#voice-groups)).
3. **Check the suggestion rule** once review has confirmed enough voices: every review label
   keeps the suggestion it had as `prior`.
4. **Keep `ui-gaps.txt` empty**: a new CLI command gets a screen, or a reasoned line in
   `cli-only.txt`.
5. **Curate further if wanted.** `steno duplicates` and `steno absent` are the review surface.
   Verify any new ignore pattern with `is_ignored` **on the PC** — it calls `as_posix()`, which
   only rewrites backslashes on Windows, so a pattern tested on the Mac proves nothing.

Deliberately out of scope and staying there: summaries, client tagging, action-item extraction.
`steno merge` is a stub until a real case appears, and importing the 108 old `.transcript-*`
directories is unnecessary since the media all lives in `D:\media` anyway.

## Decisions settled since the design session

Recorded here so they are not reopened:

1. **The PC's repos live on `E:`** — records in `D:\steno-data` (bare `D:\steno-data.git`), code
   in the retinue clone at `D:\retinue` (bare `D:\retinue.git`). Not `C:`, and not `G:`/`I:` —
   *both of those are USB externals*, which Windows misreports as `DriveType=fixed`.
2. **Start fresh — no migration.** The 102 existing `.transcript-*` directories stay on disk
   untouched; steno re-transcribes from the media. Deleting them is a later, separate call.
3. **One commit per record.** Records are separate files, so the machines never conflict.
4. **Full Disk Access is granted to Python 3.14.6** on the Mac, and is pinned to that exact
   version — a Homebrew Python upgrade breaks the daemon until it is re-granted.

## Fixed 2026-08-08 — the Mac toolchain broke mid-rollout

Homebrew bumped `jpeg-xl` to 0.12.0 and ffmpeg 8.0.1 wanted the 0.11 dylib, so `ffmpeg` and
`ffprobe` both died on launch. steno reported it as **73 recordings with no audio stream** and
set them all aside. The recordings were fine.

Repaired with `brew upgrade ffmpeg` (8.0.1 → 8.1.2_1), then `steno retry`. `python@3.14` stayed
at 3.14.6, so the Full Disk Access grant survived. The PC was never affected — its ffmpeg is a
separate chocolatey install.

**The lesson outlived the outage** and is the one that matters for step 5:
[a broken toolchain is indistinguishable from hundreds of bad
recordings](docs/GOTCHAS.md#a-broken-toolchain-is-indistinguishable-from-hundreds-of-bad-recordings).

## Known follow-ups

- **The Mac daemon does not survive a reboot unattended.** It is a per-user LaunchAgent, so it
  resumes at *login*, not at boot. The PC's tasks now run as `S4U`, which needs nobody logged
  on, so they resume at boot. Both have come back after real reboots (Joseph, 2026-09-26).
- **The two transport wrappers are not in the repo.** `D:\up.cmd` and `D:\rp.cmd` exist only on
  the PC's disk, so a rebuild loses them. They are reproducible from `GOTCHAS.md`.
- **`transcribe-media` on the PC is a hand-copied directory** at
  `%USERPROFILE%\transcribe-media\`, and **that is now a decision, not an oversight** —
  cloning `ai-setup` onto the PC was judged too heavy. Re-`scp` `transcribe.py` when it changes;
  see [ROLLOUT step 4](docs/ROLLOUT.md#settled--the-pc-keeps-a-hand-synced-transcribe-media).
- Granting Full Disk Access to a Python interpreter is broad. The narrower alternative is to
  stop invoking `transcribe-media` through a `~/Desktop` symlink, which is what forced the
  grant in the first place.

## Read in this order

| Document | What it answers |
|---|---|
| [`docs/DESIGN.md`](docs/DESIGN.md) | What to build — record schema, repo layout, daemon behaviour, commands |
| [`docs/ENVIRONMENT.md`](docs/ENVIRONMENT.md) | What is true about the two machines, verified by probing them |
| [`docs/GOTCHAS.md`](docs/GOTCHAS.md) | Traps that already cost time, each with the evidence |
| [`docs/ROLLOUT.md`](docs/ROLLOUT.md) | What to do, in what order |
| [`docs/SPEAKERS.md`](docs/SPEAKERS.md) | Who said what: the evidence, the pass, review sessions |

`docs/DESIGN.md` records the *decisions*. `docs/GOTCHAS.md` records the *reasons* — read it
before contradicting a decision, because most of them were reversed at least once during
design and the second answer is usually load-bearing.

These documents are the canonical record. basic-memory `projects/steno/` holds the same
material with the raw measurements attached; consult it when you need the number behind a
decision, but treat these files as the source of truth.

## The one-paragraph version

Every recording gets one JSON file in a git repo. The JSON holds the transcript, in
Whisper's shape whichever engine ran, trimmed to what matters, plus catalog fields. A sweep runs every minute on each machine,
finds new media in configured directories, waits for the recorder to finish writing, and
transcribes. The repo syncs over Tailscale SSH with a bare repo on the Windows PC as the
nominal source of truth. `.txt`, `.srt`, `.vtt` and `.tsv` are generated on demand and never
stored.

## Scale

The corpus is **~4,500 videos / ~4.5 TB** across both machines — not the ~109 the MacBook
suggests. See [`docs/ENVIRONMENT.md`](docs/ENVIRONMENT.md#corpus). At five minutes of GPU per
recording that is roughly two weeks of continuous transcription, so the backlog governor is
a first-class concern rather than a refinement.
