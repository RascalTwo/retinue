import sys, importlib.util, itertools
from pathlib import Path
from collections import Counter, defaultdict
import numpy as np
sys.path.insert(0, str(Path.home() / 'retinue/members/steno'))
spec = importlib.util.spec_from_file_location("eb", Path.home() / ".scratch/steno-golden/eval_baseline_lib.py")
eb = importlib.util.module_from_spec(spec); spec.loader.exec_module(eb)
T_, M_ = 0.63, 0.15          # the safe per-segment rule from the dev sweep


def top3(T, lib):
    names = list(lib)
    S = np.array([np.sort(T @ lib[n].T, 1)[:, -min(3, len(lib[n])):].mean(1) for n in names]).T
    o = np.argsort(-S, 1); r = np.arange(len(S))
    s1 = S[r, o[:, 0]]; s2 = S[r, o[:, 1]] if S.shape[1] > 1 else np.full(len(S), -9.0)
    return [names[i] for i in o[:, 0]], s1, s1 - s2


def enroll_k(train, k, diverse):
    per = defaultdict(lambda: defaultdict(list))
    for d in train:
        for r in eb.DATA[d]:
            if r["gt"]:
                per[r["gt"]][d].append(r)
    lib = {}
    for name, bym in per.items():
        if diverse:      # round-robin across meetings, longest first inside each
            lists = [sorted(v, key=lambda r: -r["dur"]) for v in bym.values()]
            pick = [r for grp in itertools.zip_longest(*lists) for r in grp if r is not None]
        else:
            pick = sorted((r for v in bym.values() for r in v), key=lambda r: -r["dur"])
        lib[name] = np.array([r["vec"] for r in pick[:k]])
    return lib


def evaluate(k, diverse):
    keep = wr_e = n_e = wr_s = n_s = 0
    for held in eb.TUNE:
        lib_all = enroll_k([d for d in eb.TUNE if d != held], k, diverse)
        segs = [r for r in eb.DATA[held] if r["gt"]]
        T = np.array([r["vec"] for r in segs]); gts = [r["gt"] for r in segs]
        top, s1, mg = top3(T, lib_all); acc = (s1 >= T_) & (mg >= M_)
        for i, g in enumerate(gts):
            if g in lib_all:
                n_e += 1
                if acc[i]: keep += top[i] == g; wr_e += top[i] != g
            else:
                n_s += 1; wr_s += bool(acc[i])
        cnt = Counter(gts)
        for P in [p for p in lib_all if cnt.get(p, 0) >= 15]:
            lib = {n: v for n, v in lib_all.items() if n != P}
            idx = [i for i, g in enumerate(gts) if g == P]
            _, a1, am = top3(T[idx], lib)
            n_s += len(idx); wr_s += int(((a1 >= T_) & (am >= M_)).sum())
    return keep / n_e, wr_e, wr_s, n_s


print("LEARNING CURVE (top-3 mean, safe rule 0.63/0.15). enrolled kept | wrong among enrolled | strangers wrongly named")
for k in (3, 5, 10, 15, 30, 60, 1000):
    for diverse in (False, True):
        kept, we, ws, ns = evaluate(k, diverse)
        print(f"  K={k if k<1000 else 'all':>4}  {'diverse (across meetings)' if diverse else 'longest-first          '}  kept {kept:5.1%} | wrong-enrolled {we} | strangers wrongly named {ws}/{ns} ({ws/ns:.2%})")

print("\nDRIFT: median own-profile score (top-3 mean) of a person's segments in meeting B vs their voiceprints from meeting A")
day = {"2026-05-28": 0, "2026-07-23": 56, "2026-07-30": 63}
rows = []
for A, B in itertools.permutations(eb.TUNE, 2):
    la = enroll_k([A], 1000, False)
    for p, V in la.items():
        seg = [r["vec"] for r in eb.DATA[B] if r["gt"] == p]
        if len(seg) >= 15:
            s = np.sort(np.array(seg) @ V.T, 1)[:, -3:].mean(1)
            rows.append((p, A, B, abs(day[A] - day[B]), float(np.median(s)), len(seg)))
for r in sorted(rows, key=lambda r: (r[0], r[3])):
    print(f"  {r[0]:20s} enrolled {r[1][5:]} -> tested {r[2][5:]}  gap {r[3]:2d} d  median own score {r[4]:.3f}  ({r[5]} segs)")
