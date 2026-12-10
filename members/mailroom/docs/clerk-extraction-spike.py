"""Throwaway spike behind docs/NEXT.md task S — NOT part of the build.

Chunked action-item extraction plus a consolidation pass, run against a real steno
record. Kept because re-deriving it costs more than reading it, and because every
number in task S came out of this file.

    python3 docs/clerk-extraction-spike.py \
        $STENO_DATA/records/<machine>/<path>/<name>.mkv.json \
        gemma4:12b 1200

Third argument is the per-chunk token budget, which is the dial task S is still
undecided about: 1200 found 39 items on a 66-minute recording, 4000 found 15.
"""
import json, sys, time, urllib.request
from pathlib import Path

REC, MODEL, TOK = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
d = json.load(open(REC))
segs = d["segments"]

def call(prompt, ctx=40960):
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate",
        data=json.dumps({"model": MODEL, "prompt": prompt, "stream": True, "think": False,
            "options": {"temperature": 0, "seed": 0, "num_ctx": ctx}}).encode(),
        headers={"Content-Type": "application/json"})
    t0, out, meta = time.time(), [], {}
    with urllib.request.urlopen(req, timeout=1800) as r:
        for raw in r:
            if not raw.strip(): continue
            c = json.loads(raw)
            if c.get("response"): out.append(c["response"])
            if c.get("done"): meta = c
    txt = "".join(out); s, e = txt.find("{"), txt.rfind("}")
    try: obj = json.loads(txt[s:e+1])
    except Exception as ex: print(f"  !! PARSE FAIL: {ex}\n{txt[:400]}"); obj = {}
    return obj, time.time()-t0, meta.get("prompt_eval_count", 0)

# ---- chunk ----
chunks, cur, tok = [], [], 0
for s in segs:
    cur.append(s); tok += len(s["text"]) // 3
    if tok >= TOK: chunks.append(cur); cur, tok = [], 0
if cur: chunks.append(cur)

EXTRACT = """You are reading part of a verbatim transcript of a recorded meeting. It has NO speaker
labels, so you cannot know who is talking.

Extract every ACTION ITEM: anything someone committed to do, was asked to do, was invited to do, or
that was recommended. Include all of them.

For each:
- "action": one imperative sentence.
- "kind": "commitment" | "request" | "recommendation" | "opportunity".
- "accountable": the named person who will PERFORM the action, or null. Only name someone if the
  transcript names the performer. A person merely mentioned nearby is NOT the performer. Never guess.
- "selfAssigned": true if the speaker committed themselves ("I'll do it", "I can take that"), else false.
- "due": the words used for timing ("by Friday"), or null. Never invent.
- "saidAtSeconds": the integer seconds value in the [] marker on the line, as a number.
- "quote": the exact sentence from the transcript that is the evidence.

Also give "topic": one short line describing what this part of the recording was about.

Return ONLY JSON: {"topic": "...", "items": [...]}.

TRANSCRIPT PART:
%s
"""

CONSOLIDATE = """These action items were extracted independently from consecutive parts of ONE
recording, so the same item may appear more than once with different wording.

Produce the final list:
- Merge items that are the same real-world action. Keep the CLEAREST wording.
- When merging, keep the EARLIEST saidAtSeconds and its matching quote. Never alter a quote.
- Keep every distinct item. Do not drop anything you are unsure about.
- For each final item give "mergedFrom": the list of input ids you merged.
- Give the recording a "title": a short human name for the meeting, from the topics below.
- If the topics show this recording covers MORE THAN ONE distinct meeting, list them in "meetings"
  as short names; otherwise "meetings" is an empty list.

Return ONLY JSON: {"title": "...", "meetings": [...], "items": [...]} where each item has
action, kind, accountable, selfAssigned, due, saidAtSeconds, quote, mergedFrom.

TOPICS, in order:
%s

ITEMS:
%s
"""

t_all = time.time()
raw_items, topics, ex_time, ex_tok = [], [], 0, 0
for i, ch in enumerate(chunks):
    lines = "\n".join(f'[{int(s["start"])}] {s["text"].strip()}' for s in ch)
    obj, el, pt = call(EXTRACT % lines)
    ex_time += el; ex_tok += pt
    topics.append(obj.get("topic", "?"))
    for it in obj.get("items", []):
        it["_id"] = len(raw_items); raw_items.append(it)
    lo, hi = int(ch[0]["start"]), int(ch[-1]["end"])
    print(f"chunk{i+1} {lo//60:02d}:{lo%60:02d}-{hi//60:02d}:{hi%60:02d}  {el:.0f}s {pt}tok  {len(obj.get('items',[]))} items  topic={obj.get('topic')!r}")

print(f"\n--- RAW: {len(raw_items)} items from {len(chunks)} chunks in {ex_time:.0f}s ({ex_tok} prompt tok)\n")
for it in raw_items:
    print(f'  #{it["_id"]:2} {it.get("saidAtSeconds")}s kind={it.get("kind")} who={it.get("accountable")} self={it.get("selfAssigned")} due={it.get("due")}')
    print(f'       {it.get("action")}')

listing = "\n".join(
    f'id={it["_id"]} at={it.get("saidAtSeconds")}s kind={it.get("kind")} who={it.get("accountable")} '
    f'self={it.get("selfAssigned")} due={it.get("due")} action={it.get("action")!r} quote={str(it.get("quote"))[:160]!r}'
    for it in raw_items)
final, cel, ctok = call(CONSOLIDATE % ("\n".join(f"{i+1}. {t}" for i, t in enumerate(topics)), listing))

print(f"\n=== CONSOLIDATION: {cel:.0f}s, {ctok} prompt tok ===")
print(f'TITLE:    {final.get("title")!r}')
print(f'MEETINGS: {final.get("meetings")}')
out = final.get("items", [])
print(f'{len(raw_items)} raw -> {len(out)} final\n')
seen = set()
for it in out:
    seen |= set(it.get("mergedFrom") or [])
    m = it.get("saidAtSeconds") or 0
    print(f'  [{int(m)//60:02d}:{int(m)%60:02d}] kind={it.get("kind")} who={it.get("accountable")} self={it.get("selfAssigned")} due={it.get("due")} from={it.get("mergedFrom")}')
    print(f'      {it.get("action")}')
    print(f'      > {it.get("quote")}')
dropped = [i["_id"] for i in raw_items if i["_id"] not in seen]
print(f'\nRAW IDS NOT ACCOUNTED FOR IN mergedFrom: {dropped}')
print(f'=== TOTAL PIPELINE: {time.time()-t_all:.0f}s ===')
