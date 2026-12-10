"""Candidate 4: Microsoft VibeVoice-ASR (7B, MIT). Joint ASR + diarization + timestamps in one pass. Runs on the home PC (RTX 4070 Ti SUPER, 16 GB),
LM quantised to 4-bit NF4 with bitsandbytes (bf16 compute); tokenizers, connectors and lm_head stay bf16.
Usage (VibeVoice venv): python run_vibevoice.py <wav_dir> <out_dir> <chunk_minutes|0> <meeting> [...]
chunk_minutes=0 -> whole recording in one pass (the model's advertised limit is ~60 min / 64K tokens)."""
import json, os, subprocess, sys, time
from pathlib import Path
import torch
from transformers import BitsAndBytesConfig
from vibevoice.modular.modeling_vibevoice_asr import VibeVoiceASRForConditionalGeneration
from vibevoice.processor.vibevoice_asr_processor import VibeVoiceASRProcessor

# Stock sdpa builds a dense N x N mask and falls back to the math kernel (61 GiB at ~34k tokens). Batch size is 1 with no padding, so use is_causal / no mask.
import torch.nn.functional as F
from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
from transformers.integrations.sdpa_attention import repeat_kv


def _causal_sdpa(module, query, key, value, attention_mask, dropout=0.0, scaling=None, is_causal=None, **kw):
    b, h, ql, dim = query.shape; kvh = key.shape[1]
    if ql == 1:
        # decode: fold the GQA group into the query axis so the 24k-token KV cache is never copied 7x per layer per step
        out = F.scaled_dot_product_attention(query.reshape(b, kvh, h // kvh, dim), key, value, attn_mask=None, scale=scaling)
        return out.reshape(b, h, 1, dim).transpose(1, 2).contiguous(), None
    key, value = repeat_kv(key, module.num_key_value_groups), repeat_kv(value, module.num_key_value_groups)
    out = F.scaled_dot_product_attention(query, key, value, attn_mask=None, scale=scaling, is_causal=ql == key.shape[2])
    return out.transpose(1, 2).contiguous(), None


ALL_ATTENTION_FUNCTIONS._global_mapping["sdpa"] = _causal_sdpa
wav_dir, out_dir, chunk_min = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3]); out_dir.mkdir(parents=True, exist_ok=True)
MP = str(Path(sys.argv[0]).resolve().parent / "vv_weights")
proc = VibeVoiceASRProcessor.from_pretrained(MP, language_model_pretrained_name="Qwen/Qwen2.5-7B")
q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True,
                       llm_int8_skip_modules=["lm_head", "acoustic_tokenizer", "semantic_tokenizer", "acoustic_connector", "semantic_connector"])
t0 = time.time()
model = VibeVoiceASRForConditionalGeneration.from_pretrained(MP, dtype=torch.bfloat16, quantization_config=q, device_map={"": 0},
                                                              attn_implementation="sdpa", trust_remote_code=True).eval()
# generate() needs only the last position's logits; the stock forward materialises seq_len x 152k-vocab logits (~9-17 GB at 28k tokens), which spills VRAM into system RAM on Windows
_lm_head_fwd = model.lm_head.forward
model.lm_head.forward = lambda x: _lm_head_fwd(x[:, -1:, :])
print("loaded in", round(time.time() - t0), "s; cuda GB", torch.cuda.memory_allocated() / 1e9, flush=True)


from transformers import StoppingCriteria, StoppingCriteriaList


class Progress(StoppingCriteria):
    """log decode speed every 500 generated tokens"""
    def __init__(self, n0): self.n0, self.t0 = n0, time.time()
    def __call__(self, input_ids, scores, **kw):
        n = input_ids.shape[1] - self.n0
        if n and n % 500 == 0: print(f"    gen {n} tok, {n / (time.time() - self.t0):.2f} tok/s", flush=True)
        return False


def transcribe(path):
    inp = proc(audio=[str(path)], sampling_rate=None, return_tensors="pt", padding=True, add_generation_prompt=True)
    inp = {k: v.to("cuda") if isinstance(v, torch.Tensor) else v for k, v in inp.items()}
    print("  input_ids", tuple(inp["input_ids"].shape), flush=True)
    with torch.no_grad():
        out = model.generate(**inp, max_new_tokens=32768, pad_token_id=proc.pad_id, eos_token_id=proc.tokenizer.eos_token_id, do_sample=False, stopping_criteria=StoppingCriteriaList([Progress(inp["input_ids"].shape[1])]))
    gen = out[0, inp["input_ids"].shape[1]:]
    eos = (gen == proc.tokenizer.eos_token_id).nonzero(as_tuple=True)[0]
    if len(eos): gen = gen[:eos[0] + 1]
    text = proc.decode(gen, skip_special_tokens=True)
    try: segs = proc.post_process_transcription(text)
    except Exception as e: print("parse fail", e); segs = []
    return text, segs, int(gen.shape[0])


for d in sys.argv[4:]:
    src = wav_dir / f"{d}.wav"
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)], capture_output=True, text=True).stdout)
    dur = min(dur, float(os.environ.get("CLIP_MIN", 1e9)) * 60)
    spans = [(0.0, dur)] if not chunk_min else [(a, min(a + chunk_min * 60, dur)) for a in range(0, int(dur), int(chunk_min * 60))]
    torch.cuda.reset_peak_memory_stats(); t0 = time.time(); turns, raws, ntok = [], [], 0
    for ci, (a, b) in enumerate(spans):
        whole = len(spans) == 1 and "CLIP_MIN" not in os.environ
        p = src if whole else out_dir / f"_{d}_c{ci}.wav"
        if not whole:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(a), "-t", str(b - a), "-i", str(src), str(p)], check=True)
        text, segs, n = transcribe(p); ntok += n; raws.append(text)
        for s in segs:
            try: turns.append([a + float(s["start_time"]), a + float(s["end_time"]), f"c{ci}_s{s['speaker_id']}"])
            except Exception: pass
        print(d, "chunk", ci, "segments", len(segs), "tokens", n, flush=True)
    tag = f"vv_nf4_chunk{int(chunk_min)}" + (f"_clip{os.environ['CLIP_MIN']}" if "CLIP_MIN" in os.environ else "")
    (out_dir / f"{d}__{tag}.json").write_text(json.dumps(turns))
    (out_dir / f"{d}__{tag}.raw.json").write_text(json.dumps(raws))
    (out_dir / f"{d}__{tag}_meta.json").write_text(json.dumps(dict(audio_s=dur, wall_s=time.time() - t0, peak_cuda_gb=torch.cuda.max_memory_allocated() / 1e9, gen_tokens=ntok, quant="bnb nf4 double-quant, bf16 compute")))
    print(d, "done wall", round(time.time() - t0), "s peak GB", torch.cuda.max_memory_allocated() / 1e9, flush=True)
print("VV_DONE")
