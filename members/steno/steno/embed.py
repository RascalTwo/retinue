"""Keeping recall (members/recall: search by meaning) level with the catalog, in two halves:
`transcripts` (what was said: the steno store) and `frames` (what was on screen: the frames
store), each with its own lock so a long frames backfill never holds up new transcripts.

Each line goes in as "[Name] text" once a person has named its speaker in review, and a
record is put again when its names change, not only its file (the names live in the
overlays, labels.py). Steno pushes; recall stays passive and never reads steno. `sync` asks recall what it holds
(`recall docs`), then puts every record that is new or changed and drops every one that is
gone, so a second run does nothing. That one diff is also the backfill, the retry after a
failed push (Ollama down, the Mac asleep), the rebuild after recall's cache is deleted, and
Each machine puts only its own records (records/<machine>/), into its own recall part; the
other machine's arrive with that machine's part (`recall pull`), so nothing is embedded twice.

Opt-in per machine: the config's "recall" is true (recall beside steno in retinue) or a
path to recall.py. recall runs under uv (it needs numpy); steno itself stays stdlib.

Frames (steno-screen-search): every keyframe of this machine's own recordings, embedded at
640 px; recall drops a frame that means about the same as the last one kept (`--dedupe`),
which is what the frame eval picked (D97), and only the frames it keeps are read for their
text at full size: Apple Vision on the Mac, RapidOCR 3 (English) on CUDA elsewhere (the OCR bakeoff,
22 small-text frames: Apple 31/32 strings, RapidOCR 3 31, RapidOCR 1 26, Windows.Media.Ocr 15, Tesseract 15).
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import labels
from .browse import _walk, recorded_at
from .formats import probable, speaker_label
from .paths import REPO, media_for_record
from .state import load_config, runs_now

STORE = "steno"
FRAMES = "frames"
FRAMES_MODEL = "embeddinggemma-2:440m-q8_0-text-vision"  # recall's VISION_MODEL: images and text in one space
DEDUPE = 0.97  # the frame eval's winner, D97
DROP_BATCH = 200  # docs per `recall drop` call, to keep the argument list sane
PARTS = ("transcripts", "frames")
STAGE = {"transcripts": "embed-transcript", "frames": "embed-frames"}  # each half's gear


def command(repo):
    """How to run recall on this machine, or None where it is not enabled."""
    where = load_config(repo).get("recall")
    if not where:
        return None
    path = REPO.parent / "recall" / "recall.py" if where is True else Path(where).expanduser()
    return [shutil.which("uv") or "uv", "run", "--quiet", "--script", str(REPO / path)]


def _recall(cmd, *args, **kw):
    return subprocess.run([*cmd, *args], check=True, text=True, **kw)


def _names_version(overlay, rel):
    """What a record's names are, for its version: the human decisions every machine made on
    it and the renames that apply, hashed. Empty for a record nobody has named, so the
    catalog's other 7,000 records keep the version they have."""
    entries = overlay["records"].get(rel)
    if not entries:
        return ""
    digest = hashlib.sha1(json.dumps([entries, overlay["aliases"]], sort_keys=True,
                                     default=str).encode("utf-8")).hexdigest()[:12]
    return f":names-{digest}"


def _said(seg, groups=None):
    """A line as recall embeds it: speaker_label's "[Name] " or "[probably Name, unconfirmed] "
    and the text, so a search by meaning or by keyword finds who said it as well as what.
    Verdicts ("[several people] ") are left out: they name no one to search for."""
    sp = seg.get("speaker") or {}
    if not sp.get("name") and (sp or not probable(seg, groups)):
        return seg["text"]
    return speaker_label(seg, groups) + seg["text"].strip()


def sync(repo, cmd, out=sys.stderr):
    """Make recall's steno store match records/ on disk, with the names people gave the lines
    (labels.py). A record is put again when its file changes or its names do. Returns what
    it did."""
    held = json.loads(_recall(cmd, "docs", STORE, capture_output=True).stdout)
    overlay = labels.load(repo)
    mine = load_config(repo)["machine"] + "/"
    seen = {rel: (f"{mtime}:{size}{_names_version(overlay, rel)}", path)
            for rel, (mtime, size, path) in _walk(repo).items() if rel.startswith(mine)}
    # Newest recording first, like the sweep's "order": "newest": a backfill takes hours,
    # and this week's meetings are what someone searches for. Undated paths go last.
    stale = sorted((rel for rel, (version, _) in seen.items()
                    if held.get(rel, {}).get("version") != version),
                   key=lambda rel: recorded_at(rel) or "", reverse=True)
    gone = sorted(held.keys() - seen.keys())
    if stale:
        put = subprocess.Popen([*cmd, "put", STORE], stdin=subprocess.PIPE, text=True)
        assert put.stdin is not None
        for i, rel in enumerate(stale, 1):
            version, path = seen[rel]
            try:
                data = labels.join(json.loads(path.read_text(encoding="utf-8")), rel, overlay)
            except (OSError, ValueError):
                continue  # mid-write or unreadable: the next run sees it again
            segments = data.get("segments") or []
            # A record with no transcript is still put (no chunks), so it is not re-read
            # on every run.
            put.stdin.write(json.dumps({
                "doc": rel, "meta": {"version": version, "recorded": recorded_at(rel)},
                "segments": [{"start": s["start"], "end": s["end"], "text": _said(s, data.get("voice_groups"))} for s in segments],
            }) + "\n")
            if i % 100 == 0:
                print(f"embed: sent {i}/{len(stale)}", file=out, flush=True)
        put.stdin.close()
        if put.wait():
            raise subprocess.CalledProcessError(put.returncode, put.args)
    _drop(cmd, STORE, gone)
    return {"put": len(stale), "dropped": len(gone), "held": len(held)}


def _drop(cmd, store, gone):
    for i in range(0, len(gone), DROP_BATCH):  # never an empty drop: that empties the store
        _recall(cmd, "drop", store, *gone[i:i + DROP_BATCH])


def sync_frames(repo, cmd, out=sys.stderr):
    """Make recall's frames store match this machine's recordings whose video is still here.
    A doc's version is its media's mtime and size: frames don't change when a transcript does."""
    machine = load_config(repo)["machine"]
    held = json.loads(_recall(cmd, "docs", FRAMES, capture_output=True).stdout)
    seen = {}
    for rel, (_, _, path) in _walk(repo).items():
        media = media_for_record(repo, path, machine) if rel.startswith(machine + "/") else None
        try:
            st = media.stat() if media else None
        except OSError:
            st = None  # the video was moved or deleted: its frames go too
        if st:
            seen[rel] = (f"{st.st_mtime_ns}:{st.st_size}", media)
    stale = sorted((rel for rel, (version, _) in seen.items() if held.get(rel, {}).get("version") != version),
                   key=lambda rel: recorded_at(rel) or "", reverse=True)
    done = 0
    for rel in stale:
        if not runs_now("embed-frames", repo):  # a backfill runs for hours: follow a gear change
            print("embed frames: off or paused on battery, stopping", file=out, flush=True)
            break
        version, media = seen[rel]
        with tempfile.TemporaryDirectory(prefix="steno-frames-") as tmp:
            try:
                chunks = _frames(media, Path(tmp))
            except subprocess.CalledProcessError:
                continue  # unreadable now (still being written?): the next run tries again
            doc = {"doc": rel, "chunks": chunks, "meta": {"version": version, "recorded": recorded_at(rel),
                                                           "media": str(media), "machine": machine}}
            _recall(cmd, "put", FRAMES, "--model", FRAMES_MODEL, "--dedupe", str(DEDUPE),
                    "--ocr", json.dumps(ocr_command()), input=json.dumps(doc))
        done += 1
        print(f"embed frames: {done}/{len(stale)} {rel} ({len(chunks)} keyframes)", file=out, flush=True)
    gone = sorted(held.keys() - seen.keys())
    _drop(cmd, FRAMES, gone)
    return {"put": done, "dropped": len(gone), "held": len(held)}


def _frames(media, tmp):
    """Every keyframe, in one decode: full size for OCR, 640 px for the embedding."""
    (tmp / "full").mkdir()
    (tmp / "small").mkdir()
    err = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "info", "-skip_frame", "nokey", "-i", str(media), "-filter_complex",
         "[0:v:0]showinfo,split[a][b];[a]scale='min(2560,iw)':-2[full];[b]scale=640:-2[small]",
         "-map", "[full]", "-fps_mode", "passthrough", "-q:v", "3", str(tmp / "full/%06d.jpg"),
         "-map", "[small]", "-fps_mode", "passthrough", "-q:v", "4", str(tmp / "small/%06d.jpg")],
        capture_output=True, text=True, check=not _audio_only(media)).stderr
    times = [float(t) for t in re.findall(r"pts_time:([0-9.]+)", err)]
    full = sorted((tmp / "full").glob("*.jpg"))
    if len(full) != len(times):
        raise subprocess.CalledProcessError(1, "ffmpeg", stderr=f"{len(full)} frames, {len(times)} times")
    ends = times[1:] + [times[-1] + 8.3] if times else []  # the last frame: about one keyframe interval
    return [{"image": str(tmp / "small" / f.name), "ocr": str(f), "meta": {"start": t, "end": e}}
            for f, t, e in zip(full, times, ends)]


def _audio_only(media):
    """No video stream: put with no chunks, so it isn't tried again every run."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=index",
                            "-of", "csv=p=0", str(media)], capture_output=True, text=True)
    return probe.returncode == 0 and not probe.stdout.strip()


def ocr_command():
    """The command recall runs on kept frames (paths as arguments, {path: text} out)."""
    if sys.platform != "darwin":
        return [shutil.which("uv") or "uv", "run", "--quiet", "--script", str(Path(__file__).with_name("rapid_ocr.py"))]
    src = Path(__file__).with_name("vision_ocr.swift")
    exe = Path.home() / ".cache" / "steno" / "vision_ocr"
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        exe.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["swiftc", "-O", "-o", str(exe), str(src)], check=True, capture_output=True)
    return [str(exe)]


def search(repo, cmd, query, limit):
    """recall's hybrid search over this catalog, as recordings with the passage that matched."""
    hits = json.loads(_recall(cmd, "search", query, "--store", STORE, "-n", str(limit), "--json",
                              capture_output=True).stdout)
    return [{"record": h["doc"], "name": h["doc"].rsplit("/", 1)[-1][: -len(".json")],
             "recorded": h["meta"].get("recorded"), "score": h["score"],
             "start": h["chunk"].get("start"), "text": h["text"]} for h in hits]


def spawn(repo):
    """After a sweep: start `steno embed` and do not wait for it. A slow or dead Ollama must
    never hold up transcription. Each half only when its own stage's gear lets it run now."""
    if command(repo) is None:
        return
    log = (REPO / "daemon" / "embed.log").open("a")
    for part in PARTS:  # each half under its own lock: new transcripts never wait on a frames backfill
        if not runs_now(STAGE[part], repo):
            continue
        subprocess.Popen([sys.executable, str(REPO / "steno.py"), "embed", part], cwd=REPO, stdout=log,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **detached())


def detached() -> dict[str, Any]:
    """Popen options for a child that outlives the sweep: its own session, or on Windows its own
    process group with no console (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)."""
    return {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}


def locked(fn, part="transcripts"):
    """Run fn() unless another embed of this part holds its lock (a backfill runs for hours; the
    sweep starts one a minute). Returns None when it was already running."""
    lock = (REPO / f".steno-embed-{part}.lock").open("a+")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    try:
        return fn()
    finally:
        lock.close()
