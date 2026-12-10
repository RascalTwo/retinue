#!/usr/bin/env python3
"""The voice library, and the audio and embedding helpers the voice pass and review share.
See docs/SPEAKERS.md.

Nothing here names a speaker. steno.voices groups a recording's voices and suggests names
from this library; a human names them in review (steno.review), which is the only way a
voiceprint enters the library: from a clip the reviewer heard.

Kept apart from the rest of the steno package, which is pure stdlib on purpose: this needs
numpy and sherpa-onnx (the `speakers` extra), imported lazily inside the functions that use
them, so transcription never breaks when they are absent.
"""
import json
import re
import subprocess
import time
from pathlib import Path

from . import labels
from .formats import speaker_of
from .paths import atomic_write, data_root, media_for_record, records_dir, relpath_of
from .state import machine_id

MODEL_DIR = Path.home() / ".steno" / "models"
MODEL = MODEL_DIR / "eres2net.onnx"
MODEL_URL = ("https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/"
             "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx")


def _np():
    import numpy as np
    return np


# --- audio ----------------------------------------------------------------------

def audio_tracks(path):
    """[index] of every audio stream"""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a",
                          "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.split()
    return [int(x.strip(",")) for x in out if x.strip(",").isdigit()]


def read_track(path, index, start=None, dur=None):
    """mono 16k float32 of one audio stream"""
    np = _np()
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", str(start)]
    cmd += ["-i", str(path), "-map", f"0:{index}"]
    if dur is not None:
        cmd += ["-t", str(dur)]
    cmd += ["-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


# --- voiceprints ----------------------------------------------------------------
# 3D-Speaker ERes2Net, chosen by a bake-off on this catalog's own recordings rather than
# by VoxCeleb EER, which ranked the models almost in reverse here (docs/SPEAKERS.md).

def extractor():
    import sherpa_onnx
    if not MODEL.exists():
        raise SystemExit(
            f"speaker model missing at {MODEL}\n"
            f"  mkdir -p {MODEL_DIR} && curl -L -o {MODEL} '{MODEL_URL}'")
    return sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=4))


MIN_RMS = 0.005


def embed(ex, pcm):
    """A unit voiceprint of `pcm`, or None for under a second or near silence."""
    np = _np()
    if len(pcm) < 16000 or float(np.sqrt((pcm ** 2).mean())) < MIN_RMS:
        return None
    s = ex.create_stream()
    s.accept_waveform(16000, pcm)
    s.input_finished()
    if not ex.is_ready(s):
        return None
    v = np.array(ex.compute(s), dtype=float)
    n = np.linalg.norm(v)
    return (v / n) if n else None


# --- names ----------------------------------------------------------------------

PLACEHOLDER = re.compile(r"Unnamed voice (\d+|[A-Z][a-z]+)")
# Distinct, easy to tell apart by ear and eye, in order: the first unused is given next. The
# "Unnamed voice" prefix is what marks them, so they can never pass for a colleague's name.
PLACEHOLDER_NAMES = (
    "Agnes", "Boris", "Clara", "Dmitri", "Edith", "Felix", "Greta", "Hugo", "Ingrid", "Jasper",
    "Kira", "Leopold", "Mabel", "Nikolai", "Olive", "Pavel", "Quinn", "Rosalind", "Silas",
    "Tamsin", "Ulrich", "Vera", "Wendell", "Xenia", "Yusuf", "Zelda", "Ansel", "Beatrix",
    "Cosmo", "Delphine", "Ezra", "Florian", "Gwendolyn", "Hector", "Isolde", "Juniper",
    "Kasimir", "Lavinia", "Magnus", "Nell", "Otto", "Philippa", "Rufus", "Sabine", "Thaddeus",
    "Una", "Viggo", "Winifred", "Xavier", "Ysolde")


def is_placeholder(name):
    """A name steno made up for a voice nobody could name yet ("Unnamed voice Agnes", or the
    older "Unnamed voice 3"): a real person in the library, renamed once someone knows who
    they are."""
    return bool(PLACEHOLDER.fullmatch(str(name)))


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"


def name_key(name):
    """A name with case, spaces and punctuation gone: "roe,  RICK" matches "Roe, Rick"."""
    return re.sub(r"[\W_]+", "", str(name).casefold())


def name_keys(name):
    """name_key of both orders a name is written in: "Last, First" and "First Last" are
    one person."""
    name = str(name).strip()
    if "," in name:
        last, _, first = name.partition(",")
        other = f"{first.strip()} {last.strip()}"
    else:
        *first, last = name.split() or [""]
        other = f"{last}, {' '.join(first)}"
    return {name_key(name), name_key(other)}


# --- the profile library --------------------------------------------------------
# Lives in the data repo, so it syncs between machines over the existing git transport and
# every change is reviewable and revertible. A voiceprint is 192 floats.
#
# One file per person PER MACHINE, profiles/<slug>/<machine>.json, for the same reason as
# hashes/<machine>.json: a machine writes only its own files, so two machines enrolling the
# same person never edit one file and git never conflicts inside it. load_profiles unions
# them. A profile is a SET of voiceprints, never one averaged centroid: the same person over
# a conference codec and over a room mic are genuinely different recordings.

def profiles_dir(repo):
    return data_root(repo) / "profiles"


def profile_path(repo, name, machine=None):
    """This machine's file for a person."""
    return profiles_dir(repo) / slug(name) / f"{machine or machine_id()}.json"


def _span(v):
    f = v.get("from")
    return (f["recording"], f["start"], f["end"]) if f else None


def _union(into, prof):
    """Add prof's aliases and voiceprints to `into`, once per span."""
    into["aliases"] += [a for a in prof.get("aliases", [])
                        if a not in into["aliases"] and a != into["name"]]
    have = {_span(v) for v in into["voiceprints"]} - {None}
    for v in prof.get("voiceprints", []):
        if _span(v) is None or _span(v) not in have:
            into["voiceprints"].append(v)
            have.add(_span(v))
    return into


def load_profiles(repo):
    """slug -> {name, aliases, voiceprints}: every machine's file for a person unioned
    (this machine's first, so its spelling names the person), voiceprints once per span,
    and a person renamed away — whose name is now someone's alias — folded into them."""
    d = profiles_dir(repo)
    if not d.exists():
        return {}
    mine = machine_id()
    out = {}
    for f in sorted(d.glob("*/*.json"), key=lambda f: (f.stem != mine, str(f))):
        try:
            prof = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        _union(out.setdefault(f.parent.name, {"name": prof.get("name"), "aliases": [],
                                              "voiceprints": []}), prof)
    renamed = {a: k for k, p in out.items() for a in p["aliases"]}
    for key in list(out):
        into = renamed.get(out[key]["name"])
        if into and into != key and into in out:
            _union(out[into], out.pop(key))
    return out


def save_profile(repo, prof):
    """Write this machine's file for prof["name"]."""
    atomic_write(profile_path(repo, prof["name"]),
                 json.dumps(prof, ensure_ascii=False, sort_keys=True))


def own_profile(repo, name):
    """This machine's file for a person as stored, or a new empty profile."""
    path = profile_path(repo, name)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "name": name, "aliases": [], "voiceprints": []}


def add_voiceprints(prof, vectors, source, condition):
    """Add voiceprints to a profile dict in memory; a span already in it is skipped, so a
    retried review commit cannot double-weight one clip. `source`: {recording: the media's
    file name, record: its record's path relative to records/, spans}."""
    where = {"recording": source["recording"],
             **({"record": source["record"]} if source.get("record") else {})}
    fresh = {"name": prof["name"], "aliases": [], "voiceprints": [
        {"vec": [round(float(x), 5) for x in v], "condition": condition,
         "from": {**where, "start": a, "end": b}}
        for v, (a, b) in zip(vectors, source["spans"])]}
    return _union(prof, fresh)


def locked():
    """The one lock every writer of this machine's profile files and overlay holds around
    its read, union and write: review's (review._locked), so a rename never loses what a
    review commit wrote meanwhile, nor it the rename's."""
    from . import review
    return review._locked()


def _media_path_for(repo, record):
    """records/<machine>/<mirrored media path>.json -> the media file it describes."""
    try:
        machine = record.relative_to(records_dir(repo)).parts[0]
        return media_for_record(repo, record, machine)
    except (ValueError, IndexError):
        return None


def rename(repo, old, new, apply=True):
    """Rename a person everywhere. Returns what changed (or would, when apply is False),
    with `files`: every path it wrote or deleted, for the caller to commit.

    Nothing another machine owns is edited (docs/DESIGN.md#identity). The rename is an
    alias in this machine's overlay (labels.py), which every reader applies to every label
    on any machine's records. This machine's profile file for the old name moves under the
    new one, keeping the old as an alias, so another machine's files for the old name fold
    into it on load.
    """
    with locked():
        return _rename(Path(repo), old, new, apply)


def _rename(repo, old, new, apply):
    changed = {"records": 0, "segments": 0, "profiles": 0, "files": []}
    src, dst = profile_path(repo, old), profile_path(repo, new)
    moving = src.exists() and src != dst
    if moving or dst.exists() or (profiles_dir(repo) / slug(old)).is_dir():
        prof = own_profile(repo, new)
        if moving:
            _union(prof, json.loads(src.read_text(encoding="utf-8")))
        prof["name"] = new
        prof["aliases"] = [a for a in prof["aliases"] if a != new]
        if old != new and old not in prof["aliases"]:
            prof["aliases"].append(old)
        if apply:
            save_profile(repo, prof)
            if moving:
                src.unlink()
            changed["files"] += [dst, *([src] if moving else [])]
        changed["profiles"] = 1

    overlay = labels.load(repo)
    for rec in sorted(records_dir(repo).rglob("*.json")):
        rel = relpath_of(repo, rec)
        raw = rec.read_bytes()
        if old.encode("utf-8") not in raw and rel not in overlay["records"]:
            continue
        try:
            data = labels.join(json.loads(raw), rel, overlay)
        except ValueError:
            continue
        hit = sum((speaker_of(seg) or {}).get("name") == old for seg in data.get("segments", []))
        if hit:
            changed["records"] += 1
            changed["segments"] += hit
    if apply:
        own = labels.read(repo)
        own["aliases"][old] = {"name": new, "at": time.time()}
        labels.write(repo, own)
        changed["files"].append(labels.path(repo))
    return changed


def people(repo):
    """Everyone in the profile library, as the People screen lists them (the API's Person),
    by name. `voiceprints` is the union load_profiles makes (once per span); `machines`
    counts each machine's own file, and a name renamed away counts toward the person it was
    folded into."""
    merged = load_profiles(repo)
    out = {k: {"name": p.get("name") or k, "aliases": p["aliases"],
               "voiceprints": len(p["voiceprints"]), "machines": {}}
           for k, p in merged.items()}
    folded = {a: k for k, p in merged.items() for a in [p.get("name"), *p["aliases"]] if a}
    d = profiles_dir(repo)
    for f in sorted(d.glob("*/*.json")) if d.is_dir() else []:
        try:
            prof = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        key = f.parent.name if f.parent.name in out else folded.get(prof.get("name"))
        if key in out:
            counts = out[key]["machines"]
            counts[f.stem] = counts.get(f.stem, 0) + len(prof.get("voiceprints", []))
    return sorted(out.values(), key=lambda p: p["name"].casefold())
