#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1", "aiohttp==3.14.5"]
# ///
"""How the list-maker's time and answer grow over a long talk, against the real Gemma (LIVE_OLLAMA=http://127.0.0.1:11550 for a tunnel to the PC).
One request after another is said and answered, as in a long session; for some of them the time from the sentence to its card is printed with how many lines the list-maker was shown and how many requests it listed.
Run from this folder's parent: scores/long_talk.py [N] (default 60). LIVE_CODE=<folder> scores another copy of live/ (the "before")."""
import asyncio, os, sys, tempfile, time
sys.path.insert(0, os.environ.get("LIVE_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fakes, gemma, intents

ITEMS = "beans rice flour sugar salt pepper oats cereal pasta tomato-sauce tuna soup crackers peanut-butter jelly honey coffee tea cocoa raisins almonds walnuts popcorn pretzels chips salsa mustard ketchup mayo vinegar olive-oil canola-oil syrup pancake-mix muffin-mix baking-soda yeast cornstarch broth lentils chickpeas corn peas carrots spinach noodles ramen granola bars juice cider water lemonade napkins foil wrap bags".split()

async def main(n):
    with tempfile.TemporaryDirectory() as d:
        conv, *_ = fakes.make(d)
        conv.gemma = gemma.Gemma()
        calls = []
        real = intents.extract
        def timed(lines, g, **kw):
            t = time.time()
            try:
                got = real(lines, g, **kw)
            except Exception as e:
                calls.append((len(lines), None, time.time() - t, repr(e)[:60]))
                raise
            calls.append((len(lines), len(got), time.time() - t, ""))
            return got
        intents.extract = timed
        conv.gemma.warm()
        print(f"{'request':>7} {'lines shown':>11} {'listed':>6} {'seconds':>7}  card made")
        missing = 0
        for k in range(1, n + 1):
            conv.time.advance(3)
            name = ITEMS[(k - 1) % len(ITEMS)] + ("" if k <= len(ITEMS) else f"-{k}")
            at = conv.clock()
            conv.line(f"{at} add {name} to my bedroom cupboard")
            before = len(calls)
            t = time.time()
            await conv.extract(k)
            took = time.time() - t
            made = any(name.replace("-", " ").split()[0] in r["want"].lower().replace("-", " ") for r in conv.requests[-3:])
            missing += not made
            if k in (1, 5, 10, 20, 30, 40, 50, 60) or not made:
                shown, listed, secs, err = calls[-1] if len(calls) > before else (0, 0, 0, "no call")
                print(f"{k:>7} {shown:>11} {listed if listed is not None else 'FAIL':>6} {took:>7.1f}  {'yes' if made else 'NO ' + err}")
            ids = [r["id"] for r in conv.requests if r.get("state") == "sent"]
            if ids:
                await conv.answered(ids, "Done.")
        print(f"{n} requests: {missing} without a card; {sum(c[1] is None for c in calls)} list-maker failures; slowest pass {max(c[2] for c in calls):.1f} s, last 10 median {sorted(c[2] for c in calls[-10:])[5]:.1f} s")

asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 60))
