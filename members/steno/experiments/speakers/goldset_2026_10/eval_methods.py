"""Compare scoring rules at equal safety. Tuning meetings only (leave-one-meeting-out + simulated and natural strangers).
Methods: max (steno today) | top3 mean | centroid | t-norm(max) (score minus this segment's mean vs everyone else, / std).
Usage: uv run python eval_methods.py [K|all]"""
import sys, importlib.util
from pathlib import Path
import numpy as np
from collections import Counter
sys.path.insert(0, str(Path.home() / 'retinue/members/steno'))
spec = importlib.util.spec_from_file_location("eb", Path.home() / ".scratch/steno-golden/eval_baseline_lib.py")
eb = importlib.util.module_from_spec(spec); spec.loader.exec_module(eb)
from steno import speakers


def person_scores(T, lib, method):
    names = list(lib)
    S = []
    for n in names:
        s = T @ lib[n].T
        if method == "max":
            S.append(s.max(1))
        elif method == "top3":
            k = min(3, s.shape[1]); S.append(np.sort(s, 1)[:, -k:].mean(1))
        elif method == "centroid":
            c = lib[n].mean(0); c /= np.linalg.norm(c); S.append(T @ c)
        elif method == "tnorm":
            S.append(s.max(1))
    S = np.array(S).T                                    # segs x people
    if method == "tnorm":
        Z = np.zeros_like(S)
        for j, n in enumerate(names):
            others = np.concatenate([(T @ lib[o].T) for o in names if o != n], axis=1)
            Z[:, j] = (S[:, j] - others.mean(1)) / (others.std(1) + 1e-6)
        S = Z
    return names, S


def decide(names, S):
    o = np.argsort(-S, 1)
    s1 = S[np.arange(len(S)), o[:, 0]]
    s2 = S[np.arange(len(S)), o[:, 1]] if S.shape[1] > 1 else np.full(len(S), -9.0)
    return [names[i] for i in o[:, 0]], s1, s1 - s2


def collect(method):
    """rows: (top_name, s1, margin, gt, kind) kind in enrolled|sim|natural"""
    rows = []
    for held in eb.TUNE:
        train = [d for d in eb.TUNE if d != held]
        prof = eb.enroll(train)
        lib_all = {p["name"]: np.array([v["vec"] for v in p["voiceprints"]]) for p in prof.values()}
        segs = [r for r in eb.DATA[held] if r["gt"]]
        T = np.array([r["vec"] for r in segs])
        gts = [r["gt"] for r in segs]
        enrolled_mask = np.array([g in lib_all for g in gts])
        nm, S = person_scores(T, lib_all, method)
        top, s1, mg = decide(nm, S)
        for i in range(len(segs)):
            rows.append((top[i], s1[i], mg[i], gts[i], "enrolled" if enrolled_mask[i] else "natural"))
        for P in {g for g, e in zip(gts, enrolled_mask) if e}:
            idx = [i for i, g in enumerate(gts) if g == P]
            if len(idx) < 15:
                continue
            lib = {n: v for n, v in lib_all.items() if n != P}
            nm2, S2 = person_scores(T[idx], lib, method)
            top2, a1, am = decide(nm2, S2)
            for j, i in enumerate(idx):
                rows.append((top2[j], a1[j], am[j], P, "sim"))
    return rows


def report(method, rows):
    en = [r for r in rows if r[4] == "enrolled"]
    st = [r for r in rows if r[4] in ("sim", "natural")]
    ts = np.unique(np.quantile([r[1] for r in rows], np.linspace(0, 0.995, 120)))
    ms = np.unique(np.concatenate([[0.0], np.quantile([r[2] for r in rows], np.linspace(0, 0.9, 25))]))
    best = {1: None, 5: None, 27: None}
    for t in ts:
        for m in ms:
            wr_s = sum(1 for r in st if r[1] >= t and r[2] >= m)
            right = sum(1 for r in en if r[1] >= t and r[2] >= m and r[0] == r[3])
            wr_e = sum(1 for r in en if r[1] >= t and r[2] >= m and r[0] != r[3])
            if wr_e > 1:
                continue
            for lim in best:
                if wr_s <= lim and (best[lim] is None or right > best[lim][0]):
                    best[lim] = (right, wr_s, wr_e, round(float(t), 3), round(float(m), 3))
    print(f"  {method:9s}", "  ".join(
        f"strangers-wrong<={lim:>2d}: keep {b[0]/len(en):5.1%} (t={b[3]},m={b[4]}, enrolled-wrong {b[2]})" if b else f"<={lim}: none"
        for lim, b in best.items()))


K = eb.K
print(f"K={K or 'all'}   enrolled test segs / stranger segs computed per method")
for method in ("max", "top3", "centroid", "tnorm"):
    rows = collect(method)
    if method == "max":
        print(f"  ({sum(r[4]=='enrolled' for r in rows)} enrolled, {sum(r[4]=='sim' for r in rows)} simulated-stranger, {sum(r[4]=='natural' for r in rows)} natural-stranger segments)")
    report(method, rows)
