"""The one-time sealed test (spk-sealed-test-v2): the shipped pipeline on the two gold
meetings never tuned on, 2026-06-04 and 2026-07-02. Run once, from members/steno:

    STENO_DATA=~/steno-data uv run --locked --extra speakers python experiments/speakers/sealed_2026_10/run.py

steno's own steps (voices.mono_wav, voices.diarize, voices.group) on each meeting's Parakeet
transcript, scored against the gold labels as the bake-off scored the tuning meetings
(../bakeoff_2026_10/common.py). DiariZen's turns are cached, so re-scoring never re-runs it.
Suggestions are scored twice: the live library (Joseph's reviews, ~/steno-data) and one
enrolled from the three tuning meetings, as the bake-off did. Every misattributed line gets
a clip to check by ear. Writes results.json and clips/ under OUT.
"""
import copy, json, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np

STENO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(STENO))
from steno import speakers, state, voices  # noqa: E402

H = Path.home() / ".scratch/steno-golden"
OUT = Path.home() / ".agents/state/steno-sealed-test"
SEALED = ["2026-06-04", "2026-07-02"]
TUNE = ["2026-05-28", "2026-07-23", "2026-07-30"]
SAME = {n for pair in json.loads((H / "speakers.json").read_text())["same_device"] for n in pair}  # two speakers on one device in 07-30: never scored/enrolled; speakers.json is private, missing file = error
LIB_K = 15                                          # as the bake-off's enroll_lib


def gold(d):
    """Parakeet segment index -> (truth, seconds) for clean segments (>= 1 s, >= 80% one speaker)."""
    z = np.load(H / f"emb/{d}.npz")
    return {int(i): (str(g), float(e - s)) for i, g, p, s, e in
            zip(z["idx"], z["gt"], z["purity"], z["start"], z["end"]) if str(g) and p >= 0.8}


def tuning_library():
    per = defaultdict(list)
    for d in TUNE:
        z = np.load(H / f"emb/{d}.npz")
        for g, p, s, e, v in zip(z["gt"], z["purity"], z["start"], z["end"], z["vecs"]):
            g = str(g)
            if g and p >= 0.8 and not (d == "2026-07-30" and g in SAME):
                per[g].append((e - s, v / np.linalg.norm(v)))
    return {n: {"name": n, "voiceprints": [{"vec": list(v)} for _, v in sorted(xs, key=lambda x: -x[0])[:LIB_K]]}
            for n, xs in per.items()}


def turns_for(d, media, config):
    cache = OUT / f"turns/{d}.json"
    if cache.is_file():
        return [tuple(t) for t in json.loads(cache.read_text())], OUT / f"wav/{d}.wav"
    wav = OUT / f"wav/{d}.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    voices.mono_wav(media, wav)
    turns = voices.diarize(wav, config)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([[a, b, str(l)] for a, b, l in turns]))
    return turns, wav


def score(d, rec, truth, lib_names, wav):
    segs = rec["segments"]
    groups = defaultdict(Counter)
    for i, (who, dur) in truth.items():
        g = segs[i].get("voice_group")
        if g:
            groups[g][who] += dur
    people = {w for w, _ in truth.values()}
    mis = mis_auto = scored = 0.0
    wrong = []
    for i, (who, dur) in truth.items():
        g = segs[i].get("voice_group")
        scored += dur
        if not g:
            continue
        maj = groups[g].most_common(1)[0][0]
        if who != maj:
            mis += dur
            alone = bool(segs[i].get("voice_alone"))
            mis_auto += 0 if alone else dur
            wrong.append({"index": i, "start": segs[i]["start"], "end": segs[i]["end"], "text": segs[i]["text"].strip(),
                          "said_by": who, "group": g, "group_is": maj, "reviewed_alone": alone})
    impure = sum(1 for c in groups.values() if 1 - c.most_common(1)[0][1] / sum(c.values()) >= 0.05)
    sugg = {}
    for lib, vg in (("live", rec["voice_groups"]), ("tuning", rec["_tuning_groups"])):
        r = Counter()
        for g, e in vg.items():
            if g not in groups:
                continue
            maj, tm = groups[g].most_common(1)[0]
            pure = 1 - tm / sum(groups[g].values()) < 0.05
            s = (e.get("suggestion") or {}).get("name")
            kind = "known" if maj in lib_names[lib] else "stranger"
            r[f"{kind}_groups"] += 1
            if s:
                r[f"{kind}_named"] += 1
                r[f"{kind}_named_{'right' if s == maj else 'WRONG'}"] += 1
                if not pure:
                    r["impure_named"] += 1
        sugg[lib] = dict(r)
    for w in wrong:
        clip = OUT / "clips" / f"{d} {w['start']:.1f}s {w['said_by']} in {w['group_is']}.mp3"
        clip.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(max(0, w["start"] - 1)), "-t",
                        str(w["end"] - w["start"] + 2), "-i", str(wav), str(clip)], check=True)
        w["clip"] = str(clip)
    return {"groups": len(rec["voice_groups"]), "scored_groups": len(groups), "people": len(people),
            "scored_s": round(scored), "misattributable_s": round(mis, 1), "misattributable_pct": round(100 * mis / scored, 3),
            "misattributable_not_reviewed_alone_s": round(mis_auto, 1), "impure_groups_5pct": impure,
            "alone_lines": sum(1 for s in segs if s.get("voice_alone")), "lines": len(segs),
            "suggestions": sugg, "group_truth": {g: dict(c.most_common()) for g, c in groups.items()},
            "wrong_lines": wrong}


def main():
    repo = STENO
    config = state.load_config(repo)
    live = speakers.load_profiles(repo)
    tuning = tuning_library()
    names = {"live": {p["name"] for p in live.values()}, "tuning": set(tuning)}
    ex = speakers.extractor()
    out = {"code": subprocess.run(["git", "-C", str(STENO), "rev-parse", "--short", "HEAD"],
                                  capture_output=True, text=True).stdout.strip(),
           "rule": {"score": voices.SUGGEST_SCORE, "margin": voices.SUGGEST_MARGIN, "second_group": voices.SECOND_GROUP}}
    for d in SEALED:
        media = H / f"meet/{d}.mp4"
        transcript = json.loads((H / f"meet/{d}.transcript-parakeet-tdt-0.6b-v3/{d}.json").read_text())
        print(f"{d}: diarizing", flush=True)
        turns, wav = turns_for(d, media, config)
        pcm = speakers.read_track(wav, 0)
        rec = voices.group(copy.deepcopy(transcript), turns, pcm, ex, live)
        rec["_tuning_groups"] = voices.group(copy.deepcopy(transcript), turns, pcm, ex, tuning)["voice_groups"]
        out[d] = score(d, rec, gold(d), names, wav)
        print(d, json.dumps({k: v for k, v in out[d].items() if k not in ("group_truth", "wrong_lines")}), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"wrote {OUT / 'results.json'}")


if __name__ == "__main__":
    main()
