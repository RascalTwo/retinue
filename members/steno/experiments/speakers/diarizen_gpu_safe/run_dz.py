"""DiariZen vbx_default, one recording. Usage: python run_mac.py <wav> <out.json> <device: mps|cpu|cuda> <batch> [seconds]
On CUDA, DZ_VRAM_FRAC (default 0.5) caps this process's share of VRAM: past it, torch raises instead of spilling."""
import json, os, sys, time
from pathlib import Path
import torch, torchaudio
from huggingface_hub import snapshot_download, hf_hub_download
from diarizen.pipelines.inference import DiariZenPipeline

wav, out, dev, bs = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
secs = float(sys.argv[5]) if len(sys.argv) > 5 else None
hub = Path(snapshot_download("BUT-FIT/diarizen-wavlm-large-s80-md-v2"))
emb = hf_hub_download("pyannote/wespeaker-voxceleb-resnet34-LM", "pytorch_model.bin")
VBX = dict(method="VBxClustering", min_speakers=1, max_speakers=20, ahc_criterion="distance", ahc_threshold=0.6, Fa=0.07, Fb=0.8, lda_dim=128, max_iters=20)
INF = dict(seg_duration=16, segmentation_step=0.1, batch_size=bs, apply_median_filtering=True)
p = DiariZenPipeline(diarizen_hub=hub, embedding_model=emb, config_parse={"inference": {"args": INF}, "clustering": {"args": VBX}})
if dev == "cuda":
    torch.cuda.set_per_process_memory_fraction(float(os.environ.get("DZ_VRAM_FRAC", "0.5")))
p.to(torch.device(dev))
if secs:
    import subprocess
    clip = str(Path(out).with_suffix(".clip.wav"))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", str(secs), "-i", wav, clip], check=True)
    wav = clip
w, sr = torchaudio.load(wav)
t0 = time.time()
ann = p(wav)
dt = time.time() - t0
turns = [(float(t.start), float(t.end), str(l)) for t, _, l in ann.itertracks(yield_label=True)]
json.dump(turns, open(out, "w"))
mps = torch.mps.driver_allocated_memory() / 1e9 if dev == "mps" else torch.cuda.max_memory_allocated() / 1e9 if dev == "cuda" else 0
print(json.dumps(dict(audio_s=w.shape[1] / sr, wall_s=round(dt), x_realtime=round(w.shape[1] / sr / dt, 1),
                      speakers=len({t[2] for t in turns}), gpu_gb=round(mps, 1))))
