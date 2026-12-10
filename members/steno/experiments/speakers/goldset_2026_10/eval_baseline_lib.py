"""Loading the gold set for the eval scripts: leave-one-meeting-out over the TUNING meetings only.
The locked test meetings (06-04, 07-02) are never read here. Imported by eval_unknown*.py and eval_methods.py."""
import json, sys
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / 'retinue/members/steno'))
from steno import speakers
H = Path.home() / ".scratch/steno-golden"
TUNE = ["2026-05-28", "2026-07-23", "2026-07-30"]
SAME = {n for pair in json.loads((H / "speakers.json").read_text())["same_device"] for n in pair}  # two speakers on one device in 07-30: never scored/enrolled; speakers.json is private, missing file = error
K = None if (len(sys.argv) > 1 and sys.argv[1] == "all") else int(sys.argv[1] if len(sys.argv) > 1 else 15)


def load(d):
    z = np.load(H / f"emb/{d}.npz", allow_pickle=False)
    rows = []
    for i in range(len(z["idx"])):
        gt, pur = str(z["gt"][i]), float(z["purity"][i])
        ok = bool(gt) and pur >= 0.8 and not (d == "2026-07-30" and gt in SAME)
        rows.append({"d": d, "i": int(z["idx"][i]), "start": float(z["start"][i]), "end": float(z["end"][i]),
                     "dur": float(z["end"][i] - z["start"][i]), "gt": gt if ok else "", "vec": z["vecs"][i]})
    return rows


DATA = {d: load(d) for d in TUNE}


def enroll(train):
    """profiles in steno's own format; longest segments first, K per person (the review queue's order)"""
    per = defaultdict(list)
    for d in train:
        per[None] = per[None]
        for r in DATA[d]:
            if r["gt"]:
                per[r["gt"]].append(r)
    prof = {}
    for name, rs in per.items():
        if name is None:
            continue
        rs = sorted(rs, key=lambda r: -r["dur"])[:K]
        prof[speakers.slug(name)] = {"name": name, "aliases": [],
                                     "voiceprints": [{"vec": [float(x) for x in r["vec"]]} for r in rs]}
    return prof


