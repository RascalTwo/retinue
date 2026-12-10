"""Candidate 1: steno baseline. ERes2Net segment embeddings -> average-linkage agglomerative clustering, threshold sweep."""
import json, sys, time
import numpy as np
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.spatial.distance import squareform
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import common as C

OUT = {}
for tau in (0.20, 0.30, 0.40, 0.50, 0.55, 0.60, 0.65, 0.70, 0.80):
    mg = {}; t0 = time.time(); turns_all = {}
    for d in C.TUNE:
        segs = C.DATA[d]
        V = np.array([s["vec"] for s in segs]); D = np.clip(1 - V @ V.T, 0, None); np.fill_diagonal(D, 0)
        lab = fcluster(linkage(squareform(D, checks=False), "average"), tau, "distance")
        mg[d] = C.groups_from_labels(segs, [f"c{l}" for l in lab])
        turns_all[d] = [(s["start"], s["end"], f"c{l}") for s, l in zip(segs, lab)]
    per = C.score_groups(mg); S = C.summarize(per); lib = C.library_eval(mg)
    for d in C.TUNE:
        sc = [s for s in C.DATA[d] if s["gt"]]
        S[d]["der"], S[d]["jer"] = C.frame_der_jer(sc, turns_all[d], max(s["end"] for s in C.DATA[d]))
    OUT[f"tau={tau}"] = dict(summary=S, library=lib, runtime_s=time.time() - t0)
    p = S["POOLED"]
    print(f"tau={tau}: groups {p['groups']} ({p['groups_per_spk']:.1f}/spk) mis {p['mis_s']}s ({p['mis_pct']:.1f}%) imp5 {p['imp5']} "
          f"catch2 rand {p.get('catch_rand2',0):.2f} fps {p.get('catch_fps2',0):.2f}", flush=True)
json.dump(OUT, open(C.Path(__file__).parent / "results_baseline.json", "w"), indent=1, default=float)
