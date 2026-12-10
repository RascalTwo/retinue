"""The sweep: discover media, wait for the recorder to let go, transcribe, record.

Also the optional speaker pass that runs after transcription in the same sweep.
"""

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import capture
from .catalog import (adopt, consolidate, hash_index, ignore_lines, mark_absent,
                      publish_progress, remember_hash)
from .formats import trim
from .gitops import commit, wedged
from .paths import (IGNORE_FILE, IGNORE_SHA_FILE, PRIORITY_FILE, REPO, RETRY_FILE, _under,
                    media_for_record, record_path, records_dir, relpath_of)
from .state import (MAX_ATTEMPTS, child_priority, gear, load_config, load_state, log,
                    lower_priority, machine_id, read_lines, runs_now, save_state, set_aside)

SPEAKERS_PER_SWEEP = 1                # same shape as transcription: one file per pass

# A crashed recording never gets a duration, so it would wait forever on the
# readiness gate. Once it has also stopped growing for this long, transcribe it
# anyway and mark it unfinalized. A healthy file is unaffected: it becomes
# eligible seconds after the recorder finalises it.
UNFINALIZED_AFTER = 30 * 60


# --- discovery ------------------------------------------------------------


# Ignored on every machine whatever the config says. macOS writes a "._<name>" AppleDouble
# file beside every file it copies to a non-Apple volume (exFAT, SMB): metadata, no audio.
# The PC's USB drive had 1,474 of them set aside as failures (2026-09-25).
DEFAULT_IGNORE = ("._*",)


def is_ignored(path, patterns):
    """Does `path` match a pattern (fnmatch over its POSIX form), or is its name a
    DEFAULT_IGNORE one?"""
    text = Path(path).as_posix()
    name = text.rsplit("/", 1)[-1]
    return (any(fnmatch.fnmatch(name, p) for p in DEFAULT_IGNORE)
            or any(fnmatch.fnmatch(text, p) for p in patterns))


def ignore_patterns(config, repo=REPO):
    """The config's ignore patterns and the ignore file's (DEFAULT_IGNORE is built in)."""
    return list(config.get("ignore", [])) + ignore_lines(repo, IGNORE_FILE)


def _walk_error(error):
    log(f"cannot read {getattr(error, 'filename', '?')}: {error}")


def recorded_at(path):
    """When the recording was made, for ordering. Same key `steno recent` uses."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def discover(config, repo=REPO):
    """Yield media files under the configured roots, skipping ignored paths.

    `sweep` transcribes in the order this yields, so this is the scheduling
    decision. The default is directory order — roots in config order, names
    sorted within each directory — which for `YYYY-MM-DD HH-MM-SS` filenames
    means **oldest first**.

    `"order": "newest"` in the machine config inverts that. It matters once a
    backlog is large enough that the tail is months away: a machine holding
    thousands of old recordings will spend weeks on them before reaching
    anything from this week, even though what someone actually wants to search
    is almost always recent.

    **Newest-first has to be global, not per-directory.** Roots are walked one
    after another, so reversing the sort inside each directory still drains an
    entire root of old recordings before touching a newer one — which on this
    setup would put 3,158 files from `D:\\screens` (all 2025 and
    earlier) ahead of every 2026 recording in `D:\\media`. So this collects
    candidates and sorts them by recording time.

    That costs one `stat` per candidate and holds the paths in memory, which is
    why it is opt-in: the default path stays a pure generator.
    """
    extensions = {e.lower() for e in config["media_extensions"]}
    patterns = ignore_patterns(config, repo)
    newest_first = config.get("order") == "newest"

    # `steno first` nominates specific recordings. They come out ahead of
    # everything else regardless of `order`, because the whole point is to jump a
    # queue whose policy is otherwise machine-wide. Anything listed that has
    # since been deleted, renamed or ignored is skipped rather than erroring —
    # a stale line is not worth stopping a sweep over.
    promoted = []
    seen = set()
    for line in read_lines(repo / PRIORITY_FILE):
        candidate = Path(line)
        if (candidate.is_file() and candidate.suffix.lower() in extensions
                and not is_ignored(candidate, patterns) and str(candidate) not in seen):
            seen.add(str(candidate))
            promoted.append(candidate)
    yield from promoted

    found = []
    for root in config["roots"]:
        # os.walk swallows errors by default, so an unreadable root yields
        # nothing and the sweep looks like a clean no-op. Say it out loud.
        for dirpath, dirnames, filenames in os.walk(root, onerror=_walk_error):
            here = Path(dirpath)
            # Prune ignored trees instead of descending into them: the iMovie
            # library and node_modules hold thousands of files apiece.
            dirnames[:] = [d for d in dirnames if not is_ignored(here / d, patterns)]
            for name in sorted(filenames):
                candidate = here / name
                if str(candidate) in seen:
                    continue          # already yielded from the priority list
                if candidate.suffix.lower() in extensions and not is_ignored(candidate, patterns):
                    if newest_first:
                        found.append(candidate)
                    else:
                        yield candidate
    if newest_first:
        found.sort(key=recorded_at, reverse=True)
        yield from found


# --- readiness ------------------------------------------------------------


def media_duration(path):
    """Numeric duration means the recorder let go of the file.

    Size-stability does NOT mean finished — both MKV and MP4 sit at a constant
    size for many seconds mid-recording. See GOTCHAS.
    """
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True)
    if probe.returncode != 0:
        return None
    try:
        return float(probe.stdout.strip())
    except ValueError:
        return None


def readiness(path, state, now):
    """One of 'ready', 'unfinalized', 'waiting'."""
    key = str(path)
    if media_duration(path) is not None:
        state["pending"].pop(key, None)
        return "ready"
    try:
        size = path.stat().st_size
    except OSError:
        return "waiting"
    entry = state["pending"].get(key)
    if entry is None or entry.get("size") != size:
        state["pending"][key] = {"size": size, "grew_at": now}
        return "waiting"
    if now - entry.get("grew_at", now) >= UNFINALIZED_AFTER:
        return "unfinalized"
    return "waiting"


def sha256_file(path):
    """Computed once, at discovery. The sweep never re-hashes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()



def toolchain_fault():
    """Why the toolchain cannot be trusted this sweep, or None if it is fine.

    Being on PATH is not a health check. A Homebrew `jpeg-xl` bump left both
    binaries present but unable to load their libraries, and because every
    ffprobe call failed, steno read it as 73 separate recordings with no audio
    track and set them all aside. Running them is the only way to know.
    """
    for tool in ("ffprobe", "ffmpeg"):
        if not shutil.which(tool):
            return f"{tool} is not on PATH"
        try:
            done = subprocess.run([tool, "-version"], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as error:
            return f"{tool} is on PATH but will not run: {error}"
        if done.returncode != 0:
            tail = done.stderr.decode("utf-8", "replace").strip().splitlines()
            return (f"{tool} is installed but broken (exit {done.returncode})"
                    + (f": {tail[0]}" if tail else ""))
    return None


def unreachable_roots(config):
    """Configured roots that are not readable right now.

    `D:\\media` and `D:\\screens` are USB externals. Unplug one, or let
    it spin down, and every file beneath it stops existing simultaneously.
    """
    return [r for r in config.get("roots", []) if not Path(r).is_dir()]



# --- transcription --------------------------------------------------------

OK_HEADER = re.compile(r"engine=(\S+) model=(\S+)")


def model_name(reported):
    """Reduce what the engine reports to the bare model name DESIGN specifies.

    mlx_whisper names a Hugging Face repo and whisper.cpp names a local file,
    so the same weights arrive as 'mlx-community/whisper-large-v3-turbo' on the
    Mac and 'F:\\whisper.cpp\\models\\ggml-large-v3-turbo.bin' on the PC. Storing
    the second verbatim puts a machine-local path inside a record that both
    machines share, and leaves records unqueryable by model. Parakeet has the
    same split: 'nemo-parakeet-tdt-0.6b-v3' (onnx-asr, PC) and
    'mlx-community/parakeet-tdt-0.6b-v3' (Mac) are one model.
    """
    name = re.split(r"[\\/]", reported)[-1]
    name = name.removeprefix("nemo-")
    return name[:-4] if name.endswith(".bin") else name


class TranscriptionFailed(RuntimeError):
    pass


def keep_logs(tmp, media, message):
    """Copy the engine's logs out of `tmp` before it is deleted, and cite the copies.

    transcribe-media's failure line says "see <output-dir>/whisper.log", and the output
    dir is our TemporaryDirectory, so the cited log was gone before anyone read it.
    """
    logs = list(Path(tmp).glob("*.log"))
    if not logs:
        return message
    # ponytail: keyed by stem, so a later failure of a same-named file overwrites this one.
    kept = Path(os.environ.get("STENO_FAILURE_DIR") or Path.home() / ".steno" / "failures") / Path(media).stem
    kept.mkdir(parents=True, exist_ok=True)
    for log_file in logs:
        shutil.copy2(log_file, kept / log_file.name)
    return message.replace(tmp, str(kept)) if tmp in message else f"{message} (logs: {kept})"


def transcribe(config, media, low_priority=False):
    """Run transcribe-media on `media`, returning (result, engine, model).

    Output goes to a temporary directory: derived formats are regenerated on
    demand and never stored, and the media directories stay clean. `low_priority`
    starts it below normal: the transcribe stage in normal gear.
    """
    with tempfile.TemporaryDirectory(prefix="steno-") as tmp:
        # A string is the whole command; a list lets the config name an
        # interpreter. Windows needs the list form: CreateProcess does not
        # consult file associations, so a bare .py or .sh path cannot be
        # executed the way a shebang handles it on macOS.
        launcher = config["transcribe_media"]
        launcher = [launcher] if isinstance(launcher, str) else list(launcher)
        command = launcher + [str(media), "--format", "json", "--output-dir", tmp]
        if config.get("language"):
            command += ["--language", config["language"]]
        if config.get("model"):
            command += ["--model", config["model"]]
        preexec_fn, creationflags = child_priority(low_priority)
        try:
            # encoding, not text=True: text= decodes with the locale encoding,
            # cp1252 on the PC, and transcribe-media's output carries whatever
            # characters the recording contains. A byte outside cp1252 raises in
            # subprocess's reader thread, which silently leaves that stream None
            # instead of propagating — the failure then surfaces as a TypeError
            # somewhere downstream. transcribe-media speaks UTF-8; say so.
            run = subprocess.run(command, capture_output=True,
                                 encoding="utf-8", errors="replace",
                                 env={**os.environ, **config.get("env", {})},
                                 timeout=config.get("transcribe_timeout_seconds", 7200),
                                 preexec_fn=preexec_fn, creationflags=creationflags)
        except subprocess.TimeoutExpired:
            # Without this a wedged call blocks forever, and because the
            # scheduler will not start a second sweep while one runs, one stuck
            # file silently stops the whole daemon. A macOS launchd agent
            # blocked by Full Disk Access hangs in open() exactly like this.
            raise TranscriptionFailed(
                f"timed out after {config.get('transcribe_timeout_seconds', 7200)}s "
                "(if running as a daemon, check Full Disk Access — see docs/GOTCHAS.md)")
        if run.returncode != 0:
            tail = [ln for ln in run.stderr.strip().splitlines() if ln.strip()]
            raise TranscriptionFailed(keep_logs(tmp, media, tail[-1] if tail else
                                                "transcribe-media failed"))
        produced = Path(tmp) / f"{Path(media).stem}.json"
        if not produced.is_file():
            raise TranscriptionFailed(f"no json produced for {media}")
        result = json.loads(produced.read_text(encoding="utf-8"))
    found = OK_HEADER.search(run.stderr)
    engine, model = (found.group(1), model_name(found.group(2))) if found else ("unknown", "unknown")
    return result, engine, model



def voice_pass(repo, config, limit=None, state=None):
    """Voice groups for transcribed records, newest first (docs/SPEAKERS.md#voice-groups).

    Names no one: it adds groups and suggestions, and a human names groups in review. One
    recording per sweep by default, since DiariZen takes minutes of GPU. A recording it
    fails on is set aside in this machine's state rather than retried every sweep (a GPU
    job retried each minute is the machine-freezing loop the gears exist to prevent);
    `steno retry` does not clear it, deleting `voices_failed` from .steno-state.json does.
    """
    from . import browse                              # here: browse imports report imports this
    try:
        from . import voices
    except ImportError as exc:
        log(f"voice pass skipped — missing dependency ({exc})")
        return 0
    machine = machine_id()
    state = load_state(repo) if state is None else state   # the sweep's own: it saves it after
    failed = state.setdefault("voices_failed", {})
    budget = limit if limit is not None else SPEAKERS_PER_SWEEP
    done = 0
    newest = sorted((records_dir(repo) / machine).rglob("*.json"),
                    key=lambda p: browse.recorded_at(str(p)) or "", reverse=True)   # across roots
    for record in newest:
        if done >= budget:
            break
        if not runs_now("speaker-diarization", repo):
            log("speaker-diarization is off or paused on battery — stopping the voice pass")
            break
        rel = str(record.relative_to(records_dir(repo)))
        if rel in failed:
            continue
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if "voice_pass" in data or data.get("media") != "present" or not data.get("segments"):
            continue
        media = media_for_record(repo, record, machine)
        if media is None or not media.exists():
            continue
        try:
            out = voices.analyze(media, record, repo, config)
        except voices.Busy as why:
            log(f"voice pass paused — {why}")
            break
        except Exception as exc:                      # one bad file must not stop the pass
            if not media.exists():                    # moved away mid-pass: its new home groups it
                log(f"voice pass skipped {media.name} — it moved while being grouped")
                continue
            failed[rel] = f"{type(exc).__name__}: {exc}"[:300]
            save_state(state, repo)
            log(f"voice pass failed on {media.name}, set aside: {failed[rel]}")
            continue
        groups = len(out["voice_groups"])
        commit(repo, [record], f"voices: {media.name} ({groups} groups)")
        log(f"voices {media.name}: {groups} groups")
        done += 1
    return done


def diarize(repo, config, limit=None, state=None):
    """The speaker-diarization stage: only where config points at a DiariZen install
    ("diarizen") and its gear lets it run now. The last thing a sweep runs, so normal gear
    can lower the whole process here, and DiariZen's subprocess inherits it."""
    if not config.get("diarizen") or not runs_now("speaker-diarization", repo):
        return 0
    if gear("speaker-diarization", repo) == "normal":
        lower_priority()
    return voice_pass(repo, config, limit=limit, state=state)


# How many transcription timings the state keeps for `status`'s pace.
TIMINGS_KEPT = 20


def sweep(repo=REPO, limit=None):
    """One pass: reconcile absences, then transcribe what is ready.

    Concurrency 1 is structural — this processes one file at a time and the
    scheduler (launchd / Task Scheduler) will not start a second copy while
    this one runs.
    """
    config = load_config(repo)
    machine = config["machine"]
    state = load_state(repo)
    now = time.time()
    # Only a sweep that died mid-file leaves this behind; no sweep is running now.
    if state.pop("processing", None):
        save_state(state, repo)

    # `steno retry` cannot clear the ledger itself without racing this function,
    # so it drops a sentinel and we do it here, where nothing else is writing.
    # The sentinel names the files to requeue, one per line; empty means all of them.
    # Taken first (a rename), then read: a retry asked for while this reads it lands in a
    # new sentinel for the next sweep instead of being deleted unread. A taken one left by
    # a sweep that died here is finished now.
    taken = repo / (RETRY_FILE + ".taken")
    if (repo / RETRY_FILE).exists() and not taken.exists():
        os.replace(repo / RETRY_FILE, taken)
    if taken.exists():
        wanted = read_lines(taken)
        failed = state.setdefault("failed", {})
        cleared = [p for p in (wanted or list(failed)) if failed.pop(p, None) is not None]
        save_state(state, repo)
        taken.unlink()
        log(f"retry requested — cleared {len(cleared)} set-aside file(s)")
    # A failure whose path is ignored now (an AppleDouble file, or a pattern added since)
    # is no failure: discovery will never offer it again, so it would sit there forever.
    patterns = ignore_patterns(config, repo)
    moot = [p for p in state.get("failed", {}) if is_ignored(p, patterns)]
    if moot:
        for path in moot:
            del state["failed"][path]
        save_state(state, repo)
        log(f"dropped {len(moot)} ignored path(s) from the failure ledger")

    # A scheduler starts this with a minimal PATH, and a package upgrade can
    # leave the binaries present but unloadable. Either way, stop the whole
    # sweep: without this every file fails identically and the three-attempt cap
    # quietly condemns the entire backlog. See docs/GOTCHAS.md.
    fault = toolchain_fault()
    if fault:
        log(f"{fault} — sweeping nothing rather than blaming the recordings")
        return 0

    # git refuses to commit while paths are unmerged, so transcribing now would
    # burn GPU and record nothing. Say so and wait; `steno sync` clears this.
    if wedged(repo):
        log("repo is mid-merge — nothing can be committed. Skipping the sweep; "
            "`steno sync` will clear it (see docs/GOTCHAS.md)")
        return 0

    if not runs_now("transcribe", repo):
        log(f"transcribe is {'off' if gear('transcribe', repo) == 'off' else 'paused on battery'}"
            " — nothing transcribed")
        state["last_sweep"] = now
        save_state(state, repo)
        diarize(repo, config, limit=limit, state=state)    # its own gear: it may be in turbo
        return 0

    gone = unreachable_roots(config)
    if gone:
        log(f"root not readable, leaving its records alone: {', '.join(gone)}")
    mark_absent(repo, machine, state, skip_roots=gone)
    # Stamped now, not at the end: a pass over a real backlog runs for hours,
    # and a status that still reads "never" while the daemon is mid-transcription
    # is exactly the kind of misleading display this project keeps getting bitten by.
    state["last_sweep"] = now
    save_state(state, repo)

    ignored_hashes = set(ignore_lines(repo, IGNORE_SHA_FILE))
    known_hashes = hash_index(repo)
    # After absences are settled: anything of mine that is gone but provably
    # still exists elsewhere is a move, not a loss.
    consolidate(repo, machine, known_hashes)
    failed = state.setdefault("failed", {})
    stuck = set_aside(state)
    processed = 0
    seen = have = 0
    discovered = set()
    pending = state["pending"]
    for media in discover(config, repo):
        discovered.add(str(media))
        # Some files fail every single time — a recording with no audio track,
        # for one. They are neither work to do nor work done, so they stay out
        # of `seen` entirely rather than inflating the backlog this pass emits.
        if str(media) in stuck:
            pending.pop(str(media), None)
            continue
        seen += 1
        if limit is not None and processed >= limit:
            break
        if record_path(repo, machine, media).exists():
            pending.pop(str(media), None)
            have += 1
            continue
        status = readiness(media, state, now)
        if status == "waiting":
            continue

        digest = sha256_file(media)
        if digest in ignored_hashes:
            continue

        # Same bytes, already transcribed — on this machine or the other one.
        # Copy the transcript rather than spending minutes of GPU reproducing it.
        known = next((k for k in known_hashes.get(digest, [])
                      if (records_dir(repo) / k).is_file()), None)
        if known:
            adopt(repo, machine, media, digest, known, status)
            state["pending"].pop(str(media), None)
            save_state(state, repo)
            processed += 1
            log(f"adopted {media} (already transcribed)")
            continue

        # What `steno status` shows as now-processing: a file can take an hour.
        state["processing"] = {"path": str(media), "since": time.time()}
        save_state(state, repo)
        started = time.monotonic()
        try:
            result, engine, model = transcribe(config, media,
                                               gear("transcribe", repo) == "normal")
            # A silent or audio-less recording comes back without `segments`, and
            # trim() indexes that key directly. Raising here routes it through the
            # retry/set-aside path below (exit 5, "no audio track") instead of a
            # KeyError escaping sweep() and killing the whole pass — one bad file
            # used to stall every recording behind it.
            if "segments" not in result or "text" not in result:
                raise TranscriptionFailed(
                    "engine returned no segments — no audio track, or silence")
        except TranscriptionFailed as failure:
            state.pop("processing", None)
            entry = failed.setdefault(str(media), {"count": 0})
            entry["count"] += 1
            entry["error"] = str(failure)
            entry["at"] = time.time()
            give_up = " — giving up" if entry["count"] >= MAX_ATTEMPTS else ""
            log(f"FAILED ({entry['count']}/{MAX_ATTEMPTS}){give_up} {media}: {failure}")
            save_state(state, repo)
            continue
        failed.pop(str(media), None)
        # Wall-clock seconds of the last few transcriptions: the only honest basis
        # for an ETA. Machine-local scratch, like the rest of this file.
        state["timings"] = [*state.get("timings", []),
                            round(time.monotonic() - started, 1)][-TIMINGS_KEPT:]

        record = trim(result, sha256=digest,
                      media="unfinalized" if status == "unfinalized" else "present",
                      engine=engine, model=model)
        try:
            record["capture"] = capture.assess(media)
        except Exception as exc:             # a probe must never cost a transcript
            log(f"capture check failed on {media.name}: {type(exc).__name__}: {exc}")
        target = record_path(repo, machine, media)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        relative = relpath_of(repo, target)
        index = remember_hash(repo, machine, digest, relative)
        known_hashes[digest] = sorted(set(known_hashes.get(digest, []) + [relative]))
        commit(repo, [target, index], f"transcribe: {Path(media).name}")
        state["pending"].pop(str(media), None)
        state.pop("processing", None)
        save_state(state, repo)
        processed += 1
        log(f"recorded {media}")

        if not runs_now("transcribe", repo):
            log("transcribe is off or paused on battery now — stopping")
            break
    else:
        # A full pass saw every file there is. Anything still pending that it did not
        # find has moved, been deleted or been ignored since: waiting for it to finish
        # writing would wait forever, and `status` would count it as "waiting" forever
        # (555 such entries on the PC, 2026-09-26). Roots that could not be read this
        # pass keep theirs — their files were not looked for, not found missing.
        for key in [k for k in pending if k not in discovered
                    and not any(_under(k, root) for root in gone)]:
            del pending[key]

    # Second pass: voice groups for records that have text but none yet. Runs AFTER
    # transcription, never instead of it — the catalog's job is the verbatim record, and a
    # missing optional dependency must not cost a transcript. Gated on config so a machine
    # without DiariZen simply skips it.
    diarize(repo, config, limit=limit, state=state)

    state["last_sweep"] = time.time()
    save_state(state, repo)
    # Publish the backlog depth this pass just measured, so the other machine can
    # answer "how much is left?" without walking roots it cannot reach.
    if limit is None and seen:
        commit(repo, publish_progress(repo, machine, have + processed,
                                      max(0, seen - have - processed)),
               f"progress: {machine} {have + processed} done, "
               f"{max(0, seen - have - processed)} queued")
    return processed

