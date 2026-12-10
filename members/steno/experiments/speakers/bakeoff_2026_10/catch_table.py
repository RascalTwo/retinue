"""Sampling catch rate pooled over every setting that produced impure groups (>=5% minority), bucketed by minority share.
Groups recur across neighbouring settings, so treat the counts as correlated, not independent."""
import json
from pathlib import Path
import numpy as np
D = Path(__file__).parent
out = ["| system | minority share | impure groups | k=2 random / spread | k=3 random / spread | k=5 random / spread |", "|---|---|---|---|---|---|"]
for f in sorted(D.glob("results_*.json")):
    name = f.stem[8:]; imp = []
    for cfg, r in json.load(open(f)).items():
        imp += r["summary"].get("_impure", [])
    for lo, hi, lab in ((0.05, 0.15, "5-15%"), (0.15, 0.35, "15-35%"), (0.35, 1.0, ">35%"), (0.05, 1.0, "all >=5%")):
        g = [x for x in imp if lo <= x["share"] < hi or (hi == 1.0 and x["share"] >= lo)]
        if not g: continue
        cells = []
        for k in ("2", "3", "5"):
            a = np.mean([x["by_k"][k][0] for x in g]); b = np.mean([x["by_k"][k][1] for x in g])
            cells.append(f"{100*a:.0f}% / {100*b:.0f}%")
        out.append(f"| {name} | {lab} | {len(g)} | " + " | ".join(cells) + " |")
(D / "catch.md").write_text("\n".join(out) + "\n"); print("\n".join(out))
