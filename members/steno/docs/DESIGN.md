# steno — design

Every decision below was argued through and several were reversed. Where a decision looks
odd, [`GOTCHAS.md`](GOTCHAS.md) has the evidence that produced it.

## Scope

steno transcribes and catalogues. It does **not** summarise, tag, extract action items, or
classify by client. Those are a wanted future stage and must stay a separate command so a bad
run can never endanger a transcript.

## The record

One JSON file per recording.

```jsonc
{
  "text": "full transcript as one string",
  "language": "en",
  "segments": [
    {
      "start": 1.54,
      "end": 7.32,
      "text": " Do it the right way.",
      "words": [[" Do", 1.54, 1.94], [" it", 1.94, 2.06]],  // optional
      "voice_group": "V1"                                     // optional, see below
    }
  ],
  "voice_groups": {"V1": {"segments": 40, "seconds": 312.5, "clips": [3, 17, 52, 80, 141],
                          "suggestion": {"name": "Doe, Jane", "score": 0.81, "margin": 0.22}}},
  "voice_pass": {"method": "diarizen-wavlm-large-s80-md-v2 vbx", "at": "…", "groups": 6},

  "capture": {"remote": "silent", "video": "black", "checked": "2026-09-24T13:05:10-05:00",
              "remote_silent": 1.0, "video_black": 1.0},   // optional, see below

  "sha256": "…",
  "media": "present",              // present | absent | unfinalized
  "engine": "parakeet-mlx",        // or parakeet, mlx_whisper, whisper.cpp
  "model": "parakeet-tdt-0.6b-v3"   // or whisper-large-v3-turbo
}
```

`capture` says whether the call-audio track and the screen video carried anything,
measured by the sweep when it transcribes (`steno capture <media>` measures any file). The
user turns OBS's screen and system-audio sources off deliberately (on battery, in person,
solo work), so silent or black is normal and informational, never an error. `remote` is the
call-audio (Output) track: `silent` when it is silent, in stretches of a minute or more, for
at least half the recording, `partial` when less but it ends silent, `ok`, or
`absent-track`; `video` is `black`, `partial`, `ok` or `none` likewise. The fractions say
how much. The UI badges them "no call audio", "call audio part-time", "no screen", "screen
part-time". Absent from records made before it existed, and when the check failed.

### Speakers: voice groups, and the names people give

The voice pass ([SPEAKERS.md](SPEAKERS.md#voice-groups)) adds optional fields that are never rendered:
- `segment.voice_group`: `V1`…, a voice within this recording;
- `segment.voice_alone`: review this line by itself;
- top-level `voice_groups`: per group, `segments`, `seconds`, the review `clips` and an optional library `suggestion`;
- `voice_pass`.

A record without them is valid and renders byte-identically.

**Only a person names a speaker.** A name is `{"name", "source": "human", "score": null}`, kept in the deciding machine's overlay, not in the record (see [Identity](#identity)), and joined on by every reader, which renders it `[Name]`. Instead of a name it may carry `verdict`, with `name: null`, which never enrols:
- `several`: several people, or can't tell. It renders `[several people] `.
- `reject`: not a person. It renders `[not a person] `.
- `unknown`: a person nobody could name. It renders `[unknown person] `, and review stops asking.

A review label also keeps `prior` (the library's suggestion for the line's voice, for measuring precision) and `via: "group"` when a voice's name labelled it without the reviewer hearing that line; formats ignore both. The voice pass never touches a name, and `people-rename` (itself a human act) renames one everywhere.

### Fields dropped from Whisper's output

`tokens`, `seek`, `temperature`, `avg_logprob`, `compression_ratio`, `no_speech_prob`, and
per-word `probability`. This lands at **288 KB/file, 38%** of what Whisper writes.

The confidence fields were kept in an earlier draft as hallucination insurance and then
dropped on evidence — see [`GOTCHAS.md`](GOTCHAS.md#confidence-fields-carry-no-signal).

### `words` is optional

At both the segment and the file level. In the existing archive, 30 transcripts have words
everywhere, 47 have scattered gaps, and 16 have none at all. Both gaps and total absence are
normal. **Do not treat a missing `words` array as an error.**

### `segment.text` is kept despite being redundant

It is byte-identical to `concat(words)` in 9,003 of 9,003 segments tested. It is kept anyway:
dropping it saves 13.4% (~4 MB across the archive) and forces every reader, forever, to
branch on whether words are present. For the 16 word-less transcripts it is the only text
there is.

### Derived formats are never stored

`.txt`, `.srt`, `.vtt`, `.tsv` regenerate from the record **byte-identically** — verified by
diffing against Whisper's own output. That holds for a record with no speaker labels; a
labelled segment (from the pass or a human, via the overlay) gains a `[Name]` / `[Name?]`
prefix, so its formats differ from Whisper's by exactly those prefixes. Two formatting rules are easy to get wrong and were:

- **WebVTT omits the hour field** when the timestamp is under one hour (`00:01.540`, not
  `00:00:01.540`).
- **TSV rounds milliseconds**, it does not truncate. `round(s * 1000)`, not `int(s * 1000)`.

## Repo layout

```
code repo:
  steno.py                          the CLI and the daemon entry point
  steno/                            the library the CLI calls; stdlib on the daemon's path
  steno/speakers.py                   the voice library and audio/voiceprint helpers (the `speakers` extra, lazy)
  steno/voices.py                     the voice pass: DiariZen groups and library suggestions
  workers/diarize.py                  DiariZen itself, run under its own Python
  steno/api/                          `steno ui`'s HTTP API (the `ui` extra)
  web/                              the UI's front end (React, built to web/dist)
  config/<machine-id>.json          one per machine
  daemon/                           launchd plist + Task Scheduler XML
  ui-gaps.txt, cli-only.txt         CLI commands no screen reaches yet / ever (README#ui)
  .stenoignore, .stenoignore-sha    legacy ignore patterns and hashes: read, never written
  .steno.gears                      each stage's gear (.steno.turbo before it); gitignored, so per machine

data repo (STENO_DATA; the code dir when unset):
  records/<machine-id>/<mirrored absolute path>.json
  hashes/<machine-id>.json          sha256 -> records, derived
  labels/<machine-id>.json          human speaker decisions and renames (Identity)
  profiles/<slug>/<machine-id>.json voiceprints, one file per person per machine
  progress/<machine-id>.json
  .stenoignore, .stenoignore-sha    ignore patterns and hashes, both machines append
```

### Ignoring

`steno ignore` / `ignore-sha` (and the UI's Ignore) append to `.stenoignore` /
`.stenoignore-sha` in the **data repo** and commit there, so both machines share and sync
them like any record. They used to live in the code dir, where a commit to the data repo
could not reach them: every ignore failed half-applied once the two were split. The code
dir's files are still read, with the data repo's, and never written, so the patterns
already in them keep working as they are; there is nothing to migrate.

### The mirrored path is encoded, not raw

A raw absolute path cannot be used as a filename on both machines. A drive letter becomes a
plain directory and the colon disappears entirely:

```
D:\media\clip.mkv              ->  records/a-desktop/D/media/clip.mkv.json
/home/j/Movies/clip.mkv     ->  records/a-laptop/home/j/Movies/clip.mkv.json
```

Characters Windows forbids but macOS allows — `< > : " | ? *`, control characters, and
trailing dots or spaces — are percent-encoded, with `%` itself encoded to keep that
reversible. This is not hypothetical: `~/Movies` holds YouTube downloads whose titles carry
`?` and `"` freely, and a record minted on the Mac must be checkout-able on the PC or step 3's
sync breaks. `.` and `..` components are dropped so a path cannot escape `records/`.

See [`GOTCHAS.md`](GOTCHAS.md#a-colon-in-a-windows-filename-becomes-a-hidden-data-stream) —
Windows does not reject the colon, which is what makes it dangerous.

One config **per machine**, not one shared file with sections — the two machines never
merge-conflict on each other's settings. Each holds watched roots, ignore patterns, and the
path to `transcribe-media`.

### Why git and not SQLite

Both machines write. A SQLite file is binary, so concurrent edits either conflict
irresolvably or silently clobber. Git already solves multi-writer reconciliation, gives
history, and works over the SSH transport that already exists.

SQLite does appear, but only as a **derived cache**: search and the recordings listing go
through an FTS5 index outside both repos (`steno/browse.py`), refreshed by stat on every
call and safe to delete. `grep` was enough at 13 ms over the first archive; at 7,290
records and 5.8 M segments a full parse took 19 s and `grep -rli` 24 s, against ~230 ms
for a warm indexed search. The numbers and the index's behaviour are in the
[README](../README.md#ui); the records stay the only source.

### One JSON per recording, not a markdown + JSON pair

Measured before building: a combined repo and a split (markdown + JSON) repo after 21
metadata-only commits were **220K vs 220K, identical** — git's delta compression makes the
split buy nothing, and a pair is two files to keep consistent.

## Identity

**`sha256` of the full file**, computed once at discovery. Measured at 3.36 s for a 1.3 GB
file. The sweep never re-hashes — it detects "have I seen this?" from path + size + mtime,
which is free.

A partial hash (first 8 MB + last 8 MB + size) benchmarks 40x faster at 0.056 s and is the
escape hatch if full hashing becomes painful at 4 TB scale.

**One record per file, and where it lives is its own path.** There is deliberately no
`locations` field: `records/<machine>/<mirrored media path>.json` already says which machine and
which path, and duplicating that inside the JSON bought nothing steno reads while giving a
second machine's path somewhere to go stale.

**Identical content is adopted, never re-transcribed.** A machine that finds a file whose
`sha256` is already known copies that transcript into **its own** record instead of spending
GPU reproducing it. Each machine still writes only its own path, so the disjoint-namespace
invariant holds — appending to another machine's record would let both edit one file, and
because a record is a single 300 KB line a git conflict lands *inside* the JSON and destroys it
([measured](GOTCHAS.md#cross-machine-dedup-would-make-records-unmergeable--do-not-build-it-as-written)).

The lookup is served by `hashes/<machine>.json` — one small index per machine, everyone reads
all of them — because scanning 9,000 records for a hash means parsing gigabytes per sweep. A
hash maps to a **list** of records, since the same content legitimately sits at several paths.
`steno reindex` rebuilds it.

**A move consolidates to one record.** If one of my records is `absent` *and* a byte-identical
transcript is confirmed `present` in a record that exists on disk right now, I delete **my own**
record. So moving a recording to `D:\media` on a USB drive costs one hash and ends with a single
record, on the machine that actually has the file.

The safety rule is the whole design: **deletion requires positive proof, never mere absence.**
Absence is ambiguous — an unplugged drive, a renamed folder — which is why a pruning sweep would
have destroyed 103 records. Lose every copy and nothing is deleted at all; the transcripts stay
`absent` forever. A machine only ever deletes inside its own directory, so this cannot conflict,
and git history keeps every deleted record regardless.

A genuine *copy* — the same file present in two places at once — keeps both records. Two files
exist; both paths should be answerable.

### Each machine writes only its own files — human decisions included

Every committed file has exactly one writer, named in its path: `records/<machine>/…`,
`hashes/<machine>.json`, `progress/<machine>.json`, `labels/<machine>.json`,
`profiles/<slug>/<machine>.json`. Two machines never edit one file, so sync never meets a
conflict — and a conflict inside a one-line JSON record wedges sync on both machines every
cycle. A machine deletes only its own files too, `drop` included.

A record from the peer is untrusted input: its name is a path. A record name decodes to a
media path only if it encodes back to exactly that name (no `%2F` or `%2E%2E` smuggled into
a component), and the UI's delete acts only on a media file under a watched root.

**Human decisions go to an overlay, `labels/<machine>.json`** — always, whoever owns the
record. The user reviews the PC's meetings from the Mac; with one rule for every record there
is no second code path for "mine", and a review commit touches only the reviewer's overlay
and profile files. The overlay holds `labels` keyed `<record rel>#<segment index>`, each with
a `guard` (start, end, a hash of the text) and the `human` speaker, and `aliases` (`old →
new` from `people-rename`), each stamped `at`.

One file per machine rather than one per record: a machine is its only writer either way,
but readers load two small files once instead of probing a file per record, and the
Recordings list reads the whole catalog. Written sorted, one key per line, so a decision is a few-line diff.

**Readers join it** (`labels.read_record`): for each segment the newest decision on any
machine whose guard still matches replaces the label (a re-transcribed segment no longer
matches, so the decision lapses rather than land on other words), then the renames apply
to every name. Rendering, the Transcript screen and review all read joined records. The
voice pass reads the record as stored, never moves a label into it, and re-reads it just
before writing, refusing to write if anything but its own fields changed meanwhile. Nothing
is ever removed from another machine's overlay.

**Decisions follow a moved recording.** Overlay keys name a record, and a move makes a new
record and deletes the old one. Two halves, each within its writer's own files: adoption
joins every machine's overlay into the transcript it copies, so the new record (the adopter's
own) carries the decisions made so far as labels of its own; and consolidation re-keys *this*
machine's overlay entries from the deleted record to its twin, in the same commit, which
catches decisions made between the adopt and the consolidate. Another machine's entries on
the deleted record after the adopt stay keyed to it and stop showing — the one gap, left
because closing it means writing a file that machine owns.

**Voice profiles** are `profiles/<slug>/<machine>.json` — each machine enrols into its own
file for a person — and `load_profiles` unions them, once per voiceprint span. Renaming moves this machine's file under the
new name with the old kept as an alias; another machine's file for the old name folds into
it on load.

## The daemon

Runs on **both** machines.

- **Sweep every minute.** Queue with **concurrency 1**. How hard each stage runs, and whether it runs at all, is its gear (below).
- **Ready gate: `ffprobe` returns a numeric duration.** Do not use size-stability; see
  [`GOTCHAS.md`](GOTCHAS.md#size-stability-does-not-mean-a-recording-finished).
- **Crash hatch:** no duration *and* no growth for 30 minutes → mark `unfinalized` and
  transcribe anyway. This never delays a healthy file, which becomes eligible seconds after
  the recorder finalises it.
- **Gears: every stage is off, normal or turbo, on each machine.** The stages are `transcribe` (the sweep), `embed-transcript` (`steno embed`: recall's search by meaning), `embed-frames` (`steno embed frames`: what was on screen) and `speaker-diarization` (the speaker pass, `steno voices` once the sweep starts it). `off`: the daemon never starts it, though the command by hand still runs; a frames backfill, which runs for hours, checks its gear between recordings and stops. `normal`: paused on battery, low priority. `turbo`: on battery too, at normal priority. `steno gear` shows them, `steno gear <stage> <gear>` sets one, and `steno status` and the UI show each. There is no all-stages switch, on purpose: one slip must not reset every stage.
  - They live in the gitignored `.steno.gears`, because a laptop on battery and an always-plugged-in desktop want different ones. `.steno.turbo`, the single gear it replaced, reads as `transcribe` and `speaker-diarization` in turbo until the first `steno gear` folds it in and deletes it.
  - The sweep asks before every file, so a change reaches a running sweep within one file. Config still decides whether a stage can run on a machine at all (`"recall"`, `"diarizen"`).
  - Low priority is per stage, not per sweep: `os.nice` cannot be undone, and a later stage may be in turbo. So normal lowers the transcription subprocess, and the voice pass, which runs last, lowers the process itself (DiariZen's subprocess inherits it).
- **A vanished file never deletes its record.** Set `media: absent` and keep it. A pruning
  sweep would have destroyed 103 records on its first run. It flips back to `present` if the
  file returns.
- **Never an unbounded transcription.** `transcribe_timeout_seconds` (default 2 h) bounds every
  call. The scheduler will not start a second sweep while one is running — that *is* the
  concurrency-1 rule — so one wedged call stops the daemon permanently rather than for one
  cycle. Learned the hard way; see
  [`GOTCHAS.md`](GOTCHAS.md#a-launchd-agent-blocks-forever-in-open-on-a-protected-folder).
- **A file that always fails is set aside after 3 attempts.** Steno's only memory of "handled"
  is whether a record exists, and a failure writes none — so without this, a recording with no
  audio track is retried every 60 seconds forever. `steno status` lists what was set aside and
  why; `steno retry` requeues.

### Concurrency 1 is the scheduler's, not steno's — so never hand-run a sweep

**There is no lock file, and deliberately so.** Nothing in steno checks whether another copy is
running; `.steno-state.json` is scratch, not a mutex. The single-writer guarantee comes entirely
from the two schedulers, each of which declines to start a second copy of a job it already has
running:

| | mechanism | policy |
|---|---|---|
| PC | Task Scheduler, `steno-sweep` | `MultipleInstances: IgnoreNew`, `ExecutionTimeLimit: PT0S` |
| Mac | launchd, `com.steno.sweep` | `StartInterval 60`; launchd will not relaunch a running job |

**That guarantee only covers instances the scheduler itself started.** A sweep launched by hand —
over SSH, from a terminal, by an agent — is invisible to it, so the next trigger starts a second
one alongside yours. Three things then go wrong, worst last:

1. Two transcription processes compete for one GPU.
2. Both commit one record each per file into the same repo. They collide on `index.lock`, and
   `commit()` **raises** — so a sweep dies *after* spending the GPU time, and can leave the repo
   mid-merge, which stops the daemon entirely.
3. Both load and save `.steno-state.json` with no locking, so one process's failure ledger and
   pending-file state silently overwrite the other's.

**A lock file was considered and rejected.** It manages the collision instead of avoiding it, and
its own failure mode is worse than the race: a process killed mid-sweep leaves a stale lock, the
daemon then refuses to run forever, and nothing says so. A race is loud; a stale lock is silent,
and this project has been bitten by quiet-wrong displays before. If a guard is ever wanted, ask
the scheduler — it owns the truth and cannot go stale (`Get-ScheduledTask` / `launchctl print`).

**To make a sweep happen sooner, drive the scheduler rather than python.** Both commands are
no-ops when a sweep is already running, which is exactly the property that makes them safe:

```powershell
Start-ScheduledTask -TaskName steno-sweep          # PC
```
```sh
launchctl kickstart gui/$(id -u)/com.steno.sweep   # Mac  (no -k: that would kill a running sweep)
```

**If you must run one by hand, take the daemon offline first** — `Stop-ScheduledTask` /
`launchctl bootout` — and remember to put it back, because nothing will tell you that
transcription stopped.

### One sweep drains the whole backlog, so code changes need a restart

`sweep()` loops over everything `discover()` yields; `--limit` is the only cap and it is unset in
both schedulers. On a large backlog a single invocation runs for **days** — the PC's ran from
05:58 to 22:00 in one go. Two consequences:

- The hourly/60-second trigger is how a sweep *starts*, not how often work is reconsidered. While
  one is running, every later trigger is ignored.
- **Editing `steno.py`, the `steno/` package or a config does not affect a running sweep.** Python has already loaded
  the module and `discover()` has already been called. Changing the order, the language, or the
  roots takes effect only on the next sweep, which may be days away — stop and restart the
  scheduled job to pick it up.

### Commit cadence: one commit per record

Records are separate files, so the two machines never contend on the same one and git
reconciles them without conflict. ~4,500 commits across the corpus is a non-issue for git and
keeps history legible — you can see exactly when each recording entered the catalog.

### Machine-local state

`.steno-state.json` at the repo root, **gitignored**. Holds the crash-hatch bookkeeping
(pending files and when they last grew), the set of records currently marked absent, the
failure counts, the file in hand, recent transcription timings (`status`'s pace), and
the last sweep time. It is scratch — deleting it costs nothing but a re-scan.

The rest of this machine's state, none of it committed:

| | where | what losing it costs |
|---|---|---|
| gears | `.steno.gears` (gitignored) | nothing: every stage normal until `steno gear` |
| `retry`, `first` | `.steno.retry`, `.steno.priority` (gitignored) | the pending request |
| review session | `~/.steno/review/session.json` (`STENO_REVIEW_DIR`) | uncommitted review decisions |
| failure logs | `~/.steno/failures/<stem>/` (`STENO_FAILURE_DIR`) | the engine log a FAILED line cites |
| search index | `~/.cache/steno/index/` (`STENO_INDEX_DIR`) | a ~40 s rebuild |
| clip cache | `~/.cache/steno/clips/` (`STENO_CLIP_CACHE`), 500 MB LRU | re-cutting clips |

The review session sits outside the data repo on purpose: an uncommitted review must not
look like a dirty tree to the sweep.

## Commands

`steno <command> --help` is the reference; this is the map. Every read command takes
`--json`, printing the same data as its text form.

| Command | Effect |
|---|---|
| `sweep [--limit N]` | One pass: find new media, transcribe, record, commit. What the daemon runs |
| `status` | Queue depth and head, the file in hand, pace, failures, each stage's gear, power, sync, last sweep |
| `progress` | How much is left, on **both** machines — this one live, the other as published |
| `gear [STAGE GEAR]` | Each stage's gear on this machine, or set one ([The daemon](#the-daemon)) |
| `first [FILE...] [--clear]` | Take these recordings before anything else next sweep (`--json`: the list after) |
| `retry [FILE...]` | Requeue files set aside after repeated failure: these, or all |
| `render <media-or-record> --format` | Regenerate `txt`/`srt`/`vtt`/`tsv` on demand; nothing derived is stored |
| `recent [-n N]` | Newest recordings, ordered by when they were **made** |
| `recordings` | Every machine's records, filtered by machine, date, status |
| `search <words>` | Full-text search over every machine's transcripts |
| `transcript <record>` | One recording's lines: times, text, speaker |
| `clip <record> START END` | A line's audio as WAV, cut wherever the media lives |
| `log [-n N]` | Catalog events from **both** machines, newest first |
| `absent` | Transcripts whose media is gone everywhere |
| `duplicates` | Content held by more than one record, flagging unconsolidated moves |
| `drop <record>` | Remove this machine's record; next sweep reprocesses the file |
| `delete <file>` | Delete the media file (confirmation required); on macOS it goes to the Trash |
| `ignore <path>` | Append to the ignore file — the one you will actually use. macOS's `._*` AppleDouble files are always ignored |
| `ignore-sha <hash>` | Ignore specific content wherever it appears |
| `sync` | Reconcile with the other machine. The PC runs this on a timer, for both |
| `reindex` | Rebuild this machine's `sha256` index from its own records |
| `voices <media> [--force] [--regroup]` | Group a recording's voices with DiariZen; names no one ([SPEAKERS.md](SPEAKERS.md#voice-groups)) |
| `review <action>` | Name a recording's voices, committed as one change: `start <record>`, `status`, `confirm`, `rename`, `several`, `reject`, `undo`, `names`, `commit`, `discard`, `enrol-deferred` ([SPEAKERS.md](SPEAKERS.md#review)) |
| `people-rename OLD NEW` | Rename a person everywhere: labels and the voice library ([SPEAKERS.md](SPEAKERS.md#the-voice-library)) |
| `ui [--port N] [--no-open]` | Serve the web UI and its API on 127.0.0.1 ([README](../README.md#ui)) |
| `merge <a> <b>` | Fold two records that are the same recording (a stub) |
| `install` | Place the right daemon definition for this platform |

`log`, `absent` and `duplicates` are the review surface — "is everything in a good state?".
There is no logging subsystem: every catalog change is a git commit and the repo is shared, so
git history *is* the reconciliation log for both machines, and `log` only filters and formats
it. Each machine commits under its own machine id so the history is self-attributing.

`ignore` is path-based because ignoring by hash requires reading the whole file first, and
because you need to express "anything that ever lands in `trimmed/`".

### The agent-facing surface

Agents start from **the recording**, not the record, so `render` accepts either — media → record
is `record_path()`, a pure function. `recent` answers *"the meeting I just had"*, ordered by
when the recording was made rather than when steno reached it, because a backlog transcribes in
directory order.

`render` exits with a code an agent can branch on without parsing prose:

| Code | Meaning |
|---|---|
| `0` | transcript on stdout |
| `3` | watched, not transcribed yet — waiting will help |
| `4` | outside every root, or ignored — steno will *never* do it |
| `5` | set aside after `MAX_ATTEMPTS` — waiting will not help |

The distinction between 3 and 4 is the load-bearing one: on 3 an agent must **not** fall back to
`transcribe-media`, because that duplicates work steno is about to do. On 4 it should.

The rule itself lives in ai-setup's `steno` skill and **not** in
`transcribe-media` — which stays a standalone tool for work that must never enter the catalog.

`merge` only matters when hash matching cannot work — for example a record created before its
file was reachable. It can be deferred until a case actually appears.

## Transcription

One Python implementation. **The first installed of `parakeet-mlx` > `mlx_whisper` >
`parakeet` (onnx-asr) > `whisper.cpp`** — capability detection at runtime, not a hardcoded
platform switch. Each machine runs Parakeet v3 (`parakeet-tdt-0.6b-v3`) with Whisper
large-v3-turbo as its fallback, so both machines use the same weights either way.

**Parakeet over Whisper since 2026-09-26:** ~30% lower WER on the AMI meeting benchmark (11.4 vs
16.1), and it is trained to stay silent over non-speech, where Whisper loops. Its known
weakness is occasionally dropping short asides. Parakeet's raw output is kept as
`<stem>.parakeet.json` and the Whisper-shaped json steno reads is derived from it, so the
record schema did not change. Records made with Whisper are not re-transcribed.

`transcribe-media` keeps its name and CLI and stays usable ad-hoc for work that must never
enter the catalog. steno calls it rather than reimplementing it.

**These behaviours are the reason the skill is valuable and must survive the port:**

- **Mix every audio track**, not ffmpeg's default pick. Screen recorders split mic / system /
  room across tracks, and any one may be silent or the only one with voices. Confirmed: real
  OBS recordings in this archive carry three audio tracks.
- **Normalise loudness to −16 LUFS** (`LRA=11`, `TP=-1.5`). Far-field room audio lands near
  −36 dB and Whisper hallucinates repetition loops on speech that quiet.
- **`--condition-on-previous-text False`** — feeding Whisper's own output back as the next
  window's prompt is what sustains a loop once it starts.
- **Fail on stuck repetition** (50+ identical lines). A looped transcript looks healthy by
  every structural measure; only the words differ.

## Sync

Bare repo on the PC (`D:\steno-data.git`). Full clones both sides, over the tailnet.

**The PC drives, the Mac moves the data.** The PC's `steno-sync` task (every 5 min) settles its
own clone against the bare repo — a local filesystem path, not a network operation — then SSHes
to the Mac and runs the `sync_peer` command, which is `steno sync` on the Mac. That pulls from
and pushes to the PC's bare repo, and the PC pulls once more so a cycle converges. The Mac
schedules nothing; an unreachable Mac is logged and caught up next cycle. The PC→Mac hop is the
Mac's own `sshd`, not Tailscale SSH — see
[`ENVIRONMENT.md`](ENVIRONMENT.md#ssh-is-symmetric-as-of-2026-08-08).

The transport requires per-remote wrappers — see
[`GOTCHAS.md`](GOTCHAS.md#git-over-ssh-to-windows-fails-on-every-url-form) for the working
configuration and why nothing simpler works.

## Accepted limitations

- Watching whole directories indexes junk. `ignore` is the remedy; curating the directories
  is a human job.
- If OBS auto-remux to MP4 is ever enabled, one recording produces two records (the `.mkv`
  and the `.mp4`). Not enabled today.
- Trim and cut outputs stay out of watched directories by human process, which retires the
  problem of a content hash changing when a file is edited.
- Whisper is non-deterministic. Re-transcribing replaces a transcript rather than reproducing
  it.
