# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""DiariZen over one 16 kHz mono wav, run by steno.voices under DiariZen's own Python (it
needs torch; steno does not). Writes [[start, end, label], ...] as JSON.

  python diarize.py <wav> <out.json> <cuda|mps|cpu> <batch> <gpu_share>

Settings are the bake-off winner's (experiments/speakers/bakeoff_2026_10): the
BUT-FIT/diarizen-wavlm-large-s80-md-v2 checkpoint with its default VBx clustering. Its
weights are CC BY-NC 4.0: personal use, nothing sold.

gpu_share caps this process's share of GPU memory, so a run that would spill past the card
raises instead. Measured on a 54-min meeting at batch 8: 3.2 GB and 100 s on the PC's CUDA
at 0.4, 7.6 GB and 12 min on the Mac's MPS. Installing it is in docs/SPEAKERS.md#voice-groups.
"""
import json
import os
import sys
from pathlib import Path

wav, out, device, batch, share = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5])
if device == "mps":
    # PyTorch's MPS cap is a share of the recommended working set; the low mark must sit below it
    os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", str(share))
    os.environ.setdefault("PYTORCH_MPS_LOW_WATERMARK_RATIO", str(share * 0.75))

import torch  # noqa: E402  (after the MPS caps, which torch reads at import)
from huggingface_hub import hf_hub_download, snapshot_download  # noqa: E402
from diarizen.pipelines.inference import DiariZenPipeline  # noqa: E402

if device == "cuda":
    torch.cuda.set_per_process_memory_fraction(share)
hub = Path(snapshot_download("BUT-FIT/diarizen-wavlm-large-s80-md-v2"))
emb = hf_hub_download("pyannote/wespeaker-voxceleb-resnet34-LM", "pytorch_model.bin")
pipe = DiariZenPipeline(diarizen_hub=hub, embedding_model=emb, config_parse={
    "inference": {"args": dict(seg_duration=16, segmentation_step=0.1, batch_size=batch,
                               apply_median_filtering=True)},
    "clustering": {"args": dict(method="VBxClustering", min_speakers=1, max_speakers=20,
                                ahc_criterion="distance", ahc_threshold=0.6, Fa=0.07, Fb=0.8,
                                lda_dim=128, max_iters=20)}})
pipe.to(torch.device(device))
ann = pipe(wav)
Path(out).write_text(json.dumps([[float(t.start), float(t.end), str(label)]
                                 for t, _, label in ann.itertracks(yield_label=True)]))
