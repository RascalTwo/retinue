"""Runtime / peak RSS of the baseline's embedding stage (steno's ERes2Net via sherpa-onnx, CPU on the M3 Pro) on one tuning meeting.
Parakeet transcription is NOT included (it is already run by steno regardless). Usage: /usr/bin/time -l uv run python time_baseline.py 2026-05-28"""
import json, subprocess, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / "retinue/members/steno"))
from steno import speakers
d = sys.argv[1]; assert d in ("2026-05-28", "2026-07-23", "2026-07-30")
H = Path.home() / ".scratch/steno-golden"
t0 = time.time(); ex = speakers.extractor()
pcm = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(Path.home() / f".steno/scratch/speakers/bakeoff_2026_10/wav/{d}.wav"), "-f", "s16le", "-"], capture_output=True).stdout, np.int16).astype(np.float32) / 32768
segs = [s for s in json.loads((H / f"gtm/{d}.json").read_text())["segments"] if s["end"] - s["start"] >= 1.0]
t1 = time.time()
n = sum(speakers.embed(ex, pcm[int(s["start"] * 16000):int(s["end"] * 16000)]) is not None for s in segs)
t2 = time.time()
print(json.dumps(dict(meeting=d, audio_s=len(pcm) / 16000, segs=n, load_s=round(t1 - t0, 1), embed_s=round(t2 - t1, 1), embed_s_per_audio_hour=round((t2 - t1) / (len(pcm) / 16000) * 3600, 1))))
