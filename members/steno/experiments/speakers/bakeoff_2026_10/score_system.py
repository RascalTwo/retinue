"""Score a diarizer's turn files: <dir>/<meeting>__<cfg>.json = [[start, end, label], ...]. Writes results_<system>.json.
Usage: python score_system.py <system-name> <dir>"""
import json, sys, re
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
import common as C

name, dd = sys.argv[1], Path(sys.argv[2])
cfgs = sorted({re.match(r"\d{4}-\d\d-\d\d__(.*)\.json", f.name).group(1) for f in dd.glob("*__*.json")} - {"meta"})
OUT = {}
for cfg in cfgs:
    if not all((dd / f"{d}__{cfg}.json").exists() for d in C.TUNE):
        continue
    mg, turns_all = {}, {}
    for d in C.TUNE:
        turns = [tuple(t) for t in json.load(open(dd / f"{d}__{cfg}.json"))]
        turns_all[d] = turns
        segs = C.DATA[d]
        mg[d] = C.groups_from_labels(segs, C.assign_turns(segs, turns))
    per = C.score_groups(mg); S = C.summarize(per); lib = C.library_eval(mg)
    for d in C.TUNE:
        sc = [s for s in C.DATA[d] if s["gt"]]
        S[d]["der"], S[d]["jer"] = C.frame_der_jer(sc, turns_all[d], max(s["end"] for s in C.DATA[d]))
        S[d]["labels"] = len({t[2] for t in turns_all[d]})
    # coverage: scored speech that no turn touched
    cov = sum(s["dur"] for d in C.TUNE for s in C.DATA[d] if s["gt"]) - sum(sum(s["dur"] for s in g if s["gt"]) for d in C.TUNE for g in mg[d].values())
    OUT[cfg] = dict(summary=S, library=lib, uncovered_s=round(cov, 1))
    p = S["POOLED"]
    print(f"{name} {cfg}: groups {p['groups']} ({p['groups_per_spk']:.1f}/spk, {p['big']} big) mis {p['mis_s']}s ({p['mis_pct']:.1f}%) big_mis {p['big_mis_s']}s "
          f"imp5 {p['imp5']} catch2 rand {p.get('catch_rand2',0):.2f} fps {p.get('catch_fps2',0):.2f} uncovered {cov:.0f}s DER {np.mean([S[d]['der'] for d in C.TUNE]):.3f}", flush=True)
json.dump(OUT, open(Path(__file__).parent / f"results_{name}.json", "w"), indent=1, default=float)
