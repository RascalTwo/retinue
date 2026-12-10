#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""How well the router sorts a sentence, against the real Gemma (LIVE_OLLAMA=http://127.0.0.1:11510 for a tunnel to the PC). The POC scored 41/45, with no pictures.
Run: scores/route.py"""
import os, sys, time
sys.path.insert(0, os.environ.get("LIVE_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # LIVE_CODE=<folder>: score another copy of live/ (the "before")
import gemma, understand
g = gemma.Gemma()
def d1(t): return understand.sort(g, t)[0]
C = """do Add this to my bedroom cupboard|put two of these in the kitchen freezer|remind me to buy milk tomorrow|turn the heater on in the living room|is my NAS okay?|tell the Operator to check the RAV4 email|take one of these off the list, I just ate it|how many boxes of cereal do I have left?|what's on my calendar this afternoon?|ask Claude to look into why that was slow|and that one too, same place|did the last one go through?|hey what's the temperature in the living room|cool turn all the heaters on|actually not the basement one|put two of these in the kitchen cupboard|And remind me on Friday to call the dentist.|never mind that last one|make it three instead|what's the weather tomorrow|save this wifi password|find me the cheapest one that gets here by Friday|is the garage door closed?|what's in my bedroom cupboard|ask caretaker what's in my bedroom cupboard
look what is this?|what colour is the box I'm holding?|can you read the date on the side?|is this one open?|how many cans do you see?|which of these two is bigger?|does this look ripe to you?|what am i holding|what does it say
chat hey, how's it going?|what's one plus two?|What is one plus seven?|what is twelve times three|thanks, that's perfect|what does UPC stand for?|tell me a joke|give me a name for a golden retriever|cool
none no I'm on the phone, one sec|um|hey mom, yeah I'll be down in a minute|No, mom. I'll be down in a minute.|hold on|okay let me think"""
# A sentence that carries on from a request a moment ago: (that request, the sentence, what it is)
P = [("add this to my bedroom cupboard", "And this to my bedroom cupboard.", "do"), ("add this to my bedroom cupboard", "and this one", "do"), ("add this to my bedroom cupboard", "and add this to my bedroom cupboard", "do"),
     ("remind me to buy milk", "and eggs", "do"), ("add this to my bedroom cupboard", "Okay.", "none"), ("add this to my bedroom cupboard", "Thank you.", "chat"), ("turn the heater on", "what's one plus seven", "chat")]
n = ok = lost = 0; secs = []; d1("warm")
for l in C.splitlines():
    w, rest = l.split(" ", 1)
    for t in rest.split("|"):
        a = time.time(); got = d1(t); secs.append(time.time() - a); n += 1
        ok += got == w; lost += w == "do" and got != "do"
        if got != w: print(f"   {t!r} wanted {w} got {got}")
after = 0
for prev, t, w in P:
    try: got = understand.sort(g, t, previous=prev)[0]
    except TypeError: got = understand.sort(g, t)[0]  # the code before this had no `previous`
    after += got == w
    if got != w: print(f"   after {prev!r}: {t!r} wanted {w} got {got}")
print(f"after a request a moment ago: {after}/{len(P)} right")
print(f"{ok}/{n} right; requests that wouldn't reach the list-maker: {lost}; median {sorted(secs)[n//2]*1000:.0f} ms, slowest {max(secs)*1000:.0f}")
