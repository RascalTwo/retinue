"""Embed every >=1 s segment of the five Meet recordings with steno's own ERes2Net path.
Usage (from ~/retinue/members/steno): uv run python ~/.scratch/steno-golden/embed_all.py"""
import json, subprocess, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / 'retinue/members/steno'))
from steno import speakers
H = Path.home() / ".scratch/steno-golden"
ex = speakers.extractor()
for d in ["2026-07-23", "2026-07-30", "2026-07-02", "2026-06-04", "2026-05-28"]:
    t0 = time.time()
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(H / f"meet/{d}.mp4"), "-map", "0:a:0",
                          "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
    pcm = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    g = json.loads((H / f"gtm/{d}.json").read_text())
    rows, vecs = [], []
    for s in g["segments"]:
        if s["end"] - s["start"] < 1.0:
            continue
        v = speakers.embed(ex, pcm[int(s["start"] * 16000):int(s["end"] * 16000)])
        if v is None:
            continue
        rows.append((s["i"], s["start"], s["end"], s["gt"] or "", s["purity"] if s["purity"] is not None else -1.0))
        vecs.append(v)
    np.savez(H / f"emb/{d}.npz", vecs=np.array(vecs), idx=[r[0] for r in rows], start=[r[1] for r in rows],
             end=[r[2] for r in rows], gt=[r[3] for r in rows], purity=[r[4] for r in rows])
    print(f"{d}: {len(vecs)} vectors from {len(pcm)/16000/60:.1f} min audio in {time.time()-t0:.0f}s", flush=True)
print("ALLDONE")
