"""Merge results_*.json into results.md (pooled table per system/setting + per-meeting detail for chosen rows)."""
import json, sys
from pathlib import Path
import numpy as np
D = Path(__file__).parent
rows = []
for f in sorted(D.glob("results_*.json")):
    sysname = f.stem[len("results_"):]
    for cfg, r in json.load(open(f)).items():
        S = r["summary"]; p = S["POOLED"]; L = r["library"]
        ders = [S[d].get("der") for d in S if d.startswith("2026") and S[d].get("der") is not None]
        jers = [S[d].get("jer") for d in S if d.startswith("2026") and S[d].get("jer") is not None]
        en, st = L.get("enrolled|groups", 0), L.get("stranger|groups", 0)
        rows.append(dict(sys=sysname, cfg=cfg, g=p["groups"], gps=p["groups_per_spk"], big=p["big"], cov=p["big_cov_pct"], mis=p["mis_s"], misp=p["mis_pct"],
                         bigmis=p["big_mis_s"], imp5=p["imp5"], imp1=p["imp1"], nimp=p.get("n_imp_catch", 0),
                         c=[(p.get(f"catch_rand{k}"), p.get(f"catch_fps{k}")) for k in (2, 3, 5)],
                         lib=f"{L.get('enrolled|conf_right',0)}/{L.get('enrolled|conf_WRONG',0)}/{en}", strg=f"{L.get('stranger|confident',0)}/{st}",
                         der=np.mean(ders) if ders else float('nan'), jer=np.mean(jers) if jers else float('nan'),
                         per={d: (S[d]["groups"], S[d]["big"]) for d in S if d.startswith("2026")}))
def pc(x): return "-" if x is None else f"{100*x:.0f}%"
out = ["| system | setting | groups | per spk | big (>=30 s) | speech in big | misattrib s | % | impure>=5% (>=1%) | catch k=2 rand/fps | k=3 | k=5 | lib right/wrong/enrolled groups | stranger confident/groups | DER | JER |", "|" + "---|" * 16]
for r in rows:
    out.append(f"| {r['sys']} | {r['cfg']} | {r['g']} | {r['gps']:.1f} | {r['big']} | {r['cov']:.0f}% | {r['mis']:.0f} | {r['misp']:.2f} | {r['imp5']} ({r['imp1']}) | "
               + " | ".join(f"{pc(a)}/{pc(b)}" for a, b in r["c"]) + f" | {r['lib']} | {r['strg']} | {r['der']:.2f} | {r['jer']:.2f} |")
(D / "results.md").write_text("\n".join(out) + "\n"); print("\n".join(out))
