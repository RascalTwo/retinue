"""Shared loading + scoring for the diarizer bake-off. Tuning meetings ONLY (06-04 and 07-02 are sealed).

A *system output* is {meeting: [(start, end, label), ...]} (turns may overlap). Every system is scored the
same way: each scored ground-truth segment is assigned to the system label with the most time overlap.
"""
import json, itertools, math
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np

H = Path.home() / ".scratch/steno-golden"
SCR = Path.home() / ".steno/scratch/speakers/bakeoff_2026_10"
TUNE = ["2026-05-28", "2026-07-23", "2026-07-30"]
SAME = {n for pair in json.loads((H / "speakers.json").read_text())["same_device"] for n in pair}  # two speakers on one device in 07-30: never scored/enrolled; speakers.json is private, missing file = error
LIB_T, LIB_M, LIB_K = 0.63, 0.15, 15                # proposed suggestion rule, steno enrol K
BIG_S = 30.0                                        # a "reviewable" group holds >= 30 s of scored speech
MIN_SEG_LIB = 5                                     # groups smaller than this are not library-scored


def load_meeting(d):
    """All embedded (>=1 s) Parakeet segments. gt=='' means unlabeled / impure / excluded -> not scored."""
    assert d in TUNE, f"{d} is sealed or unknown"
    z = np.load(H / f"emb/{d}.npz", allow_pickle=False)
    segs = []
    for i in range(len(z["idx"])):
        gt, pur = str(z["gt"][i]), float(z["purity"][i])
        ok = bool(gt) and pur >= 0.8 and not (d == "2026-07-30" and gt in SAME)
        v = z["vecs"][i].astype(np.float64); v /= np.linalg.norm(v) + 1e-12
        segs.append(dict(d=d, i=int(z["idx"][i]), start=float(z["start"][i]), end=float(z["end"][i]),
                         dur=float(z["end"][i] - z["start"][i]), gt=gt if ok else "", vec=v))
    return segs


DATA = {d: load_meeting(d) for d in TUNE}


def assign_turns(segs, turns):
    """label per seg = turn label with max overlap seconds; None if no overlap"""
    turns = sorted(turns)
    starts = np.array([t[0] for t in turns]); out = []
    for s in segs:
        ov = defaultdict(float)
        # turns can be long; scan from a bound
        hi = np.searchsorted(starts, s["end"])
        for (a, b, l) in turns[:hi]:
            if b <= s["start"]:
                continue
            ov[l] += max(0.0, min(b, s["end"]) - max(a, s["start"]))
        out.append(max(ov, key=ov.get) if ov and max(ov.values()) > 0 else None)
    return out


def groups_from_labels(segs, labels):
    g = defaultdict(list)
    for s, l in zip(segs, labels):
        if l is not None:
            g[l].append(s)
    return g


def fps_pick(vecs, times, k, start, lam=0.5, use_time=True):
    n = len(vecs)
    if n <= k:
        return list(range(n))
    span = max(times.max() - times.min(), 1e-6)
    D = 1 - vecs @ vecs.T
    if use_time:
        D = D / max(D.max(), 1e-6) + lam * np.abs(times[:, None] - times[None, :]) / span
    chosen = [start]; dmin = D[start].copy()
    while len(chosen) < k:
        j = int(np.argmax(dmin)); chosen.append(j); dmin = np.minimum(dmin, D[j])
    return chosen


def score_groups(meeting_groups, ks=(2, 3, 5)):
    """meeting_groups: {meeting: {label: [seg,...]}}; segs with gt=='' are ignored. Returns dict of metrics."""
    per = {}
    for d, groups in meeting_groups.items():
        m = dict(big=0, big_sec=0.0, big_mis=0.0, groups=0, spk=set(), sec=0.0, mis=0.0, imp5=0, imp1=0, miss5=0.0, catch=defaultdict(list), detail=[])
        for lab, segs in groups.items():
            sc = [s for s in segs if s["gt"]]
            if not sc:
                continue
            m["groups"] += 1
            t = Counter()
            for s in sc:
                t[s["gt"]] += s["dur"]
            tot = sum(t.values()); maj, tmaj = t.most_common(1)[0]
            m["spk"].update(t); m["sec"] += tot; m["mis"] += tot - tmaj
            share = 1 - tmaj / tot
            m["imp5"] += share >= 0.05; m["imp1"] += share >= 0.01
            m["detail"].append((lab, tot, maj, share, dict(t)))
            if tot >= BIG_S:
                m["big"] += 1; m["big_sec"] += tot; m["big_mis"] += tot - tmaj
            if share >= 0.05:
                V = np.array([s["vec"] for s in sc]); T = np.array([(s["start"] + s["end"]) / 2 for s in sc])
                isminor = np.array([s["gt"] != maj for s in sc]); n = len(sc)
                m.setdefault("catch_detail", []).append(dict(share=share, n=n, sec=tot, by_k={}))
                for k in ks:
                    kk = min(k, n)
                    # (a) random clips: exact hypergeometric
                    nmaj = int((~isminor).sum())
                    pr = 1.0 - (math.comb(nmaj, kk) / math.comb(n, kk) if nmaj >= kk else 0.0)
                    # (b) FPS over embeddings + time, averaged over every possible starting clip
                    cb = np.mean([isminor[fps_pick(V, T, kk, st)].any() for st in range(n)])
                    ce = np.mean([isminor[fps_pick(V, T, kk, st, use_time=False)].any() for st in range(n)])
                    m["catch"][k].append((pr, cb, ce)); m["catch_detail"][-1]["by_k"][k] = (pr, cb, ce)
        per[d] = m
    return per


def summarize(per):
    """pool per-meeting metrics -> flat dict"""
    out = {"_impure": [dict(meeting=d, **x) for d, m in per.items() for x in m.get("catch_detail", [])]}
    def agg(ms):
        g = sum(m["groups"] for m in ms); sec = sum(m["sec"] for m in ms); mis = sum(m["mis"] for m in ms)
        nspk = sum(len(m["spk"]) for m in ms)
        r = dict(groups=g, spk=nspk, groups_per_spk=g / max(nspk, 1), scored_s=round(sec), mis_s=round(mis, 1),
                 mis_pct=100 * mis / max(sec, 1), imp5=sum(m["imp5"] for m in ms), imp1=sum(m["imp1"] for m in ms),
                 imp5_pct=100 * sum(m["imp5"] for m in ms) / max(g, 1),
                 big=sum(m["big"] for m in ms), big_cov_pct=100 * sum(m["big_sec"] for m in ms) / max(sec, 1),
                 big_mis_s=round(sum(m["big_mis"] for m in ms), 1))
        for k in (2, 3, 5):
            c = [x for m in ms for x in m["catch"].get(k, [])]
            if c:
                r[f"catch_rand{k}"], r[f"catch_fps{k}"], r[f"catch_fpsE{k}"] = (float(np.mean([x[i] for x in c])) for i in range(3))
                r[f"n_imp_catch"] = len(c)
        return r
    for d, m in per.items():
        out[d] = agg([m])
    out["POOLED"] = agg(list(per.values()))
    return out


def enroll_lib(train):
    """{name: array of K longest segment vecs} from train meetings' GT speakers"""
    per = defaultdict(list)
    for d in train:
        for s in DATA[d]:
            if s["gt"]:
                per[s["gt"]].append(s)
    return {n: np.array([s["vec"] for s in sorted(rs, key=lambda s: -s["dur"])[:LIB_K]]) for n, rs in per.items()}


def top3(c, lib):
    names = list(lib)
    S = np.array([np.sort(lib[n] @ c)[-min(3, len(lib[n])):].mean() for n in names])
    o = np.argsort(-S)
    return names[o[0]], S[o[0]], S[o[0]] - (S[o[1]] if len(S) > 1 else -9)


def library_eval(meeting_groups):
    """LOMO suggestion accuracy on PURE groups (minority <5%) with >= MIN_SEG_LIB scored segs"""
    c = Counter(); sec = Counter()
    for held, groups in meeting_groups.items():
        lib = enroll_lib([d for d in TUNE if d != held])
        for lab, segs in groups.items():
            sc = [s for s in segs if s["gt"]]
            if len(sc) < MIN_SEG_LIB:
                c["small_groups"] += 1
                continue
            t = Counter()
            for s in sc:
                t[s["gt"]] += s["dur"]
            tot = sum(t.values()); maj, tm = t.most_common(1)[0]
            if 1 - tm / tot >= 0.05:
                c["impure_skipped"] += 1
                continue
            cen = np.mean([s["vec"] for s in sc], 0); cen /= np.linalg.norm(cen)
            nm, s1, mg = top3(cen, lib)
            conf = s1 >= LIB_T and mg >= LIB_M
            kind = "enrolled" if maj in lib else "stranger"
            c[kind, "groups"] += 1; sec[kind, "s"] += tot
            if conf:
                c[kind, "confident"] += 1; sec[kind, "conf_s"] += tot
                if kind == "enrolled":
                    c["enrolled", "conf_right" if nm == maj else "conf_WRONG"] += 1
                    if nm != maj: sec["enrolled", "wrong_s"] += tot
                else:
                    sec["stranger", "wrong_s"] += tot
            elif kind == "enrolled" and nm == maj:
                c["enrolled", "top1_right_unconfident"] += 1
    r = {f"{a}|{b}" if isinstance(k, tuple) else k: v for k, v in c.items() for a, b in [k if isinstance(k, tuple) else (k, "")]}
    r.update({f"{a}|{b}": round(v) for (a, b), v in sec.items()})
    return r


def frame_der_jer(segs_scored, turns, d_end, res=0.01):
    """reference-only DER (miss+confusion on labelled speech; false alarm NOT scored since reference omits unlabeled speech) and JER"""
    from scipy.optimize import linear_sum_assignment
    n = int(d_end / res) + 1
    ref = np.full(n, -1, int); names = sorted({s["gt"] for s in segs_scored}); ix = {x: i for i, x in enumerate(names)}
    for s in segs_scored:
        ref[int(s["start"] / res):int(s["end"] / res)] = ix[s["gt"]]
    labs = sorted({t[2] for t in turns}); lx = {x: i for i, x in enumerate(labs)}
    hyp = np.zeros((len(labs), n), bool)
    for a, b, l in turns:
        hyp[lx[l], int(a / res):int(b / res)] = True
    spk = ref >= 0; tot = spk.sum()
    if not tot or not labs:
        return None, None
    C = np.zeros((len(names), len(labs))); U = np.zeros_like(C)
    for i in range(len(names)):
        r = ref == i
        for j in range(len(labs)):
            C[i, j] = (r & hyp[j]).sum(); U[i, j] = (r | hyp[j]).sum()
    ri, ci = linear_sum_assignment(-C)
    mp = dict(zip(ri, ci)); correct = C[ri, ci].sum()
    anyhyp = hyp.any(0)
    miss = (spk & ~anyhyp).sum()
    conf = tot - miss - (correct - 0)  # frames with hyp but not the mapped label (correct frames counted from overlap)
    der = (miss + max(conf, 0)) / tot
    jer = np.mean([1 - (C[i, mp[i]] / U[i, mp[i]] if i in mp else 0) for i in range(len(names))])
    return float(der), float(jer)
