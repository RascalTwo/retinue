# /// script
# requires-python = ">=3.12"
# dependencies = ["rapidocr==3.*", "onnxruntime-gpu[cuda,cudnn]>=1.21"]
# ///
"""RapidOCR for the frames stage where Apple Vision isn't (steno/embed.py): prints {"<path>": "<text>"}
for each image argument. RapidOCR 3 on CUDA, 0.42 s a frame on the PC's GPU (1.8 s on its CPU); its
English recognizer (en PP-OCRv5): the default Chinese one invents CJK characters on game art (56 on
the bakeoff frames, 0 here) at the same accuracy, 31/32 small-text strings (Apple Vision 32/32).
onnxruntime falls back to the CPU where there is no CUDA."""

import json
import sys

import onnxruntime as ort  # pyright: ignore[reportMissingImports]  (uv installs it)

ort.preload_dlls()  # CUDA and cuDNN from their pip wheels, so nothing is installed system-wide
from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR  # noqa: E402  # pyright: ignore[reportMissingImports]

engine = RapidOCR(params={"EngineConfig.onnxruntime.use_cuda": True, "Rec.lang_type": LangRec.EN,
                          "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.model_type": ModelType.MOBILE})
print(json.dumps({p: "\n".join(engine(p).txts or ()) for p in sys.argv[1:]}))
