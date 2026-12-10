# steno — rollout

Ordered. Each step has a check that must pass before the next one depends on it.

Read [`DESIGN.md`](DESIGN.md) and [`GOTCHAS.md`](GOTCHAS.md) first. Most of the traps below
have already been hit once.

---

## Step 0 — repo, schema, CLI skeleton

Create the repo at `~/steno/` (these docs already live there), plus: *(Since moved: the code is
`~/retinue/members/steno`, the records a separate repo at `~/steno-data`.)*

- `config/a-laptop.json` — watched roots, ignore patterns, `transcribe-media` path
- `records/` — empty
- `daemon/` — empty for now
- The `steno` CLI with subcommands stubbed: `status`, `ignore`, `drop`, `delete`, `merge`,
  `install`

Also write the derived-format generators (`txt`, `srt`, `vtt`, `tsv`) — they are small, they
are the proof the trimmed schema is lossless, and everything downstream reads better with
them present.

- [x] **Given** a trimmed record, **when** each of the four formats is generated, **then**
      each is byte-identical to Whisper's own output for the same recording.
      *(`tests/test_formats.py` — txt/srt/tsv/vtt all identical on the fixture below. Trimmed
      record is 290 KB vs Whisper's 774 KB = 37.4%, matching DESIGN's prediction.)*

Fixture available: `~/Movies/2026-07-13 08-46-38.transcript-turbo/` holds Whisper's original
`.json .srt .tsv .txt .vtt` for exactly this comparison. Mind the two formatting rules in
[`DESIGN.md`](DESIGN.md#derived-formats-are-never-stored).

## Step 1 — port `transcribe-media`

Rewrite `transcribe.sh` as Python with runtime engine selection: prefer `mlx_whisper`, fall
back to `whisper.cpp`. Keep the skill's name and CLI so existing callers do not break.

**Everything in [`DESIGN.md`](DESIGN.md#transcription) under "must survive the port" is
load-bearing** — multi-track mixing, −16 LUFS normalisation,
`--condition-on-previous-text False`, and the stuck-repetition failure. These are the reason
the skill works on real recordings.

- [x] **Given** the skill's existing test suite (`tests/run-tests.sh`), **when** it runs on
      macOS, **then** it passes. *(4/4 after the port, same 4/4 baseline before it.)*
- [x] **Given** the same suite, **when** it runs on the PC, **then** it passes. *(4/4 under Git
      Bash, `whisper.cpp` v1.9.2 on CUDA.)* The suite is now platform-portable: it synthesises
      its fixture with System.Speech instead of macOS `say`, and reads the output folder from
      the reported path rather than assuming the `turbo` model tag. Two Windows traps cost a
      run: `python3` is a Microsoft Store stub that exits non-zero rather than being absent, so
      the shim now probes each candidate; and setting `MSYS_NO_PATHCONV` **disables** Git Bash's
      POSIX→Windows path conversion, which native `ffmpeg` depends on. Leave it unset.
- [x] **Given** whisper.cpp output, **when** it is adapted, **then** it lands in Whisper's own
      segment/word schema and feeds the steno record. *(Added check — the suite only asserts on
      `.txt`, but what steno stores is the JSON. Verified end to end: PC transcription →
      adapter → `steno.trim()` → all four derived formats, with `concat(words)` byte-matching
      the segment text.)*
- [x] **Given** a recording with three audio tracks, **when** it is transcribed, **then** all
      three are mixed rather than ffmpeg's default pick. *(90 s of the real 3-track OBS
      recording `~/Movies/2026-08-06 10-00-11.mkv`; header reported "mixing 3 audio track(s)"
      and returned 194 words of real speech. The synthetic suite fixture only has 2 tracks,
      which is why this was checked against a real recording as well.)*

Both platforms are green, so step 2 may depend on this.

The port lives at `~/.claude/skills/transcribe-media/transcribe.py`; `transcribe.sh` is now a
shim so existing callers keep working. The `whisper.cpp` path includes an adapter that rewrites
its token-level JSON into Whisper's segment/word schema — whisper.cpp emits *subword tokens*,
not words, so the adapter merges tokens on the leading-space boundary and drops special tokens
like `[_BEG_]`.

The PC's copy of the skill is at `%USERPROFILE%\transcribe-media\` and is a **manual
copy, not a checkout** — step 4 should give it a real home so the two do not drift.

## Step 2 — sweep daemon on the Mac

`~/Movies` only. Everything else stays out of scope until this is trusted.

- [x] **Given** a file still being written by OBS, **when** a sweep runs, **then** it is
      skipped and not retried into a partial transcript.
- [x] **Given** a recording that has just finished, **when** the next sweep runs, **then** it
      is queued within about a minute.
- [x] **Given** a queued backlog, **when** it processes, **then** exactly one transcription
      runs at a time and the machine stays responsive. *(Structural: the sweep is a sequential
      loop, and both scheduler definitions refuse to start an overlapping run.)*
- [x] **Given** the machine on battery, **when** a sweep runs, **then** nothing is
      transcribed.
- [x] **Given** `.steno.turbo` exists, **when** a sweep runs, **then** the limits lift.
- [x] **Given** a record whose media file has been moved away, **when** a sweep runs,
      **then** the record survives with `media: absent`. *(And flips back to `present` if it
      returns.)*

That last one is the dangerous case. Verify it before pointing steno at anything that
matters.

13 checks green in `tests/test_sweep.py` (real repo, real ffprobe, real git; transcription
faked so the suite runs in seconds), plus a real end-to-end run with actual `mlx_whisper`:
record written, committed, `.srt` regenerated, media directory left clean, and a genuinely
audio-less file failing without stopping the sweep.

- [x] **Full Disk Access granted** (human step, done 2026-08-08). The entry added was
      `/opt/homebrew/Cellar/python@3.14/3.14.6/Frameworks/Python.framework/Versions/3.14/Resources/Python.app`
      — the executable image the kernel actually loads, **not** the `bin/python3.14` symlink the
      plist names, which is the obvious-looking choice that silently does not work. Finder hides
      `/opt`, so it was added by dragging from a `open -R` window rather than the file picker.

      **This grant is pinned to Python 3.14.6.** When Homebrew bumps Python the path changes and
      the daemon stops working. It will no longer hang — the transcription timeout turns it into
      a logged failure — but re-granting is the fix.

**Verified in production.** With the grant in place the daemon transcribed a real 51-minute
meeting unattended: 562 segments, 300 KB record, committed by itself. Measured throughput
**~6.7x realtime**, so the `~/Movies` backlog (76 files, 23.6 h of audio) is ~3.5 h of GPU and
about 7 MB of JSON. Extrapolated to the full 4,500-recording corpus that is still only ~1.3 GB,
which is why the bare repo fits comfortably on `E:`.

The agent is **loaded and running**. Off switch:
`launchctl unload ~/Library/LaunchAgents/com.steno.sweep.plist`

## Step 3 — sync

**Done and verified 2026-08-08.** Bare repo on the PC, wrappers per
[`GOTCHAS.md`](GOTCHAS.md#git-over-ssh-to-windows-fails-on-every-url-form). Remember
`git symbolic-ref HEAD refs/heads/main`.

**Decided — no questions outstanding for this step:**

- **Bare repo: `D:\steno.git`. Working clone: `D:\steno`.** Not `C:` (Joseph keeps it clear),
  and not one of the media drives — **those are USB externals**, which Windows reports as
  `DriveType=fixed`; only `BusType` gives it away (`bus=USB`). That leaves the internal NVMe
  SSDs; pick the one with the most headroom (`D:` in these docs).
- The two `.cmd` wrappers go somewhere stable on the PC — put them beside the bare repo in
  `D:\` rather than in a temp directory.

Concretely, the transport needs (all of this is in GOTCHAS, do not re-derive it):

```sh
git clone --upload-pack "D:/up.cmd" pc:D:/steno.git      # flag required on clone
git config remote.origin.uploadpack  "D:/up.cmd"             # fetch / pull
git config remote.origin.receivepack "D:/rp.cmd"             # push
```

**Watch for:** the Mac already has real records whose paths contain **spaces and apostrophes**
(`2025-03-17 11-58-16 GenAI at Casey's.mp4.json`). That is the first real test of the path
encoding, and quoting through `cmd.exe` is exactly where it will bite.

- [x] **Given** a record created on the Mac, **when** it is pushed, **then** a clone on the PC
      contains it. *(All three real records checked out on `D:\steno`, byte-identical by
      sha256 — including `2025-03-17 11-58-16 GenAI at Casey's.mp4.json`, the space-and-
      apostrophe case. The clone landed on `main`, so the `symbolic-ref` fix held.)*
- [x] **Given** a record created on the PC, **when** the Mac pulls, **then** the Mac contains
      it. *(PC-authored record round-tripped at an identical hash.)*
- [x] **Given** both machines creating records concurrently, **when** both sync, **then**
      neither loses work. *(Genuine divergence — the live Mac daemon committed a real record
      while the PC committed its own. The Mac's push was correctly **rejected**, `git pull`
      merged with no conflict, and both machines ended at the same HEAD with every record
      identical hash-for-hash. Separate files never contend, as DESIGN predicted.)*

**What is wired, exactly** (records have since moved to their own repo, `steno-data`, and the
code to the retinue monorepo):

```sh
# on the Mac, in ~/steno-data/.git/config
remote.origin.url         my-pc:D:/steno-data.git
remote.origin.uploadpack  D:/up.cmd
remote.origin.receivepack  D:/rp.cmd
```

`D:\up.cmd` and `D:\rp.cmd` are the quote-stripping wrappers; **they are not in the repo**, so
they will not survive a PC rebuild — recreate them from
[`GOTCHAS.md`](GOTCHAS.md#git-over-ssh-to-windows-fails-on-every-url-form). The PC's data
clone is `D:\steno-data`, which pushes to `D:\steno-data.git` over a plain local path and
therefore needs no wrapper. The PC's code is `D:\retinue\members\steno`, fast-forwarded from
`D:\retinue.git` every 15 minutes by the `retinue-pull` task.

**Sync is automated, and the PC drives both machines (2026-08-08).** `steno sync` runs as a
scheduled job **on the PC only**, every 5 minutes: reconcile its own clone with the bare repo,
run `steno sync` on the Mac over SSH, then pull again so one cycle converges.

The Mac schedules nothing. It sleeps after a minute on battery and cannot keep a 5-minute
schedule; the PC has 28 days of uptime. `steno install` will only schedule the sync job on a
machine whose config names a `sync_peer`, so it cannot silently come back on the laptop.

This required making PC→Mac SSH work without browser reauthentication — see
[`ENVIRONMENT.md`](ENVIRONMENT.md#ssh-is-symmetric-as-of-2026-08-08).

Separate on purpose. The scheduler refuses to start a second sweep while one is running, so
network I/O inside the sweep would mean a stalled connection stops transcription entirely —
the same shape as the launchd hang and the wedged transcribe call. On its own timer, a sync
that hangs delays only the next sync.

The PC's git never touches the network: its working clone and its bare repo are both on `E:`, so
push and pull are local filesystem operations. Only the Mac moves data over the wire; the PC's
one network call is the SSH that tells the Mac to.

An unreachable peer — asleep, off, off-tailnet — is the normal case, not an error. `steno sync`
logs one quiet line and exits 0, so the scheduler does not treat it as a failure and the log
does not fill with panic every 5 minutes.

## Step 4 — PC deployment  ← **START HERE**

- ~~Install `ffmpeg` on the PC~~ — already present (7.1, chocolatey). The "absent" reading was
  wrong.
- ~~Pull `large-v3-turbo` GGML~~ — done during step 1, along with the prebuilt CUDA 11.8
  whisper.cpp binary. Both machines now run fp16 `large-v3-turbo`.
- `config/a-desktop.json`. The Mac's config is the template. The PC needs these exact
  values, both verified working in step 1:

  ```
  WHISPER_CPP_BIN   = F:\whisper.cpp\build-cublas-11.8\Release\whisper-cli.exe
  WHISPER_CPP_MODEL = F:\whisper.cpp\models\ggml-large-v3-turbo.bin
  ```

  Pass them through the config's `env` block, which `transcribe()` merges into the subprocess
  environment. **Done** — and the `env` block is load-bearing, not decoration: running
  `transcribe.py` by hand without those two variables fails with *"whisper.cpp needs a model
  file"*.
- **`transcribe_media` must be a list on the PC**, naming the interpreter:
  `["C:\\Python312\\python.exe", "...\\transcribe.py"]`. Windows `CreateProcess` does not
  consult file associations, so the Mac's bare-path-plus-shebang form cannot work there. The
  string form still works and is still what the Mac uses. *(Since 2026-09-26 the interpreter is
  the Parakeet venv's — see
  [`ENVIRONMENT.md`](ENVIRONMENT.md#2026-09-26--parakeet-v3-is-the-primary-engine).)*
- **Give the PC a real copy of `transcribe-media`.** *Still open* — it is still the hand-`scp`'d
  copy at `%USERPROFILE%\transcribe-media\`. It has **not** drifted yet (`transcribe.py`
  hashes identically on both machines), so this is a live trap rather than a live bug. See
  "Open decision" below.
- Roots for the PC config: **`D:\Recordings`** — 5 files, 3.4 h, on an internal NVMe SSD.
  **Not** `D:\media` or `D:\screens`; that is step 5.
- Daemon definitions: **macOS `launchd` plist, Windows Task Scheduler XML.** Windows has no
  systemd outside WSL. `steno install` places the right one. **Installed and running.**

- [x] **Given** both daemons installed, **when** each machine reboots, **then** the sweep
      resumes without intervention. **Accepted by Joseph 2026-08-09 without an empirical
      reboot** — recorded honestly, because it was not observed. What *is* known: the task
      survives re-registration and fires on its `TimeTrigger`, and both schedulers are
      **per-user, not per-boot** — the macOS LaunchAgent loads at login and the Windows task
      runs under `InteractiveToken`. A machine booting to a locked login screen with nobody
      logged on will **not** sweep. If the PC ever appears stalled after a restart, check that
      someone is logged in before debugging anything else. *(Since superseded on the PC: its
      tasks now run as `S4U`, which needs nobody logged on. Still per-login on the Mac.)*
- [x] **Given** the same recording transcribed on both machines, **when** the outputs are
      compared, **then** quality is comparable. *(`2025-10-07 08-38-50_cut.mp4` transcribed on
      both: **284 words each**, **98.6%** punctuation-insensitive word similarity. The entire
      difference is six filler words and the surname — `mlx_whisper` heard "Milken",
      `whisper.cpp` heard "Melkin". Segment counts differ (28 vs 17) because the engines chunk
      differently; the words do not.)*

### Settled — the PC keeps a hand-synced `transcribe-media`

**Decided 2026-08-08: leave it as a manual copy. Do not clone `ai-setup` onto the PC.**

The canonical skill is tracked in `github.com/RascalTwo/ai-setup` on branch `private/trunk`.
Cloning it there would end the drift permanently, but it needs an interactive `gh auth login`
(the PC's token is invalid) and drags the whole skills repo onto the machine to solve one file.
Joseph judged that too heavy for the problem. Vendoring the skill into steno was also rejected
— it moves the duplicate rather than removing it.

So `%USERPROFILE%\transcribe-media\` stays a hand-`scp`'d copy. It is byte-identical to
the Mac's today. **When `transcribe.py` changes on the Mac, copy it over:**

```sh
scp ~/.claude/skills/transcribe-media/transcribe.py \
    pc:'D:/repos/transcribe-media/'
```

The failure mode to watch for is a PC transcript that is subtly worse than the Mac's for the
same recording — that is drift, not the engine.

## Step 5 — open the floodgates  ← **OPEN, draining**

Add the real roots, **one at a time, smallest first**:

1. `D:\screens` — 313 videos, 540 GB
2. `D:\media` — 4,107 videos, 3,952 GB

This is a different order of magnitude from step 2 and will surface queue behaviour that ~109
files never will. Expect roughly two weeks of continuous GPU for the full backlog.

**Both of those roots are on USB external drives.** Two consequences the Mac
backlog never exercises: reads are slower than the internal SSD, and a drive can be unplugged
or spin down mid-sweep. A vanished root must not be mistaken for 4,000 vanished files — check
that the root itself is reachable before letting `mark_absent` flip anything.

**Opened 2026-08-08 — both roots at once**, on Joseph's call, rather than one at a time. The
prerequisite guard (root reachability before `mark_absent`) was in place, and rollback is one
config line.

**The corpus was twice what this document said**: 9,398 videos / 7.8 TB, not ~4,500 / 4.5 TB.
The old count included only loose files at each root and missed every subdirectory. See
[`ENVIRONMENT.md`](ENVIRONMENT.md#corpus).

Curated down to **7,119 queued** with a handful of ignore patterns for folders that are not recordings (games, gameplay, course material, downloaded TV). Verify any new pattern with
`is_ignored` **on the PC**: it calls `as_posix()`, which only rewrites backslashes on Windows,
so a pattern tested on the Mac proves nothing.

**Rate — and a correction worth keeping.** The first 15-minute sample gave ~1 recording per 5
minutes, which extrapolated to three or four weeks. That sample happened to land on the largest
files in `Streams`. Once it reached normal-length recordings the rate rose to roughly **1.8 per
minute**, which puts the backlog nearer **two to three days**. The lesson is the sampling, not
the number: a rate measured over one narrow slice of a corpus that spans 8 KB to 4 GB per file
is not a rate.

The PC's sweep runs **hourly**, not every minute — the interval only governs how soon an idle
daemon notices a new file, and one sweep drains the whole ready queue, so throughput is
unaffected. It also stops it re-walking two USB roots every minute for nothing.

- [ ] **Given** a root with thousands of files, **when** the first sweep runs, **then** it
      completes in reasonable time and does not stall the daemon. *(Walk measured at 6.4 s for
      `I:` and 26.7 s for `G:`. Still to prove: that a multi-week single pass stays healthy.)*
- [ ] **Given** the backlog running, **when** the machine is used interactively, **then** it
      stays responsive.

If full-file hashing proves painful at 4 TB, switch to the partial hash documented in
[`DESIGN.md`](DESIGN.md#identity) — 40x faster and already benchmarked.

---

## Migration is optional

All the "orphaned" videos are in `D:\media`, so steno can simply discover and transcribe them
like anything else. Importing the 108 existing `.transcript-*` directories is a shortcut that
saves ~108 redundant transcriptions and nothing else.

**Joseph's call, and he leaned toward starting fresh.** If migration is skipped, leave the
existing `.transcript-*` directories on disk — deleting them is a separate decision for after
steno is trusted.

If migration does happen: trim each JSON to the new schema, recover the key from the
directory name (`2026-07-13 08-46-38.transcript-turbo` → `2026-07-13 08-46-38.mkv`), locate
the media in `D:\media` to compute the hash, and commit. The 16 word-less transcripts can be
re-transcribed with word timings, since their videos exist.

## Deferred on purpose

Summaries, client tagging, and action-item extraction. Wanted, explicitly out of v1, and must
be a separate command so a bad run cannot endanger a transcript. The PC's idle RTX 4070 Ti
SUPER and existing local Ollama install are the natural home when that time comes.
