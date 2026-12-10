"""The transcriber process, kept loaded: ear.py starts it. Runs in transcribe-media's Bark venv (not live.py's): [4-byte length][float32 16 kHz audio] in, one JSON line out."""
import json, os, struct, sys, time
import numpy as np, torch
from transformers import AutoProcessor, ParakeetForTDT
M = os.path.expanduser("~/.cache/transcribe-media/bark/model")
torch.cuda.set_per_process_memory_fraction(2.2e9 / torch.cuda.get_device_properties(0).total_memory)  # it would keep 4.6 GB it doesn't need
proc = AutoProcessor.from_pretrained(M, local_files_only=True)
model = ParakeetForTDT.from_pretrained(M, dtype=torch.bfloat16, local_files_only=True).to("cuda").eval()
pad = np.zeros(4000, np.float32)
@torch.inference_mode()
def hear(x):
    i = proc(np.concatenate([pad, x]), sampling_rate=16000, return_tensors="pt").to("cuda", dtype=torch.bfloat16)
    s = proc.decode(model.generate(**i, return_dict_in_generate=True).sequences, skip_special_tokens=True)
    return " ".join((s[0] if isinstance(s, list) else s).split())
hear(np.zeros(32000, np.float32))
out = os.fdopen(os.dup(1), "w", encoding="utf-8"); sys.stdout = sys.stderr
out.write(json.dumps({"ready": True}) + "\n"); out.flush()
src = sys.stdin.buffer
while len(h := src.read(4)) == 4:
    n = struct.unpack("<I", h)[0]; b = src.read(n); t = time.time()
    try: r = {"text": hear(np.frombuffer(b, np.float32).copy())}
    except Exception as e: r = {"error": f"{type(e).__name__}: {e}"[:300]}; print("ear:", e, file=sys.stderr)
    if torch.cuda.memory_reserved() > 1.9e9: torch.cuda.empty_cache()
    out.write(json.dumps({**r, "ms": round((time.time() - t) * 1000)}) + "\n"); out.flush()
