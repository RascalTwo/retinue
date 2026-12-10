import json, sys
from pathlib import Path
import numpy as np
H = Path.home() / ".scratch/steno-golden"
for K in ("15", "all"):
    base = json.load(open(H / f"results/baseline_K{K}.json"))["rows"]
    strg = json.load(open(H / f"results/stranger_K{K}.json"))
    enr = [r for r in base if r["enrolled"]]
    n_enr, n_str = len(enr), len(strg)
    ok = [r["score"] for r in enr if r["outcome"] == "accept" and r["name"] == r["gt"]]
    bad = [r["score"] for r in strg if r["outcome"] == "accept"]
    q = lambda a: [round(float(np.percentile(a, p)), 2) for p in (5, 25, 50, 75, 95)] if a else None
    print(f"\n===== K={K}: {n_enr} enrolled test segs, {n_str} simulated-stranger segs")
    print("  correct-accept score pctiles 5/25/50/75/95:", q(ok))
    print("  stranger wrong-accept score pctiles     :", q(bad), f"(n={len(bad)})")
    print("  score  margin | correct kept (of enrolled) | wrong-named strangers (of stranger segs)")
    for t in (0.60, 0.65, 0.70, 0.75, 0.80):
        for m in (0.10, 0.20, 0.30):
            kept = sum(1 for r in enr if r["outcome"] == "accept" and r["name"] == r["gt"] and r["score"] >= t and (r["margin"] is None or r["margin"] >= m))
            wr_e = sum(1 for r in enr if r["outcome"] == "accept" and r["name"] != r["gt"] and r["score"] >= t and (r["margin"] is None or r["margin"] >= m))
            wr_s = sum(1 for r in strg if r["outcome"] == "accept" and r["score"] >= t and (r["margin"] is None or r["margin"] >= m))
            print(f"  {t:.2f}   {m:.2f}  | {kept:5d} ({kept/n_enr:5.1%})   wrong-enrolled {wr_e}  | {wr_s:4d} ({wr_s/n_str:5.2%})")
