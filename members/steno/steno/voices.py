"""Voice groups: who spoke together, never who they are. See docs/SPEAKERS.md#voice-groups.

The speaker pass, version 2. DiariZen sorts one recording's speech into groups, one per
voice; the voice library suggests a name for each group; a human names them in review.
Audio only, by decision: one mono mix of every track, no video names, no mic rule.

**Nothing here writes a `speaker`.** A group and its suggestion are hints for review. A
name exists only once a person gives it, which is why misattribution can come only from
review and not from this pass. Measured on the gold set
(experiments/speakers/bakeoff_2026_10): about one group per person, 0.12% of speech in a
group with someone else, and every one of those lines in crosstalk, which is what
`voice_alone` flags.

DiariZen needs torch and its own Python, so it runs as a subprocess
(workers/diarize.py, under the interpreter in config "diarizen"). The rest needs numpy and
sherpa-onnx, like steno.speakers, and imports them lazily.
"""
import fnmatch
import json
import os
import subprocess
import tempfile
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

from . import speakers
from .paths import REPO, atomic_write, relpath_of

SECOND_GROUP = 0.10     # a line a second group covers this share of is reviewed on its own. On the
                        # gold set this flags 7.7% of lines and catches all 4 misattributed ones;
                        # 20% caught them too at 4.0%, and adding "under 3 s" flagged 31% for nothing
SUGGEST_SCORE = 0.63    # top-3-mean cosine to a person's voiceprints (bake-off: 0 wrong of 12)
SUGGEST_MARGIN = 0.15   # over the runner-up person
TOP_K = 3               # a person is scored by their 3 nearest voiceprints, so a large profile
                        # does not give a stranger more chances to land near one by luck
SESSION_SCORE = 0.50    # against voices named in the same recording's review: same room, same
                        # codec, same day, so scores run lower and the lead is what tells.
                        # Leave-one-out over Joseph's first 22 named lines (2026-10-17): 0.63
                        # suggested 12 and 0.50 suggested 16, both with 0 wrong.
CLIPS = 5               # clips a reviewer hears per group: 5 spread clips caught every impure group
CLIP_MIN_S = 2.5        # clips are picked from lines at least this long when a group has enough:
                        # "Yeah." is too little to tell one voice from another by ear
SCREEN_AGREE = 2        # frames that must name one person for an on-screen hint, and with 2/3 of
SCREEN_SHARE = 2 / 3    # the frames that named anyone: 10 right, 0 wrong, 5 held back on 15 unseen
                        # people (Meet calls, qwen3.5:9b, 2026-10-18; spk-frame-speaker-hint)
SCREEN_PROMPT = (
    "This is a screenshot of a computer screen. If a video call (Google Meet, Zoom, Webex, Teams, Slack) is visible, "
    "which participant is speaking right now? Look only at the video tiles: the boxes showing a person's camera or "
    "initial, with their name on the tile. The speaking tile is marked by a coloured border or glow around that tile, or "
    "an animated sound or voice icon on it. Text anywhere else does not say who is speaking: ignore the "
    "\"Name (Presenting)\" or \"is presenting\" label, chat and notification pop-ups, browser tabs and window titles. "
    "Ignore the tile labelled You and the small self-view. If no tile is marked, the speaker is null. Reply as JSON: "
    '{"call_visible": true|false, "speaker": "the name on the marked tile, or null"}')
WORKER = REPO / "workers" / "diarize.py"


def turns_cache(rel):
    """Where DiariZen's raw turns for a record are kept, machine-local and out of the data
    repo (thousands of numbers per hour, regenerable at minutes of GPU): enough to re-test
    a grouping or flagging rule without running DiariZen again. ~/.steno/voices/, or
    $STENO_VOICES_DIR."""
    root = Path(os.environ.get("STENO_VOICES_DIR") or Path.home() / ".steno" / "voices")
    return root / (rel.replace("/", "__") + ".turns.json")
VOICE_KEYS = ("voice_group", "voice_alone")  # per segment; a record also gets voice_groups and voice_pass


def mono_wav(media, out):
    """Every audio track summed to 16 kHz mono, as transcription mixes them. The double
    count and the call bleed on the mic cost transcription nothing (2026-10-16), and a
    single mixed channel is the worst case the bake-off measured."""
    tracks = speakers.audio_tracks(media)
    if not tracks:
        raise ValueError(f"{Path(media).name} has no audio")
    inputs = "".join(f"[0:{t}]" for t in tracks)
    graph = (f"{inputs}amix=inputs={len(tracks)}:duration=longest:normalize=0[a]"
             if len(tracks) > 1 else f"{inputs}anull[a]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(media), "-filter_complex", graph,
                    "-map", "[a]", "-ac", "1", "-ar", "16000", str(out)], check=True)
    return out


class Busy(Exception):
    """A program this machine yields its GPU to is running: DiariZen did not run, or was
    stopped. Not a failure of the recording; the next sweep tries again."""


def busy(patterns):
    """The path of the first running program matching one of `patterns` (globs, case
    ignored), else None. The PC's patterns name its game folders: a game must never share
    the GPU with DiariZen (VibeVoice doing so reset the GPU mid-game, 2026-10-16)."""
    if not patterns:
        return None
    if os.name == "nt":
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-Process | Where-Object Path | ForEach-Object Path"],
                             capture_output=True, text=True).stdout
    else:
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if any(fnmatch.fnmatch(line.strip().lower(), p.lower()) for p in patterns):
            return line.strip()
    return None


def read_mix(media, start, dur):
    """float32 16 kHz mono of every track summed, for one span: the audio the groups were
    made from, so a voiceprint enrolled from review matches what the pass compares."""
    np = speakers._np()
    tracks = speakers.audio_tracks(media) or [0]
    inputs = "".join(f"[0:{t}]" for t in tracks)
    graph = (f"{inputs}amix=inputs={len(tracks)}:duration=longest:normalize=0[a]"
             if len(tracks) > 1 else f"{inputs}anull[a]")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(media),
                          "-filter_complex", graph, "-map", "[a]", "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def diarize(wav, config, timeout=7200, poll=10.0):
    """[(start, end, label)] from DiariZen, run by the interpreter config names.

    "diarizen": {"python": ..., "device": "cuda" | "mps" | "cpu", "batch": 8,
    "gpu_share": 0.4, "yield_to": ["*steamapps*", ...]}. gpu_share caps the process's GPU
    memory, so it raises instead of spilling past the card. A program matching yield_to
    stops DiariZen within `poll` seconds (Busy), and one already running means it never
    starts.
    """
    dz = config.get("diarizen") or {}
    if not dz.get("python"):
        raise ValueError('no "diarizen" interpreter in this machine\'s config')
    yield_to = dz.get("yield_to") or []
    if (game := busy(yield_to)):
        raise Busy(f"{game} is running")
    with tempfile.TemporaryDirectory() as tmp:
        out, err = Path(tmp) / "turns.json", Path(tmp) / "stderr.txt"
        with err.open("w") as errf:
            proc = subprocess.Popen(
                [dz["python"], str(WORKER), str(wav), str(out), dz.get("device", "cpu"),
                 str(dz.get("batch", 8)), str(dz.get("gpu_share", 0.4))],
                stdout=subprocess.DEVNULL, stderr=errf)
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                try:
                    proc.wait(timeout=poll)
                    break
                except subprocess.TimeoutExpired:
                    pass
                game = busy(yield_to)
                if game or time.monotonic() > deadline:
                    proc.kill()
                    proc.wait()
                    if game:
                        raise Busy(f"{game} started; DiariZen stopped") from None
                    raise TimeoutError(f"diarizen ran past {timeout}s")
        if proc.returncode:
            raise RuntimeError(f"diarizen failed: {err.read_text()[-500:].strip()}")
        return [tuple(t) for t in json.loads(out.read_text())]


def assign(segments, turns):
    """[(group | None, alone)] per segment. A segment joins the group whose turns overlap it
    most. `alone` sends it to review by itself: a second group covers a real share of it
    (crosstalk, a turn change inside the line), which is where every gold-set
    misattribution sat."""
    turns = sorted(turns)
    out = []
    for seg in segments:
        a, b = float(seg["start"]), float(seg["end"])
        cover = defaultdict(float)
        for s, e, label in turns:
            if s >= b:
                break
            if e > a:
                cover[label] += min(e, b) - max(s, a)
        if not cover:
            out.append((None, False))
            continue
        ranked = sorted(cover.values(), reverse=True)
        second = ranked[1] if len(ranked) > 1 else 0.0
        group = max(cover, key=lambda k: cover[k])
        out.append((group, second >= SECOND_GROUP * (b - a)))
    return out


def top3(vec, profiles):
    """(name, score, margin) of the best person by mean of their TOP_K nearest voiceprints,
    or None for an empty library. margin is None with only one person enrolled."""
    np = speakers._np()
    scored = []
    for key, prof in profiles.items():
        vs = [np.array(p["vec"]) for p in prof.get("voiceprints", [])]
        if not vs:
            continue
        sims = sorted((float(vec @ (v / np.linalg.norm(v))) for v in vs), reverse=True)
        scored.append((sum(sims[:TOP_K]) / len(sims[:TOP_K]), prof.get("name", key)))
    if not scored:
        return None
    scored.sort(reverse=True)
    margin = scored[0][0] - scored[1][0] if len(scored) > 1 else None
    return scored[0][1], scored[0][0], margin


def suggest(vec, profiles, floor=SUGGEST_SCORE, gap=SUGGEST_MARGIN):
    """{name, score, margin} when the library is sure enough to pre-fill a name, else None.
    A single enrolled person has no runner-up to beat, so never clears the margin."""
    best = top3(vec, profiles)
    if best is None:
        return None
    name, score, margin = best
    if score < floor or margin is None or margin < gap:
        return None
    return {"name": name, "score": round(score, 3), "margin": round(margin, 3)}


def scorecard(repo):
    """How well the library knows each person (docs/SPEAKERS.md#scorecard): every voiceprint
    is a line a human named, guessed as `suggest` would from the library without its own
    recording. One row per person: lines, right, unnamed (no confident guess), misnamed (as
    someone else), and wrongly_theirs (other people's lines guessed as them). `testable`
    once they are in 2+ recordings: with one, the held-out library has nothing of theirs."""
    np = speakers._np()
    prints = [(p.get("name") or key, v["from"]["recording"], v["vec"])
              for key, p in speakers.load_profiles(repo).items() for v in p["voiceprints"]
              if (v.get("from") or {}).get("recording")]    # file name: one across a move
    if not prints:
        return []
    who = np.array([p[0] for p in prints], dtype=object)
    rec = np.array([p[1] for p in prints], dtype=object)
    m = np.array([p[2] for p in prints], dtype=float)
    sims = (m / np.linalg.norm(m, axis=1, keepdims=True)) @ (m / np.linalg.norm(m, axis=1, keepdims=True)).T
    names = sorted(set(who), key=str.casefold)
    rows = {n: {"name": n, "recordings": len(set(rec[who == n])), "lines": 0, "right": 0,
                "unnamed": 0, "misnamed": 0, "wrongly_theirs": 0} for n in names}
    for i, (name, recording, _) in enumerate(prints):
        rest = rec != recording
        scored = sorted(((np.sort(sims[i][rest & (who == n)])[-TOP_K:].mean(), n)
                         for n in names if (rest & (who == n)).any()), reverse=True)
        sure = (len(scored) > 1 and scored[0][0] >= SUGGEST_SCORE
                and scored[0][0] - scored[1][0] >= SUGGEST_MARGIN)    # as suggest
        guess = scored[0][1] if sure else None
        row = rows[name]
        row["lines"] += 1
        if guess is None:
            row["unnamed"] += 1
        elif guess == name:
            row["right"] += 1
        else:
            row["misnamed"] += 1
            rows[guess]["wrongly_theirs"] += 1
    return sorted(({**r, "testable": r["recordings"] > 1} for r in rows.values()),
                  key=lambda r: (-r["lines"], r["name"].casefold()))


def spread(vecs, times, k=CLIPS):
    """Indices of k clips as unlike each other as possible, in voice and in time: the
    farthest-point pick that caught every impure gold-set group with 5 clips, where random
    clips caught 79%."""
    np = speakers._np()
    n = len(vecs)
    if n <= k:
        return list(range(n))
    V, T = np.array(vecs), np.array(times)
    D = 1 - V @ V.T
    D = D / max(float(D.max()), 1e-6) + 0.5 * np.abs(T[:, None] - T[None, :]) / max(float(np.ptp(T)), 1e-6)
    chosen = [int(np.argmin(np.abs(T - np.median(T))))]
    dmin = D[chosen[0]].copy()
    while len(chosen) < k:
        j = int(np.argmax(dmin))
        chosen.append(j)
        dmin = np.minimum(dmin, D[j])
    return sorted(chosen)


def group(record, turns, pcm, ex, profiles):
    """Write the groups onto `record` (in place) and return it. Segments get `voice_group`
    (V1 is the group with the most speech) and, when it applies, `voice_alone`; the record
    gets `voice_groups` with each group's size, its review clips and any suggestion. A line
    reviewed alone keeps the group it leaned to but is left out of that group's clips,
    size and voiceprint. Speaker labels are not touched."""
    np = speakers._np()
    segs = record.get("segments") or []
    picks = assign(segs, turns)
    secs = defaultdict(float)
    for seg, (g, alone) in zip(segs, picks):
        if g is not None:
            secs[g] += 0.0 if alone else seg["end"] - seg["start"]
    name = {g: f"V{n}" for n, g in enumerate(sorted(secs, key=lambda g: -secs[g]), 1)}
    members = defaultdict(list)
    for i, (seg, (g, alone)) in enumerate(zip(segs, picks)):
        for key in VOICE_KEYS:
            seg.pop(key, None)
        if g is None:
            continue
        seg["voice_group"] = name[g]
        if alone:
            seg["voice_alone"] = True
        else:
            members[name[g]].append(i)
    groups = {}
    for g in name.values():
        idx, vecs = [], []
        for i in members[g]:
            v = speakers.embed(ex, pcm[int(segs[i]["start"] * 16000):int(segs[i]["end"] * 16000)])
            if v is not None:
                idx.append(i)
                vecs.append(v)
        long_ = [j for j, i in enumerate(idx) if segs[i]["end"] - segs[i]["start"] >= CLIP_MIN_S]
        pool = long_ if len(long_) >= CLIPS else list(range(len(idx)))
        picks = spread([vecs[j] for j in pool], [segs[idx[j]]["start"] for j in pool]) if pool else []
        entry = {"segments": len(members[g]),
                 "seconds": round(sum(segs[i]["end"] - segs[i]["start"] for i in members[g]), 1),
                 "clips": sorted(idx[pool[k]] for k in picks)}
        if vecs:
            c = np.mean(vecs, 0)
            hint = suggest(c / np.linalg.norm(c), profiles)
            if hint:
                entry["suggestion"] = hint
        groups[g] = entry
    record["voice_groups"] = groups
    return record



def frame_jpg(media, at):
    """One video frame of `media` at `at` seconds as JPEG bytes, or None (no video there)."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at:.2f}", "-i", str(media), "-frames:v", "1",
                          "-q:v", "2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True)
    return out.stdout or None


def ask_screen(jpg, vision):
    """The name on the call's highlighted tile, by a vision model under Ollama (config
    "vision": {"model", "host"}), or None: no call, no tile marked, or the model unreachable."""
    import base64
    body = {"model": vision["model"], "prompt": SCREEN_PROMPT, "images": [base64.b64encode(jpg).decode()],
            "format": "json", "stream": False, "think": False, "options": {"temperature": 0}}
    req = urllib.request.Request(vision.get("host", "http://localhost:11434") + "/api/generate",
                                 json.dumps(body).encode(), {"content-type": "application/json"})
    try:
        answer = json.loads(json.load(urllib.request.urlopen(req, timeout=300))["response"])
    except (OSError, ValueError, KeyError):
        return None
    name = answer.get("speaker") if isinstance(answer, dict) and answer.get("call_visible") else None
    name = name.strip().rstrip(".…").strip() if isinstance(name, str) else ""
    return name if name.casefold() not in ("", "null", "none", "unknown") else None


def screen_hints(media, record, config, frame=None, ask=None):
    """Add `on_screen` to each voice group the library could not name, from the call on screen
    (docs/SPEAKERS.md#on-screen-hints): a frame at each of the group's clips, the vision model
    asked which tile is highlighted, and a name kept when SCREEN_AGREE frames agree and hold
    SCREEN_SHARE of the answers. Only where config has "vision". A hint, like a suggestion:
    nothing here writes a speaker. `frame(media, at)` and `ask(jpg, vision)` are test seams."""
    vision = config.get("vision") or {}
    if not vision.get("model"):
        return record
    frame, ask = frame or frame_jpg, ask or ask_screen
    yield_to = (config.get("diarizen") or {}).get("yield_to") or []
    segs, groups = record.get("segments") or [], record.get("voice_groups") or {}
    hints = {}
    for g, entry in groups.items():
        entry.pop("on_screen", None)
        if entry.get("suggestion"):
            continue
        said = []
        for i in entry.get("clips", []):
            if busy(yield_to):
                return record       # shortcut: a game mid-pass leaves this recording unhinted until a regroup
            jpg = frame(media, (segs[i]["start"] + segs[i]["end"]) / 2)
            name = ask(jpg, vision) if jpg else None
            if name:
                said.append(name)
        top, n = Counter(said).most_common(1)[0] if said else (None, 0)
        if n >= SCREEN_AGREE and n >= SCREEN_SHARE * len(said):
            hints[g] = {"name": top, "frames": len(entry.get("clips", [])), "agree": n}
    # One person is one voice group: a name on two groups, or on a group the library named, was
    # a misread on one of them (the recorder's own lines read as the person on screen).
    taken = Counter(h["name"].casefold() for h in hints.values())
    taken.update((e.get("suggestion") or {}).get("name", "").casefold() for e in groups.values())
    for g, h in hints.items():
        if taken[h["name"].casefold()] == 1:
            groups[g]["on_screen"] = h
    return record


class RecordChanged(Exception):
    """A record changed under the pass, other than by a human label."""


def _bare(raw):
    """A record without what this pass writes: the part that must not change while
    DiariZen runs, or writing would undo it."""
    data = json.loads(raw)
    for key in ("voice_groups", "voice_pass"):
        data.pop(key, None)
    data["segments"] = [{k: v for k, v in seg.items() if k not in VOICE_KEYS}
                        for seg in data.get("segments") or []]
    return data


def analyze(media, record_path, repo, config, factory=None, diarizer=None, now=None, reuse=False):
    """The pass over one recording: mix, DiariZen, groups, suggestions, on-screen hints.
    Returns the record. `reuse` takes DiariZen's turns from the cache when it has them (a
    regroup after a grouping or clip rule changed, in seconds instead of minutes of GPU).
    `factory` makes the embedding extractor and `diarizer(wav, config)` the turns; both are
    seams for tests."""
    import datetime
    speakers._np()          # a missing extra says so now, not after minutes of DiariZen
    media, record_path = Path(media), Path(record_path)
    raw = record_path.read_bytes()
    # The record as stored, not with the overlays joined: human labels live in each
    # machine's overlay (labels.py) and this pass never moves them into the record.
    as_read, record = _bare(raw), json.loads(raw)
    with tempfile.TemporaryDirectory() as tmp:
        wav = mono_wav(media, Path(tmp) / "mix.wav")
        cache = turns_cache(relpath_of(repo, record_path))
        cached = reuse and cache.is_file()
        turns = ([tuple(t) for t in json.loads(cache.read_text())] if cached
                 else (diarizer or diarize)(wav, config))
        pcm = speakers.read_track(wav, 0)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps([[round(a, 2), round(b, 2), str(label)] for a, b, label in turns]))
    except OSError:
        pass                                   # a cache: losing it costs a re-run, nothing else
    group(record, turns, pcm, (factory or speakers.extractor)(), speakers.load_profiles(repo))
    screen_hints(media, record, config)
    record["voice_pass"] = {"method": "diarizen-wavlm-large-s80-md-v2 vbx",
                            "at": now or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
                            "groups": len(record["voice_groups"])}
    if not record_path.is_file() or _bare(record_path.read_bytes()) != as_read:
        raise RecordChanged(f"{record_path.name} changed during the voice pass; nothing written")
    atomic_write(record_path, json.dumps(record, ensure_ascii=False))
    return record
