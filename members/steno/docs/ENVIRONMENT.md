# steno — environment

Everything here was verified by probing the machines on 2026-08-08. Prefer re-checking a
number over trusting it if months have passed, but do not re-derive the whole picture.

## The two machines

| | MacBook | Home PC |
|---|---|---|
| Machine id | `a-laptop` | `a-desktop` |
| Tailnet IP | `100.x.y.1` | `100.x.y.2` |
| OS | macOS (Apple Silicon) | Windows 10 22H2 (`10.0.19045.6466`) |
| SSH shell | zsh | **`cmd.exe`** |
| Reach | `ssh pc '<cmd>'`, key auth, works from any network | SSHes to the Mac only to drive `steno sync` |

The `home-pc` skill holds the full connection facts. Its guidance depends on the SSH shell
being `cmd.exe` — **do not change the PC's OpenSSH `DefaultShell`**, it would silently
invalidate that skill and any automation built on it.

### SSH is symmetric as of 2026-08-08

Both directions are now ordinary OpenSSH key auth riding the tailnet, with no expiry and no
prompts:

| | Auth | Key |
|---|---|---|
| Mac → PC | OpenSSH key | Mac's `~/.ssh/id_ed25519` → PC's `administrators_authorized_keys` |
| PC → Mac | OpenSSH key | PC's `%USERPROFILE%\.ssh\id_ed25519` → Mac's `~/.ssh/authorized_keys` |

PC→Mac previously went through **Tailscale SSH**, whose ACL `check` action forced browser
reauthentication every 12 h — fatal for a daemon. `tailscale set --ssh=false` on the Mac turned
that feature off so connections reach the Mac's own `sshd`, where the key works. **This did not
affect Tailscale itself**; see
[`GOTCHAS.md`](GOTCHAS.md#tailscale-ssh-is-not-tailscale-and-it-intercepts-port-22). Reverse it
with `tailscale set --ssh=true`.

The tailnet holds exactly two devices, so nothing else depended on that feature.

## Tooling

| | MacBook | Home PC |
|---|---|---|
| `git` | yes | 2.51.0.windows.1 |
| `python` | 3.x | 3.12.6 (`C:\Python312\python.exe`) |
| `ffmpeg` / `ffprobe` | 8.0.1 | 7.1 (chocolatey) |
| ASR | `parakeet-mlx`, fallback `mlx_whisper` — [since 2026-09-26](#2026-09-26--parakeet-v3-is-the-primary-engine) | `parakeet` (onnx-asr), fallback `whisper.cpp`. Originally read as source at `F:\whisper.cpp`, **not built** |
| CUDA | — | toolkit v11.8 (`nvcc`), no `cmake` |
| `sqlite3` | yes | — |
| `mkvtoolnix` | installed during research; not needed by steno | — |

### Re-probed 2026-08-08 during rollout step 1 — three corrections

The original readings above the line were wrong about the PC. Measured over `ssh pc`:

- **`ffmpeg`/`ffprobe` are installed**, at `C:\ProgramData\chocolatey\bin\`, version 7.1. The
  earlier "absent" reading was wrong. Step 4's "install ffmpeg" task is already done.
- **The models directory was already well stocked.** Full inventory, measured properly on the
  second attempt: `ggml-large-v3.bin` (2,952 MB, Nov 2023), `ggml-large-v3-turbo-q5_0.bin`
  (547 MB), `ggml-base.en.bin` (141 MB), and nine ~1 MB `for-tests-*` stubs. Nothing here was
  ever limited to `base.en`.

  *Method note, and the same trap GOTCHAS warns about:* the first probe piped `dir` through
  `head -40` and drew a conclusion from a **truncated listing**, which is how `ggml-large-v3.bin`
  was missed and why the first correction above named only the q5_0 file. A passing command
  does not mean you saw all of its output.
- **`F:\whisper.cpp` has no compiled binary.** It is an Oct-2024 source checkout — `dir /b /s
  F:\whisper.cpp\*.exe` returns nothing, and there is no `build/`. `main`, `server`, `stream`
  are the example *source* directories, not executables.

### Resolved 2026-08-08 — the PC now has a working engine at model parity

- **Engine:** `whisper.cpp` v1.9.2, prebuilt `whisper-cublas-11.8.0-bin-x64.zip`, extracted to
  `F:\whisper.cpp\build-cublas-11.8\Release\`. CLI is `whisper-cli.exe`. Nothing was compiled —
  the release matches the already-installed **CUDA 11.8** exactly, so `cmake` is still not
  needed. Confirmed loading on the GPU: *"found 1 CUDA devices ... RTX 4070 Ti SUPER, compute
  capability 8.9"*.
- **Model:** `ggml-large-v3-turbo.bin` (1.51 GiB, fp16) downloaded. This is the **same weights
  the Mac runs**, at the same precision — see "model parity" below.
- Point steno at them with `WHISPER_CPP_BIN` and `WHISPER_CPP_MODEL`.

**Models on the PC after the 2026-08-08 cleanup — these two, and only these two:**

| File | Size | Role |
|---|---:|---|
| `ggml-large-v3-turbo.bin` | 1,549 MB | default; matches the Mac |
| `ggml-large-v3.bin` | 2,952 MB | escalation model for a recording turbo mishandles |

`ggml-base.en.bin`, `ggml-large-v3-turbo-q5_0.bin` and the nine `for-tests-*` stubs were
**deleted** with Joseph's approval — all superseded, ~693 MB.

### Model parity between the machines

The two machines cannot share one model *file* — each runtime needs its own container — but
they now run the same weights at the same precision:

| | MacBook | Home PC |
|---|---|---|
| File | `mlx-community/whisper-large-v3-turbo` `weights.safetensors` | `ggml-large-v3-turbo.bin` |
| Size / precision | 1.50 GiB, **F16** (586 F16 tensors) | 1.51 GiB, **fp16** (`ftype = 1`) |
| Architecture | `n_audio_layer=32`, `n_text_layer=4` | `n_audio_layer=32`, `n_text_layer=4` |

Both are OpenAI's `whisper-large-v3-turbo` — the pruned large-v3 whose decoder drops from 32
layers to 4. The identical layer counts are the proof it is the same model, not a lookalike.

**steno must use the fp16 file** so the two machines produce comparable quality. The q5_0
build of the same model was deleted during cleanup; re-fetch it from
`huggingface.co/ggerganov/whisper.cpp` if a faster, lower-quality tier is ever wanted.

### 2026-09-26 — Parakeet v3 is the primary engine

`transcribe-media` now takes the first installed of `parakeet-mlx` > `mlx_whisper` > `parakeet`
(onnx-asr) > `whisper.cpp`. Both machines run **`parakeet-tdt-0.6b-v3`**; the Whisper setup
above stays in place as the fallback. Why Parakeet is in [`DESIGN.md`](DESIGN.md#transcription).

- **Mac:** `parakeet-mlx`, model `mlx-community/parakeet-tdt-0.6b-v3`.
- **PC:** onnx-asr 0.12 + onnxruntime-gpu 1.30 in a venv at `%USERPROFILE%\parakeet-venv`.
  CUDA 12 and cuDNN come in as pip wheels (`onnxruntime-gpu[cuda,cudnn]`), independent of the
  11.8 toolkit whisper.cpp uses.
- **The PC's `transcribe_media` launcher is the venv's `python.exe`**, not `C:\Python312`. The
  onnx engine runs in-process, so it is only found when the interpreter launching
  `transcribe.py` can import `onnx_asr`. steno itself still runs on `C:\Python312`.
- **PC model files are in `%USERPROFILE%\.cache\transcribe-media\`**, not the Hugging
  Face cache — onnxruntime rejects the HF cache's symlinked weights.
- **Parity holds across runtimes:** on a 6-min meeting the PC's onnx Parakeet and the Mac's MLX
  Parakeet agree on 93% of words, against 94% for MLX against itself at a different chunk size.
  The PC took 20 s, against 30 s for whisper.cpp.

Records carry whichever `engine` made them (`mlx_whisper`, `whisper.cpp`, `parakeet-mlx`,
`parakeet`). Whisper records are not re-transcribed.

Git for Windows lives at `C:\Program Files\Git\`, and `bash.exe` exists at
`C:\Program Files\Git\bin\bash.exe` — relevant only as context for the transport gotcha.

## Hardware

- **PC GPU: NVIDIA GeForce RTX 4070 Ti SUPER.** With CUDA `whisper.cpp` it will likely
  out-transcribe the Mac. The PC is the better bulk worker; the Mac is the better interactive
  one.
- PC drives, measured **with bus type**, which changes the picture: the PC has a few internal NVMe SSDs (Windows, the repos, whisper.cpp and models) and large external USB drives holding the media. Exact letters, sizes and models are in your machine note, not here.

  **External USB drives and internal fixed disks both report `DriveType=fixed` on Windows.**
  Only `BusType` (via `Get-PhysicalDisk`) reveals which is which. That is why the bare repo went to an internal NVMe drive (`D:` in these docs), and it means the entire multi-terabyte corpus is read over USB — relevant to step 5, where a drive that spins down or is unplugged must not read as thousands of vanished files.

  **Drive letters move.** When the external drives were re-plugged their letters changed and the folder layout changed with them; `Get-PhysicalDisk` gives no letter, so match drives by total size. A sweeper root that names a path that no longer exists is walking nothing. Check the configured roots after any hardware change. The dated `D:\media` / `D:\screens` references elsewhere (GOTCHAS, ROLLOUT, SPEAKERS, code comments, tests) are historical measurements and were left as written.

## Corpus

**Thousands of videos, several terabytes across both machines.** Corrected 2026-08-08 by walking the roots; the earlier count covered **only the loose files at each root** and missed every subdirectory. Same truncated-view trap as the model inventory above, one level up — the subdirectory names were even listed, and still nobody counted inside them.

| Location | Notes |
|---|---|
| `D:\media` (PC, USB) | The big archive: thousands of videos, ~4 TB, mostly in subdirectories rather than loose |
| `D:\screens` (PC, USB) | Screen recordings, ~3.6 TB, again mostly in subdirectories |
| `~/Movies` (Mac) | ~109 videos, 30 GB. An active workspace, not an archive |
| `D:\Recordings` (PC) | Live OBS output, a handful of files, drains periodically |

**Discovery walk cost, measured over USB:** a walk of the screen-recordings root took 6.4 s and the big media root 26.7 s. The sweep re-walks every root each pass. That is harmless while a backlog is draining — one pass runs for days — but at the original 60 s interval an *idle* daemon would have spent over half of every minute walking two USB drives for nothing. **This is why the PC now sweeps hourly**; the interval only governs how soon an idle daemon notices a new file, so throughput is unaffected.

About 9 TB of video sat on the two USB drives when last measured. **Not verified:** whether two drives with the same folder layout mirror each other, so the total may double-count.

At five minutes of GPU per recording, the full backlog is roughly **two weeks of continuous transcription**. This is why concurrency-1, the battery pause, and the gears (DESIGN.md#the-daemon) must exist on day one rather than being retrofitted.

## State of the Mac archive

- ~109 videos and ~108 transcript sidecar directories, which **barely overlap — only 5 in
  common**. 103 transcripts have no local video (the media moved to `D:\media`), and 104 videos
  have no transcript.
- Transcripts live in `<basename>.transcript-<model-tag>/` holding `.json .srt .tsv .txt .vtt`
  plus `whisper.log`.
- Of 93 parsed transcripts: 30 have word timings on every segment, 47 have scattered gaps,
  16 have none at all.
- `~/Movies` is a **workspace, not an archive**. It contains an iMovie library's
  `Original Media/`, render intermediates (`output.mp4`, `output1.mp4`, `final-output.mp4`),
  `clip1–6.mp4`, phone videos, YouTube downloads, and a Node project with
  TypeScript sources. Watching it wholesale will index all of that.

### Duplicate basenames

`output2` ×4, `output1` ×3, `output` ×2, `2026-06-26 10-28-33` ×2 — all scratch or derived
files inside project subdirectories, none of them archival recordings. This is why the record
address is the **path**, not the basename.

## Repo

Built and verified 2026-08-08 (rollout step 3).

- Records live in their own repo, apart from the code: `~/steno-data` on the Mac, `D:\steno-data`
  on the PC, bare repo `D:\steno-data.git` on the PC.
- The code is `members/steno` in the retinue monorepo: `~/retinue` on the Mac, `D:\retinue` on
  the PC, which the PC's `retinue-pull` task fast-forwards from `D:\retinue.git` every 15
  minutes (see retinue's `scripts/README.md`).
- Transport wrappers: `D:\up.cmd` and `D:\rp.cmd`. **Not in the repo** — recreate them from
  [`GOTCHAS.md`](GOTCHAS.md#git-over-ssh-to-windows-fails-on-every-url-form) if the PC is
  rebuilt.
- Remote name `origin`, branch `main`. `git init --bare` defaults HEAD to `master`; fix it
  (see [`GOTCHAS.md`](GOTCHAS.md#a-bare-repo-defaults-head-to-master)).
- The PC's `D:\steno-data` has `core.autocrlf=true`. The data repo has no `.gitattributes`;
  sync applies the code repo's (`records/** -text`) via `core.attributesFile` on every pull
  (`gitops.py`), which keeps records byte-exact anyway. Checked 2026-09-26: ten records from
  both machines hashed identically on the Mac, the PC and in git (see
  [`GOTCHAS.md`](GOTCHAS.md#git-for-windows-rewrites-line-endings-and-records-survive-only-by-accident)).
- `E:` had 26.9 GB free at setup, against ~1.3 GB projected for the full corpus.
