# steno — gotchas

Every entry here cost real time during the design session. Each states the trap, the
evidence, and the fix. Several contradict an intuition that seemed obviously correct.

---

## Git over SSH to Windows fails on every URL form

Git sends `git-upload-pack 'C:/path'` to the remote shell, assuming a POSIX shell will strip
the quotes. The PC's SSH shell is `cmd.exe`, which passes them through literally:

```
fatal: ''D:/repos/steno.git'' does not appear to be a git repository
```

Verified against `pc:C:/…`, `ssh://pc/C:/…`, `ssh://pc/c/…`, and
`pc:/C:/…` — all four fail identically. **No git URL syntax avoids this**; git always
quotes.

**Fix — per-remote wrappers, no global change.** Two `.cmd` files on the PC:

```cmd
@echo off
set "p=%~1"
set "p=%p:'=%"
git-upload-pack "%p%"
```

(and the same delegating to `git-receive-pack`). Then on the Mac:

```sh
# the flag is required on clone: remote config is not read yet
git clone --upload-pack "C:/path/to/up.cmd" pc:C:/path/steno.git

git config remote.origin.uploadpack  "C:/path/to/up.cmd"   # fetch / pull
git config remote.origin.receivepack "C:/path/to/rp.cmd"   # push
```

Proven end to end: Mac commits → pushes → PC clones and reads the file → PC commits → pushes
→ Mac pulls and reads it.

**Rejected alternatives:** changing the PC's `DefaultShell` (invalidates the `home-pc` skill
and breaks cmd builtins like `type`, `where`, `rmdir /s /q`); hosting the bare repo on the Mac
(PC→Mac Tailscale SSH needs browser approval every 12 h, fatal for a daemon); a private GitHub
remote (transcripts of client and interview recordings leave the tailnet); `git daemon`
(another service to babysit).

## Cross-machine dedup would make records unmergeable — do not build it as written

The original DESIGN said *"one record, many locations: when a machine finds a file whose hash
matches an existing record, it appends to `locations[]` rather than minting a second record."*

**It was never built that way, and the sync works only because it wasn't.** `record_path` always
writes under `records/<local machine>/`, so the two machines write strictly disjoint paths and
cannot collide. The `locations` field has since been **removed entirely** — it duplicated what
the record's own path already encodes, and it was the one place a second machine's path could
have been written. What exists instead is *adoption*: copy the transcript into your **own**
record, never touch theirs.

The rest of this entry is kept because the trap is permanent — anything that makes two machines
write one record file resurrects it.

Implement it as written and that invariant dies: machine B starts editing a file inside machine
A's directory, so both machines can modify the same record between syncs. Measured, with two
clones appending a different location to the same record:

```
CONFLICT (content): Merge conflict in rec.json

<<<<<<< HEAD
{"text":"…","locations":[{"machine":"mac",…},{"machine":"pc",…}]}
=======
{"text":"…","locations":[{"machine":"mac",…},{"machine":"mac",…}]}
>>>>>>> b5aff83

json.decoder.JSONDecodeError: Expecting value: line 1 column 1
```

Git's merge is line-based and a record is **one line** — a 300 KB single-line JSON is a single
indivisible unit, so there is no such thing as a partial merge. The conflict markers land
inside the JSON and the record stops parsing. That is the catalog's only copy of a transcript.

**If dedup is wanted, join on read instead of merging on write.** Keep one record per machine
per path — never edited by the other machine — and treat matching `sha256` as the join key when
reading. Same answer to "where does this recording live?", and the disjoint-namespace invariant
that makes the whole sync conflict-free survives intact.

The cost of having no dedup is that a recording present on both machines is transcribed and
stored twice. That is wasted GPU and ~300 KB, not a corrupted catalog.

## A merge conflict stops transcription, not just sync — fixed in three layers

Anything both machines can edit is a conflict candidate. Records are safe (above) and
`config/<machine>.json` is machine-scoped — but **`.stenoignore` and `.stenoignore-sha` were
not.** `steno ignore` appends a line and commits, on either machine. Two appends, one conflict.

**The damage is far wider than sync.** A conflicted pull leaves unmerged paths, and git refuses
to commit *anything* while they exist. Measured:

```
$ git commit -m "transcribe: new.mkv" records/new.json
fatal: cannot do a partial commit during a merge.
```

So the daemon keeps sweeping, keeps transcribing, and records nothing. And because steno's only
memory of "handled" is whether a record exists, it re-transcribes the same file every 60 seconds
forever — burning GPU, producing nothing, looking healthy. One conflicting line in an ignore
file silently converts the whole catalog into a space heater.

**Layer 1 — make it impossible.** `.gitattributes` marks both shared files `merge=union`, so
git takes both sides instead of conflicting. Duplicate ignore lines are harmless; a frozen
catalog is not. Verified: two machines appending different patterns now merge cleanly.
The files now live in the data repo, which carries no attributes of its own, so `steno sync`
pulls with the code's `.gitattributes` as `core.attributesFile`
(tests/test_split_data.py proves two machines' ignores merge).

**Layer 2 — never stay wedged.** `steno sync` checks for unmerged paths before it starts and
after any failed pull, and runs `git merge --abort` if it finds them. That loses no work — both
sides are still committed, the divergence is simply retried next cycle — and it guarantees the
daemon always has a repo it can commit to. The sweep also refuses to run while unmerged, rather
than transcribing into a repo that will reject the result.

**Layer 3 — make it visible.** `steno status` ends with a `sync` line derived from git itself
(FETCH_HEAD's mtime, and commits ahead of `origin`), so it needs no bookkeeping and cannot
drift. It says `WEDGED` outright, and flags anything older than an hour as `** STALE **` — the
PC syncs every 5 minutes, so an hour means it stopped. The Mac runs no sync job at all, so
without this line a sync dead for days looks identical to a healthy one from the laptop.

## A bare repo defaults HEAD to `master`

`git init --bare` points HEAD at `master`. Push `main` and every subsequent clone fails with
*"remote HEAD refers to nonexistent ref, unable to checkout"* while looking like it worked.

```sh
git symbolic-ref HEAD refs/heads/main   # run inside the bare repo
```

## Git for Windows rewrites line endings, and records survive only by accident

The PC clone has `core.autocrlf=true` — Git for Windows' install default, not something steno
set. Every text file it checks out gets LF turned into CRLF. Measured on the PC, forcing a
re-checkout of a file committed with LF:

```
outside records/ :  CR=2 LF=2      <- converted
inside  records/ :  CR=0 LF=4      <- untouched, sha256 matches the Mac exactly
```

Records are **not** currently damaged by this, but only because `steno.py` writes them with
`json.dumps(data, ensure_ascii=False)` and no `indent=`, so a record is one long line with no
LF to convert. That is a coincidence of formatting, not a guarantee. Adding `indent=` to
pretty-print records — an obvious, harmless-looking change — would silently make every record
on the PC differ from the same record on the Mac.

**Fix: `.gitattributes` at the repo root.**

```
records/** -text
```

One line, and it makes the guarantee explicit rather than accidental. Verified by the control
above: with the attribute in place a record survives a forced re-checkout on Windows
byte-for-byte, while a file outside `records/` is still converted, which is what proves the
attribute is doing the work and not something else.

## `uploadpack` given twice

Passing `-c remote.origin.uploadpack=…` when it is also in config yields
`error: more than one uploadpack given, using the first`. Set it once, in config.

---

## Size stability does not mean a recording finished

The intuitive gate — "size unchanged across two polls" — is **wrong**. Measured by probing
files mid-write:

```
MKV  t=4s   size=0        duration unreadable
MKV  t=8s   size=0        duration unreadable      <- 8s unchanged, still recording
MKV  t=12s  size=262144   duration=N/A
MKV  done                 duration=40.023000

MP4  t=4s   size=48       ffprobe exits 1
MP4  t=8s   size=48       ffprobe exits 1          <- stuck at 48 bytes
MP4  done                 duration=20.000000, exit 0
```

Data flushes in ~256 KB buffer increments, so both formats sit at a constant size for many
seconds while actively recording.

**Fix: gate on `ffprobe` returning a numeric duration.** It works for opposite reasons per
container — MP4 writes its `moov` index last so it is unreadable until finalised; MKV writes
metadata continuously but carries no duration until the header is finalised. Either way, a
duration means the recorder let go.

**Crashed recordings never get a duration**, so pair it with: no duration and no growth for
30 minutes → mark `unfinalized` and transcribe anyway. ffmpeg decodes them fine.

## A silent call track or black screen is a source switched off, not a fault

On the Mac, OBS writes a:0 the mix, a:1 Output (the call / system audio) and a:2 the mic,
with screen video beside them. The user switches the screen and system-audio sources off on
purpose (on battery, in-person or solo work), so recordings with a digitally silent a:1
(`max_volume: -91.0 dB` under `ffmpeg -map 0:a:1 -af volumedetect`) and black video
(signalstats `YMAX=16`) are normal. OBS's log line
`[ mac-screencapture ]: Stream stopped as no capture source was not found.` only means such a
source is off. It is not an OBS bug; an earlier "dead capture" alert built on that reading
was removed. The record's `capture` just reports it (DESIGN.md, record fields). A call track
is also exactly silent whenever nobody remote speaks (a 13-minute call measured 26%
silent), which is why only a silent tail or half the recording reads `partial` / `silent`.

## `ffmpeg -c copy` silently deletes audio tracks

ffmpeg's default stream selection picks one "best" audio track. On a real recording from this
archive:

```
original:  h264 + aac + aac + aac    1,355,037,835 bytes
-c copy:   h264 + aac                1,207,625,790 bytes   <- 147 MB and 2 tracks gone
-map 0:    h264 + aac + aac + aac    1,355,037,860 bytes   <- intact
```

Exit code 0, no warning. **Always `-map 0`.** The same fact is why `transcribe-media` mixes
every audio track rather than letting ffmpeg choose.

## `creation_time` is dropped by a plain remux

In both MP4 and MKV. ffmpeg does not propagate it from input to output; it must be
re-supplied on every pass. Related: none of the existing recordings carry an internal
`creation_time` at all — the only record of capture time is the filename and the filesystem
birthtime.

---

## Confidence fields carry no signal

An earlier draft kept `avg_logprob` and `no_speech_prob` as hallucination insurance. Measured
across 25 transcripts / 21,689 segments:

- **`no_speech_prob` is effectively zero everywhere** — magnitudes like `2.4e-12`. It has
  never carried signal in this archive.
- **`avg_logprob` barely varies** — median −0.322, 5th percentile −0.348. Far too tight to
  discriminate.
- Per-word `probability` *does* separate (0.61 vs 0.96 on repeated segments), but costs
  149,361 floats against 43,378 for segment-level.

And the defence does not need any of them: `transcribe-media` already detects loops from the
text alone (`sort -u` versus total lines), and an archive-wide sweep found **zero**
hallucinated transcripts. All confidence fields dropped.

## Word timings are absent for two unrelated reasons

Of 93 transcripts: 30 complete, 47 with scattered gaps, 16 with none.

- **The 47 partials are normal Whisper behaviour** — 1/971, 5/1187, worst 292/5669. Short or
  non-speech segments get no alignment. Not a defect.
- **The 16 with none are an older transcription config**, not corruption. The text is fine.

Treat missing `words` as expected, never as an error.

## Auto-detected language locks on the opening silence and ruins the whole file

`transcribe.py --language` defaults to `""`, which lets the engine detect. mlx_whisper detects
**once, from the opening window** — so a meeting that starts with thirty seconds of "can you
hear me" over a bad line can be classified as Korean, and every later minute of clear English
is then transcribed *as Korean*. The audio is fine (`2026-08-10 13-29-34.mkv`: mean −24.8 dB,
three healthy tracks); only the language flag is wrong. The result is not a garbled transcript
that reads as broken — it is fluent, plausible foreign text, so it survives a glance.

The two engines disagree on the default, which is why this was Mac-only:

| Engine | Machine | `--language` omitted | Records | Drifted |
|---|---|---|---|---|
| `mlx_whisper` | Mac | **auto-detects** | 80 | **2** |
| `whisper.cpp` | PC | defaults to `en` | 964 | 0 |

Both configs now set `"language": "en"` explicitly rather than relying on either default.

**Audit it with the stored `language` field** — every record keeps what the engine reported,
so drift is one pass over `records/`, no re-transcription:

```sh
python3 -c 'import json,pathlib
for p in pathlib.Path("records").rglob("*.json"):
    r=json.loads(p.read_text())
    if r.get("language")!="en": print(r["language"], p)'
```

Recover with `steno drop <record>` and a sweep. Note the failure is invisible to the loop
detector above: hallucinated Korean is varied enough to pass a `sort -u` check.

---

## Do not trust a search whose coverage you have not verified

The design session concluded, on evidence, that 103 recordings were permanently lost. They
were in `D:\media` — a directory that appeared in an earlier listing and was simply never
searched. A control test confirmed the *method* worked, which was mistaken for confirming the
*coverage* was complete.

**A passing control test proves the tool works, not that you pointed it everywhere.** Before
reporting an absence, enumerate what was searched and diff it against what exists.

## A launchd agent blocks forever in `open()` on a protected folder

The daemon installed cleanly, `launchctl` reported `state = running`, the log was empty, and
nothing happened. Not a crash — the sweep process existed and had a child:

```
95253  ...python3.14 steno.py sweep
95314  bash .../transcribe-media/transcribe.sh /Users/.../Movies/... .mp4
```

`transcribe.sh` sat at **0.0% CPU with no children for minutes**. Sampling it showed why:

```
1540 start (in dyld)
  1540 ??? (in bash)
    1540 open (in libsystem_kernel.dylib) + 64
      1540 __open (in libsystem_kernel.dylib) + 8
```

Blocked in `open()`, a syscall that simply never returns. That is macOS TCC withholding a
privacy decision from a background agent, and it does **not** time out on its own.

The protected path was not the media. `~/Movies` was fine — discovery walked it and `ffprobe`
read durations from it. The block was on **the script itself**:
`~/.claude/skills/transcribe-media/` is a symlink into `~/Desktop/`, and **`~/Desktop` is TCC
protected**. Running the identical command from a terminal works, because the terminal already
holds the permission the agent does not.

**Two fixes, both needed:**

1. **Human step — grant Full Disk Access** to the interpreter launchd runs
   (`/opt/homebrew/opt/python@3.14/bin/python3.14`) in System Settings → Privacy & Security →
   Full Disk Access, then reload the agent. Nothing in the repo can do this; it is a GUI
   consent dialog by design.
2. **Code — never allow an unbounded transcription.** The scheduler will not start a second
   sweep while one is running, so a single blocked `open()` silently stops the daemon *forever*
   rather than for one cycle. `transcribe()` now runs with a timeout
   (`transcribe_timeout_seconds`, default 2 h) so a wedge becomes a logged failure.

**Related, same shape:** `os.walk` swallows errors by default, so an unreadable root yields
nothing and a sweep that read *no files at all* looks like a clean no-op. `discover` passes
`onerror` so a denied directory is reported rather than silently skipped.

## A broken toolchain is indistinguishable from hundreds of bad recordings

Hit live on 2026-08-08, mid-rollout. Homebrew bumped `jpeg-xl` to 0.12.0; `ffmpeg` 8.0.1 is
linked against `libjxl.0.11.dylib`, which that bump removed. Both binaries died instantly:

```
dyld: Library not loaded: /opt/homebrew/opt/jpeg-xl/lib/libjxl.0.11.dylib
      Referenced from: /opt/homebrew/Cellar/ffmpeg/8.0.1/bin/ffprobe
```

steno never saw a toolchain fault. It saw per-file failures, and reported them with total
confidence:

```
queued  73 not yet transcribed
waiting 73 not finished writing            <- ffprobe cannot return a duration, so nothing is ever ready
failed  72 set aside after 3 attempts
        2026-08-06 11-24-27.mkv: TRANSCRIBE_FAILED no audio stream
```

Those 72 recordings are fine. `ffprobe` was broken, so the ready gate never passed and
`transcribe-media`'s audio-stream probe reported "no audio stream" for everything. The
three-attempt cap then set aside 72 real recordings as permanently bad.

**Two lessons, and the second one matters more at scale:**

1. **`shutil.which` is not a health check.** `steno install` and the test suite both check that
   `ffmpeg`/`ffprobe` *exist*. Both existed. Neither could run. Probing that the binary
   actually executes costs one `-version` call.
2. **An environmental fault must not be recorded as per-file badness.** This is the same shape
   as the unplugged-USB-root problem already on the follow-up list: one broken thing at the
   root masquerading as thousands of individually bad files. At step 5 scale this would set
   aside the entire 4,500-file corpus in a few hours, and the only evidence would be 4,500
   plausible-looking failure messages.

`steno retry` requeues everything set aside, so the damage is fully reversible **once the
toolchain is repaired** — but nothing in steno would have told you the toolchain was the
problem.

## `steno retry` silently lost to a running sweep — FIXED with a sentinel

Recovering from the ffmpeg outage above, `steno retry` reported *"requeued 73 file(s)"* and
`status` confirmed `failed 0`. Ten minutes later `failed` was back to **72**, with no new
transcription attempts — the entries still carried `count: 3` and their original timestamp
from *before* the repair.

A lost update. `sweep()` loads `.steno-state.json` once at the top, runs for minutes or hours,
then writes the whole structure back. `steno retry` loads, clears `failed`, and saves. If the
retry lands while a sweep is in flight, the sweep's stale in-memory copy overwrites it and
every set-aside file comes back from the dead.

**This got worse exactly when it mattered.** A sweep was in flight maybe half the time that
evening. Against `D:\media` a sweep runs essentially always, so `retry` would essentially never
have worked — and it is the designated recovery path for precisely the mass-failure incidents
step 5 makes likely.

**Fix: `retry` writes no state at all.** It touches a gitignored `.steno.retry` sentinel and
returns. The next sweep sees the sentinel, clears the ledger itself, and deletes it. The sweep
is now the only writer of `.steno-state.json`, so there is nothing left to race — the bug is
gone by construction rather than by careful ordering.

This mirrors the gears (`.steno.gears`, `.steno.turbo` before it): a request the command leaves and the sweep obeys. Both are gitignored, because the failure ledger and the gear each belong to one machine.

The cost is that retry takes effect on the next sweep rather than instantly. On a 60-second
loop that is not a real cost.

**The general lesson:** two processes doing read-modify-write on one file will lose each
other's edits, and the loser reports success. If a CLI command and a long-running daemon both
need to change the same state, let the daemon own the file and have the command leave a
request.

## A running sweep pins the code version, sometimes for hours

One sweep drains the **entire** ready queue before returning, so against `D:\media` a single pass
can run for days. That process loaded `steno.py` when it started. Everything committed, synced
and sitting on disk afterwards is inert until the pass ends and the scheduler starts a new one.

This is easy to miss because the repo looks completely up to date: `git log` shows the change,
the file on disk has it, `steno sync` says everything converged — and the daemon carries on
behaving like the old version. Caught during the `locations` removal, where the danger was a
still-running sweep writing the retired field back into new records.

**Check it rather than assuming**, by comparing when the process started against when the file
changed:

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "steno.py sweep" } |
  ForEach-Object { $_.CreationDate }
(Get-Item D:\retinue\members\steno\steno.py).LastWriteTime
```

Process older than the file means it is running stale code. To force a pickup, end the task and
let the next tick start it fresh — `schtasks /End /TN steno-sweep`. Only worth doing for a
change that actually matters; ending a pass abandons the file mid-transcription, which costs
that one recording's work and nothing else, since a failure writes no record.

## A file that can never succeed will be retried forever

Two recordings in `~/Movies` are named `NO_AUDIO` and genuinely have no audio track;
`transcribe-media` correctly rejects them. Nothing capped the retries, so every sweep — once a
minute, forever — would have burned an attempt on a file that can never work.

The sweep now records failures in machine-local state and sets a file aside after
`MAX_ATTEMPTS` (3). `steno status` lists what was set aside and why; `steno retry` requeues.

## A colon in a Windows filename becomes a hidden data stream

The design addresses each record by its mirrored absolute path, and PC paths start `D:\`. The
intuition is that Windows rejects a colon in a filename. **It does not.** Measured on the PC:

```
Set-Content -LiteralPath "...\steno-colontest\G:raw.json" -Value x
  -> succeeds, no error
Get-ChildItem
  -> listed: G                       <- one file, named "G"
Test-Path -LiteralPath "...\G:raw.json"
  -> Test-Path : The given path's format is not supported.
```

The content went into an NTFS **alternate data stream** named `raw.json` hanging off a file
named `G`. The write reports success, the data is invisible to a directory listing, and git on
Windows cannot check such a path out — so this would have corrupted step 3's sync too, not
just local records.

**Fix: encode the path.** Drive letter becomes a directory (`D:\media\x` -> `D/media/x`), and
`< > : " | ? *`, control characters, and trailing dots/spaces are percent-encoded. `steno.py`
does this in `record_relpath`; `tests/test_record_path.py` runs on both machines and asserts
the derived paths are actually creatable rather than merely plausible.

Related, same family: Windows silently strips **trailing dots and spaces** from a filename, so
`talk.mp4` and `talk.mp4.` would collide on one record without encoding.

## A Windows task with only a LogonTrigger registers `Ready` and never runs

`steno install` reported success, `Get-ScheduledTask` said `State: Ready`, and the sweep never
happened. The tell is one field:

```
State       : Ready
LastRunTime : 11/30/1999 00:00:00      <- never
LastResult  : 267011                   <- 0x41303, "task has not yet run"
NextRunTime :                          <- empty. nothing is scheduled
```

A `LogonTrigger`'s repetition begins **when a logon event fires**, not when the task is
registered. Install it from a session that is already logged on — which is what happens over
SSH — and it waits for the *next* logon, forever.

**Fix: add a `TimeTrigger` with a start boundary in the past**, alongside the LogonTrigger.
With `StartWhenAvailable`, Task Scheduler treats the missed start as due and the first sweep
lands within a minute. `NextRunTime` becoming non-empty is the proof it worked.

This is the launchd hang wearing a different hat: **the scheduler reporting a healthy state
tells you nothing about whether your job has ever run.** Check `LastRunTime`/`NextRunTime` on
Windows and the log file on macOS.

## Task Scheduler cannot redirect output, so the PC daemon logged into the void

The macOS agent gets `daemon/sweep.log` free from launchd's `StandardOutPath`. Task Scheduler's
`<Exec>` has **no equivalent** — it runs one binary with arguments and discards both streams.
The Windows sweep therefore threw away every `[steno]` line, and any traceback, meaning a
broken sweep on the PC was indistinguishable from a working one.

**Fix: route the action through `cmd.exe` purely for the redirection.**

```xml
<Command>cmd.exe</Command>
<Arguments>/c ""{python}" "{steno}" sweep &gt;&gt; "{repo}\daemon\sweep.log" 2&gt;&amp;1"</Arguments>
```

The doubled outer quotes are required: `cmd /c` strips the first and last quote of its argument,
so a command whose own path is quoted needs the extra pair to survive. In XML, `>` and `&` must
be escaped as `&gt;` and `&amp;`.

## `CreateProcess` ignores file associations, so a `.py` path is not executable

The Mac config names `transcribe.sh` directly and relies on its shebang. On Windows the
equivalent cannot work: `subprocess.run` goes through `CreateProcess`, which — unlike the shell
— does **not** consult the `.py`/`.sh` file association. A bare script path fails outright.

`transcribe_media` therefore accepts a list, so the PC config names the interpreter:

```json
"transcribe_media": ["C:\\Python312\\python.exe", "C:\\...\\transcribe.py"]
```

## `ssh` in a script hangs unless you close its stdin

The PC's sync drives the Mac with `subprocess.run(["ssh", ...], capture_output=True)`. It hung
until the 600-second timeout fired, while the *identical* command pasted into a terminal
finished in under two seconds.

`ssh` forwards its own stdin to the remote command and does not exit until that stream closes.
`capture_output=True` redirects stdout and stderr but **leaves stdin inherited**, and under a
scheduler the inherited stdin never closes. So ssh sits waiting on input that will never come,
having already run the remote command successfully.

```python
subprocess.run([...], stdin=subprocess.DEVNULL, capture_output=True, text=True)
```

`ssh -n` does the same thing. Either way it must be explicit.

Note the shape: **a command that works when you paste it and hangs when a daemon runs it** is
almost always an inherited-file-descriptor or environment difference, not a network problem.
The timeout is what turned this from a wedged daemon into a diagnosable error — the same
lesson as the transcription timeout.

## Tailscale SSH is not Tailscale, and it intercepts port 22

Two different things wear the name:

- **Tailscale** — the WireGuard mesh. Stable `100.x` addresses, MagicDNS, NAT traversal,
  reachable from any physical network.
- **Tailscale SSH** — an optional feature where `tailscaled` *itself* answers SSH on port 22
  for tailnet peers and authorises against the tailnet ACL instead of a key.

With `RunSSH: true`, tailscaled answers before the machine's own `sshd` ever sees the
connection, so a key in `~/.ssh/authorized_keys` is never consulted — and an ACL rule using
`action: "check"` demands browser reauthentication on a schedule, which no daemon can satisfy.

```sh
tailscale debug prefs | grep RunSSH      # is the feature on?
tailscale set --ssh=false                # off; the VPN is completely unaffected
```

**Turning it off does not affect connectivity.** The PC has run `RunSSH: false` all along and
is reachable from anywhere — Mac→PC has always been ordinary OpenSSH key auth riding the
tailnet. That asymmetry is exactly why one direction never prompted and the other did.

## PowerShell over SSH

- **Do not put non-ASCII characters in a `.ps1` you `scp` to Windows.** An em-dash mangles in
  transfer and PowerShell reports a bogus *"The string is missing the terminator"* parse
  error pointing at an unrelated line.
- **`Get-ChildItem -Path X -Recurse -Include *.mkv` silently returns nothing.** The path must
  end in `\*` — `-Path "X\*"`. This produced a false "0 videos" reading.
- **`;` is not a command separator in `cmd.exe`.** Use `&&`. A chained command will otherwise
  appear to succeed while doing nothing.
- For anything beyond one trivial command, write a `.ps1`, `scp` it, and run it. Do not fight
  three levels of nested quoting.

## Quote and null-delimit paths under `~/Movies`

Screen recording filenames contain spaces (`2026-07-15 15-28-40.mkv`). Unquoted `$(find …)`
in a `for` loop word-splits and silently operates on fragments. Use
`find … -print0 | while IFS= read -r -d '' f`.

Related: `find -name '*.ts'` sweeps in **TypeScript source files** from project directories
under `~/Movies`. It inflated an early video count from ~109 to 145.

## Glob-existence tests lie under zsh

A coverage check built on `compgen -G` / `ls -d "$b".transcript*/` reported "145/145
transcribed, 0 missing" — completely false. zsh raises `nomatch` rather than returning empty.
Use `comm` over two sorted lists instead of glob-existence tests.

## `ffmpeg` in a `while read` loop eats the rest of the file list

A batch over 16 recordings processed **one**, then exited 0 and wrote its "DONE" marker:

```sh
while read -r v; do python3 extract.py "$v" >> out.log; done < list.txt   # WRONG
```

`ffmpeg` inherits the loop's stdin — which *is* `list.txt` — and drains it. The loop then
sees EOF and stops. Nothing errors; the log looks like a successful short run.

```sh
while read -r v; do python3 extract.py "$v" < /dev/null >> out.log; done < list.txt
```

Same family as the `ssh`-hangs-on-inherited-stdin entry above, and the same shape as the
`find` and `compgen -G` traps: **a silent no-op that reports success.** Any command inside a
`while read` loop that might touch stdin needs `< /dev/null`.

## Re-running the expensive step per experiment costs hours; cache its output

Testing a rule by re-running the expensive step costs minutes per attempt: ffmpeg over an hour of video, or DiariZen over an hour of audio. Keeping that step's raw output once, and re-deriving the rule from it, takes seconds. The voice pass keeps DiariZen's turns in `~/.steno/voices/` for this reason, and `steno voices --regroup` redoes a recording's groups, clips and flags from them. Same lesson as *"a long-running command piped to `head` dies on SIGPIPE"*: get the expensive output into a file first, then work on the file.
