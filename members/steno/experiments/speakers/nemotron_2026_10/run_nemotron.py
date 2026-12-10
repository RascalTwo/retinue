"""Candidate: NVIDIA Nemotron 3 Diarization (nvidia/Nemotron-3-Diarization, ~100M, OpenMDW-1.1, max 8 speakers), offline config.
One pass, no clustering knobs to sweep. Writes the bake-off's turn files so ../bakeoff_2026_10/score_system.py scores it unchanged.
Usage (inside the NeMo venv): python run_nemotron.py <wav_dir> <out_dir> <device> <meeting> [<meeting> ...]"""
import json, sys, time, resource
from pathlib import Path
import torch
from nemo.collections.asr.models import SortformerEncLabelModel

wav_dir, out_dir, device = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
out_dir.mkdir(parents=True, exist_ok=True)
model = SortformerEncLabelModel.from_pretrained("nvidia/Nemotron-3-Diarization", map_location=device).eval()


def turn(seg):
    # NeMo returns "start end speaker_N" strings; accept tuples too
    s, e, lab = seg.split() if isinstance(seg, str) else seg
    return (float(s), float(e), str(lab))


for d in sys.argv[4:]:
    t0 = time.time()
    with torch.inference_mode():
        segs = model.diarize(audio=[str(wav_dir / f"{d}.wav")], batch_size=1)[0]
    turns = [turn(s) for s in segs]
    (out_dir / f"{d}__default.json").write_text(json.dumps(turns))
    meta = dict(meeting=d, device=device, wall_s=time.time() - t0, labels=len({t[2] for t in turns}),
                peak_rss_gb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**30)  # bytes on macOS
    (out_dir / f"{d}__meta.json").write_text(json.dumps(meta))
    print(meta, flush=True)
print("NEMO_DONE")
