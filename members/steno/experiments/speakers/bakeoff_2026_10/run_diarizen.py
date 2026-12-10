"""Candidate 2: DiariZen (BUT-FIT/diarizen-wavlm-large-s80-md-v2). Runs on the home PC (CUDA). Segmentation + embeddings are computed once
per meeting; the clustering knobs are then swept cheaply. Weights are CC BY-NC 4.0.
Usage (inside the DiariZen venv): python run_diarizen.py <wav_dir> <out_dir> <meeting> [<meeting> ...]"""
import json, sys, time, copy
from pathlib import Path
import numpy as np, torch, torchaudio
from scipy.ndimage import median_filter
from huggingface_hub import snapshot_download, hf_hub_download
from pyannote.audio.utils.signal import Binarize
from diarizen.pipelines.inference import DiariZenPipeline

REPO = "BUT-FIT/diarizen-wavlm-large-s80-md-v2"
hub = Path(snapshot_download(REPO)); emb = hf_hub_download("pyannote/wespeaker-voxceleb-resnet34-LM", "pytorch_model.bin")
INF = dict(seg_duration=16, segmentation_step=0.1, batch_size=32, apply_median_filtering=True)
# name -> clustering args. VBx: ahc_threshold/Fa/Fb; AHC: threshold + min_cluster_size (centroid linkage); oracle = known #speakers
VBX = dict(method="VBxClustering", min_speakers=1, max_speakers=20, ahc_criterion="distance", ahc_threshold=0.6, Fa=0.07, Fb=0.8, lda_dim=128, max_iters=20)
AHC = dict(method="AgglomerativeClustering", min_speakers=1, max_speakers=20, ahc_threshold=0.7, min_cluster_size=13)
CFGS = {"vbx_default": VBX}
for t in (0.3, 0.45, 0.8): CFGS[f"vbx_ahc{t}"] = {**VBX, "ahc_threshold": t}
for fa in (0.2, 0.5): CFGS[f"vbx_fa{fa}"] = {**VBX, "Fa": fa}
CFGS["vbx_fa0.5_fb0.4"] = {**VBX, "Fa": 0.5, "Fb": 0.4}
for t in (0.4, 0.55, 0.7, 0.85):
    for mcs in (13, 3):
        CFGS[f"ahc{t}_m{mcs}"] = {**AHC, "ahc_threshold": t, "min_cluster_size": mcs}


import os
if os.environ.get("CFG_ONLY"): CFGS = {k: v for k, v in CFGS.items() if k == os.environ["CFG_ONLY"]}


def make(cfg):
    return DiariZenPipeline(diarizen_hub=hub, embedding_model=emb,
                            config_parse={"inference": {"args": INF}, "clustering": {"args": cfg}})


def cluster_stage(p, segs, count, embs, cfg_name):
    hard, _, _ = p.clustering(embeddings=embs, segmentations=segs, min_clusters=p.min_speakers, max_clusters=p.max_speakers)
    c = copy.deepcopy(count); c.data = np.minimum(c.data, p.max_speakers).astype(np.int8)
    inactive = np.sum(segs.data, axis=1) == 0
    hard[inactive] = -2
    disc, _ = p.reconstruct(segs, hard, c)
    ann = Binarize(onset=0.5, offset=0.5, min_duration_on=0.0, min_duration_off=0.0)(disc)
    return [(float(t.start), float(t.end), f"s{l}") for t, _, l in ann.itertracks(yield_label=True)]


wav_dir, out_dir = Path(sys.argv[1]), Path(sys.argv[2]); out_dir.mkdir(parents=True, exist_ok=True)
p0 = make(VBX)
for d in sys.argv[3:]:
    wav, sr = torchaudio.load(str(wav_dir / f"{d}.wav")); wav = wav[:1]; dur = wav.shape[1] / sr
    torch.cuda.reset_peak_memory_stats(); t0 = time.time()
    segs = p0.get_segmentations({"waveform": wav, "sample_rate": sr}, soft=False)
    segs.data = median_filter(segs.data, size=(1, 11, 1), mode="reflect")
    count = p0.speaker_count(segs, p0._segmentation.model._receptive_field, warm_up=(0.0, 0.0))
    embs = p0.get_embeddings({"waveform": wav, "sample_rate": sr}, segs, exclude_overlap=True)
    t_front = time.time() - t0
    meta = dict(meeting=d, audio_s=dur, frontend_s=t_front, peak_cuda_gb=torch.cuda.max_memory_allocated() / 1e9, cfgs={})
    for name, cfg in CFGS.items():
        t1 = time.time(); p = p0 if cfg is VBX else make(cfg)
        try:
            turns = cluster_stage(p, segs, count, embs, name)
        except Exception as e:
            print(d, name, "FAILED", repr(e), flush=True); continue
        (out_dir / f"{d}__{name}.json").write_text(json.dumps(turns))
        meta["cfgs"][name] = dict(cluster_s=time.time() - t1, n_labels=len({t[2] for t in turns}))
        print(d, name, meta["cfgs"][name], flush=True)
    (out_dir / f"{d}__meta.json").write_text(json.dumps(meta))
    print(d, "frontend", round(t_front), "s for", round(dur), "s audio; peak cuda GB", meta["peak_cuda_gb"], flush=True)
print("DZ_DONE")
