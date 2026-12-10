#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp==3.14.5", "numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1"]
# ///
"""One sentence, one answer, and looking closer, against the real Gemma (LIVE_OLLAMA=http://127.0.0.1:11510 for a tunnel to the PC), with no phone:
Conversation.words() is driven directly, with a fake ear and Harper and a folder of its own.
  ab:  ten sentences in a row, with the box in view. No sentence may have more than one answer.
  mid: the best-by date is only on the bottom, seen for under a second in the middle of the sentence. It must look closer and read it; a question that needs no picture mustn't (and, as the Operator isn't there yet, a question about the world is a request card with no spoken answer).
Run: scores/once.py [runs, default 3]"""
import asyncio, io, os, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from PIL import Image, ImageDraw, ImageFont

import conversation, fakes, gemma, store

SAY = ["what am I holding?", "what's the expiry date printed on the bottom of it?", "read me the serial number on the back", "turn all the heaters on except the basement",
       "what did I ask you about the heaters?", "what's two plus two", "what's the temperature in the living room?", "remind me to call the dentist on Friday", "actually make that Thursday", "how many of these do I have left?",
       "what's in my bedroom cupboard?", "ask caretaker what's in my garage"]
CUPBOARD = SAY[-2:]  # asked of the Operator, never answered from the camera
MID = (("what's the best by date on this box?", "2027"), ("read me the date on the bottom", "2027"), ("how many people live in France?", None))


def enc(im):
    b = io.BytesIO(); im.convert("RGB").save(b, "JPEG", quality=85); return b.getvalue()


front = Image.open(os.path.join(HERE, "box.png")).convert("RGB")
bottom = front.copy()
ImageDraw.Draw(bottom).rectangle((70, 260, 650, 1040), fill="#ddd")
for y, words in ((560, "BEST BY"), (640, "14 MAR 2027")):
    ImageDraw.Draw(bottom).text((90, y), words, fill="black", font=ImageFont.load_default(54))


def rig():
    store_dir = tempfile.mkdtemp()
    c = conversation.Conversation(fakes.FakeEar(), gemma.Gemma(), fakes.FakeVoice(), store.Store(store_dir), time.time, fakes.FakeOperator())
    out = []

    async def tell(m): out.append(m)

    async def blob(b): pass
    c.out = (tell, blob)
    return c, out


async def ab(k):
    c, out = rig(); doubles = 0; lines = []; sent = {}
    for text in SAY:
        now = time.time(); f = enc(front); c.eyes.frames.clear()
        for i in range(8): c.eyes.frames.append((now - 2.5 + i * .3, f))
        out.clear(); await c.words(text, {}, (now - 1.5, now)); await c.tasks.settle()
        a = [m for m in out if m["type"] == "answer"]; deep = [m["count"] for m in out if m["type"] == "deeper"]
        doubles += len(a) > 1
        if text in CUPBOARD: sent[text] = not a and any(r["kind"] == "question" and r["state"] == "sent" and r["from"] and r["from"][0] == next(m["at"] for m in out if m["type"] == "said") for r in c.requests)
        lines.append(f"{'DOUBLE ' if len(a) > 1 else ''}[{next(m['route'] for m in out if m['type'] == 'said')}] {text} -> {[m['text'] for m in a]}{' deeper ' + str(deep) if deep else ''}")
    print(f"ab run {k}: {len(SAY)} sentences, with two answers: {doubles}; to the Operator and not the camera: {sum(sent.values())}/{len(CUPBOARD)}", *lines, sep="\n   ", flush=True)
    return doubles == 0 and all(sent.values())


async def mid(k):
    good = 0
    for q, want in MID:
        c, out = rig(); now = time.time()
        for i in range(12): c.eyes.frames.append((now - 3.6 + i * .3, enc(bottom if i in (3, 4) else front)))
        await c.words(q, {}, (now - 3.4, now)); await c.tasks.settle()
        deep = [m["count"] for m in out if m["type"] == "deeper"]; a = [m["text"] for m in out if m["type"] == "answer"]
        ok = (len(a) == 1 and bool(deep) and want in a[0]) if want else (len(a) <= 1 and not deep); good += ok
        print("ok " if ok else "BAD", f"mid run {k}:", q, "deeper", deep, a, flush=True)
    return good == len(MID)


async def main(runs):
    gemma.Gemma().warm(); results = {"ab": 0, "mid": 0}
    for k in range(1, runs + 1):
        results["ab"] += await ab(k); results["mid"] += await mid(k)
    print(f"ab: {results['ab']}/{runs} runs with no double answer and both cupboard questions to the Operator. mid: {results['mid']}/{runs} runs with all 3 right.")
    return results["ab"] == runs and results["mid"] == runs

sys.exit(0 if asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 3)) else 1)
