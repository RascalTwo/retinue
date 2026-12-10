"""Unknown-voice detection. For each held-out tuning meeting: label what the safe rule accepts, pool the rest, cluster the
pool by voice, then decide per cluster: matches an enrolled person (suggest a name) or UNKNOWN VOICE (flag for a human).
Scenarios: natural strangers as-is, plus each frequent enrolled person deleted from the library (simulated stranger).
Usage: uv run python eval_unknown.py [K|all]"""
import sys, importlib.util
from pathlib import Path
from collections import Counter, defaultdict
import numpy as np
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.spatial.distance import squareform
sys.path.insert(0, str(Path.home() / 'retinue/members/steno'))
spec = importlib.util.spec_from_file_location("eb", Path.home() / ".scratch/steno-golden/eval_baseline_lib.py")
eb = importlib.util.module_from_spec(spec); spec.loader.exec_module(eb)

ACC_T, ACC_M = 0.63, 0.15      # safe per-segment rule (top-3 mean), from the dev sweep
MIN_SEG, MIN_DUR = 5, 2.0      # a cluster needs >=5 segments; segments used must be >= 2 s


def top3(T, lib):
    names = list(lib)
    S = np.array([np.sort(T @ lib[n].T, 1)[:, -min(3, len(lib[n])):].mean(1) for n in names]).T
    o = np.argsort(-S, 1); r = np.arange(len(S))
    s1 = S[r, o[:, 0]]; s2 = S[r, o[:, 1]] if S.shape[1] > 1 else np.full(len(S), -9.0)
    return [names[i] for i in o[:, 0]], s1, s1 - s2


def run(tau, tc, tm):
    agg = Counter(); details = []; targets = {}; hit = {}; segs_total = Counter(); segs_caught = Counter()
    for held in eb.TUNE:
        prof = eb.enroll([d for d in eb.TUNE if d != held])
        lib_all = {p["name"]: np.array([v["vec"] for v in p["voiceprints"]]) for p in prof.values()}
        segs = [r for r in eb.DATA[held] if r["gt"] and r["dur"] >= MIN_DUR]
        T = np.array([r["vec"] for r in segs]); gts = np.array([r["gt"] for r in segs])
        counts = Counter(gts)
        scen = [None] + [p for p in lib_all if counts.get(p, 0) >= 15]
        for P in scen:
            lib = {n: v for n, v in lib_all.items() if n != P}
            top, s1, mg = top3(T, lib)
            acc = (s1 >= ACC_T) & (mg >= ACC_M)
            pool = np.where(~acc)[0]
            agg["accepted_segs"] += int(acc.sum())
            agg["accepted_wrong"] += int(sum(top[i] != gts[i] for i in np.where(acc)[0]))
            if len(pool) < MIN_SEG:
                continue
            D = np.clip(1 - T[pool] @ T[pool].T, 0, None); np.fill_diagonal(D, 0)
            lab = fcluster(linkage(squareform(D, checks=False), "average"), tau, "distance")
            strangers = {g for g in set(gts) if g not in lib}
            counted = {g for g in strangers if (P is None) or (g == P)}
            for g in counted:
                n_pool = int(sum(gts[i] == g for i in pool))
                if n_pool >= MIN_SEG:
                    targets[(held, g)] = n_pool
                segs_total[(held, g)] = int(sum(gts == g))
            for c in set(lab):
                mem = pool[lab == c]
                if len(mem) < MIN_SEG:
                    for i in mem:
                        agg["strangerseg_lost" if gts[i] in strangers else "enrolledseg_lost"] += 1
                    continue
                maj, nmaj = Counter(gts[mem]).most_common(1)[0]
                cen = T[mem].mean(0); cen /= np.linalg.norm(cen)
                nm, cs, cm = top3(cen[None], lib)
                named = cs[0] >= tc and cm[0] >= tm
                kind = "stranger" if maj in strangers else "enrolled"
                agg[f"{kind}_clusters"] += 1; agg[f"{kind}_segs"] += len(mem); agg[f"{kind}_pure_segs"] += nmaj
                if kind == "stranger" and maj in counted:
                    hit.setdefault((held, maj), None)
                    if not named:
                        hit[(held, maj)] = True
                        segs_caught[(held, maj)] += int(sum(gts[mem] == maj))
                    elif hit[(held, maj)] is None:
                        hit[(held, maj)] = False
                if kind == "stranger":
                    agg["stranger_flagged_unknown" if not named else "stranger_NAMED_wrongly"] += 1
                    agg["stranger_segs_flagged" if not named else "stranger_segs_named_wrongly"] += len(mem)
                else:
                    if not named: agg["enrolled_flagged_unknown"] += 1
                    elif nm[0] == maj: agg["enrolled_named_right"] += 1
                    else: agg["enrolled_named_WRONG"] += 1
    return agg, targets, hit, segs_total, segs_caught


for tau in (0.55, 0.65):
    a, targets, hit, tot, caught = run(tau, 0.63, 0.10)
    n = len(targets); ok = sum(1 for k in targets if hit.get(k) is True); named = sum(1 for k in targets if hit.get(k) is False)
    print(f"\ntau {tau}: distinct strangers (meeting, person) tested: {n}; flagged UNKNOWN: {ok}; only ever NAMED as someone: {named}; missed: {n-ok-named}")
    for k in sorted(targets):
        print(f"   {k[0][5:]} {k[1]:22s} pool segs {targets[k]:4d}  flagged-unknown: {hit.get(k)}  caught {caught[k]}/{tot[k]} of their segs")
    print(f"   overall: {sum(caught[k] for k in targets)} of {sum(tot[k] for k in targets)} stranger segments ended in an UNKNOWN-VOICE flag")
