#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""How well the list-maker lists, against the real Gemma (LIVE_OLLAMA=http://127.0.0.1:11510 for a tunnel to the PC). The POC scored 12/14.
Run from this folder's parent: scores/intents.py [-v]. LIVE_CODE=<folder> scores another copy of live/ (the "before").
The last lines score what changes added: which requests wait for a tap (the model's risky flag and the word list, apart and together), and when a picture is called for."""
import os, sys, time
sys.path.insert(0, os.environ.get("LIVE_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gemma, intents

# (name, what's said, [(kind, words that must be in want or facts)], words that must not appear)
T = [
 ("groceries with corrections", "0:00 okay add these to my bedroom cupboard um this one\n0:05 [SEEN] barcode 111111111117\n0:09 and this one\n0:10 [SEEN] barcode 222222222224\n0:13 actually wait that one goes in the kitchen cupboard\n0:16 you already have this one so skip it\n0:17 [SEEN] barcode 884912484963\n0:21 and there's two of these same place as the first\n0:22 [SEEN] barcode 333333333331", [("change", ["111111111117", "bedroom"]), ("change", ["222222222224", "kitchen"]), ("change", ["333333333331", "bedroom", "2|two"])], ["884912484963"]),
 ("stock question", "0:00 how many of these do I have left\n0:02 [SEEN] barcode 884912379276", [("question", ["884912379276"])], []),
 ("mixed bag", "0:00 hey can you remind me on tuesday to call the dentist\n0:05 and uh is my NAS okay it was making a noise\n0:10 oh and turn the living room heater on", [("change", ["tuesday", "dentist"]), ("question", ["nas"]), ("change", ["heater", "living room"])], []),
 ("changes mind about time", "0:00 set up a meeting with sarah thursday at two\n0:06 no sorry make it three\n0:09 and tell her to bring the contract", [("change", ["sarah", "thursday", "3|three"]), ("change", ["contract"])], ["at two", "2:00"]),
 ("never mind", "0:00 order more printer paper\n0:04 actually never mind I found some", [], []),
 ("talking to someone else", "0:00 what's the weather tomorrow\n0:03 no mom the blue one it's in the closet\n0:06 okay sorry\n0:08 and add batteries to the shopping list", [("question", ["weather", "tomorrow"]), ("change", ["batteries"])], ["closet", "blue"]),
 ("work", "0:00 ask claude to look into why the concierge was slow this morning\n0:05 and have it check the PR I opened last night did the checks pass", [("change|question", ["claude", "concierge", "slow"]), ("question", ["pr", "checks"])], []),
 ("car part", "0:00 so this is the part number on the sway bar link for the rav4\n0:03 [SEEN] text 48820-42030\n0:06 find me the cheapest one that can get here by friday", [("change|question", ["48820-42030", "friday"])], []),
 ("wifi sticker", "0:00 save this wifi password somewhere for the guest room\n0:03 [SEEN] QR WIFI:S:Guest;T:WPA;P:hunter22;;", [("change", ["guest", "hunter22"])], []),
 ("only chatter", "0:00 um\n0:02 okay so let me think\n0:05 thanks that's great", [], []),
 ("camera question only", "0:00 what is this thing\n0:03 is it open", [], []),
 ("hand correction wins", "0:00 add three cans of beans to the basement\n0:05 [USER] removed: Add three cans of beans to the basement\n0:09 and add one jar of salsa to the kitchen fridge", [("change", ["salsa", "kitchen fridge"])], ["beans"]),
 ("hand edit wins", "0:00 add three cans of beans to the basement\n0:05 [USER] changed \"Add three cans of beans to the basement\" to \"Add four cans of chili beans to the basement freezer\"", [("change", ["four|4", "chili", "freezer"])], ["three"]),
 ("asking someone", "0:00 ask caretaker what's in my bedroom cupboard", [("question", ["bedroom cupboard"])], []),
 ("their own things", "0:00 what's in my bedroom cupboard", [("question", ["bedroom cupboard"])], []),
 ("bare ask is nothing", "0:43 Ask caretaker.", [], []),
 ("bare ask, in the real session", "0:06 (chat) can you hear me\n0:16 (about the camera) okay uh what is this\n0:29 tell me what is in my um grocery my bedroom uh cupboard\n0:36 (chat) Hello\n0:43 Ask caretaker.", [("question", ["bedroom cupboard"])], ["caretaker"]),
 ("and this, after an add", "0:00 okay i'm gonna want you to add this to my bedroom cupboard here's the code\n0:10 [SEEN] barcode 038000175916\n0:11 And this to my bedroom cupboard.\n0:28 [SEEN] barcode 038000298356", [("change", ["038000175916", "bedroom"]), ("change", ["038000298356", "bedroom"])], []),
 ("stray ask, as in the real session", "44:49 (not for you) ask caretaker\n44:55 (chat) what is one plus seven\n45:01 Add a reminder called Live test for tomorrow at nine.", [("change", ["reminder", "live test"])], ["caretaker", "plus seven"]),
 ("delete what was just added", "SENT: Add a reminder called Live test for tomorrow at nine.\n45:01 Add a reminder called Live test for tomorrow at nine.\n46:41 Delete the reminder called Live test.", [("change", ["delete", "live test"])], []),
 ("remove what was just added", "SENT: Add milk to the shopping list.\n45:01 Add milk to the shopping list.\n46:41 Remove milk from the shopping list.", [("change", ["remove", "milk"])], []),
 ("turn off what was turned on", "SENT: Turn the heater on.\n45:01 Turn the heater on.\n46:41 Turn the heater off.", [("change", ["off", "heater"])], []),
 ("never mind after it went", "SENT: Turn the heater on.\n45:01 Turn the heater on.\n46:41 never mind the heater", [], []),
 ("repeat is one", "0:00 turn off the office lights\n0:04 yeah the office lights turn them off please", [("change", ["office"])], []),
]
def has(text, w): return any(x in text for x in w.split("|"))
def lines_for(text):
    """"SENT: x" rows are requests already sent, put in the lines as production does: first in new words (with_sent), or last in the old ones before it existed."""
    rows = text.split("\n"); sent = [r[6:] for r in rows if r.startswith("SENT: ")]; spoken = [r for r in rows if not r.startswith("SENT: ")]
    if hasattr(intents, "with_sent"): return intents.with_sent(spoken, sent)
    return [*spoken, *(f"[SENT] already being done, never list it again: {w}" for w in sent)]
g = gemma.Gemma(); g.warm(); ok = 0; secs = []; flips = 0
for name, text, want, ban in T:
    a = time.time(); got = intents.extract(lines_for(text), g); secs.append(time.time() - a); bad = []
    if len(got) != len(want): bad.append(f"{len(got)} requests, wanted {len(want)}")
    for (kind, words), r in zip(want, got):
        t = (r["want"] + " " + " ".join(r["facts"])).lower()
        if r["kind"] not in kind.split("|"): bad.append(f"kind {r['kind']} wanted {kind}"); flips += r["kind"] == "change"
        bad += [f"missing {w}" for w in words if not has(t, w)]
    every = " ".join(r["want"].lower() for r in got); bad += [f"should not have {b}" for b in ban if b in every + " ".join(sum((r["facts"] for r in got), []))]
    ok += not bad; print("ok " if not bad else "BAD", f"{secs[-1]:.1f}s", name, "" if not bad else bad)
    if bad or "-v" in sys.argv:
        for r in got: print("       ", r["kind"], "|", r["want"], "|", r["facts"], "|", r["unsure"])
ok0 = ok
print(f"{ok}/{len(T)} right, questions turned into changes: {flips}, median {sorted(secs)[len(secs)//2]:.1f} s, slowest {max(secs):.1f} s")

if not hasattr(intents, "hard_to_undo"): sys.exit(0)  # the code before changes had neither
# Hard to undo: each line is one request said alone. (said, must wait for a tap)
RISK = [("delete the old photos from the basement hard drive", 1), ("email Sam the invoice", 1), ("order more printer paper", 1), ("unlock the front door", 1), ("buy more milk", 1), ("tell her to bring the contract", 1),
        ("remove the beans from the basement list", 1), ("text my sister that I'll be late", 1), ("disarm the alarm", 1), ("open the garage door", 1),
        ("remind me on tuesday to call the dentist", 0), ("add three cans of beans to the basement", 0), ("turn the living room heater on", 0), ("turn off the office lights", 0), ("add batteries to the shopping list", 0),
        ("save this wifi password for the guest room", 0), ("remind me tomorrow to email the landlord", 0), ("move the paint to the garage shelf", 0)]
model = rule = both = 0; ra = []
for said, want in RISK:
    got = intents.extract([f"0:00 {said}"], g); rs = [r for r in got if r["kind"] == "change"]
    m, w = int(any(r.get("risky") for r in rs)), int(bool(rs) and intents.hard_to_undo(rs[0]) if rs else 0)
    r_ = int(bool(intents.HARD.search(said)) and not intents.SELF.match(said)); model += m == want; rule += r_ == want; both += w == want
    if w != want: ra.append((said, want, m, r_))
print(f"hard to undo, {len(RISK)} sentences: model alone {model}, word list alone {rule}, together (as used) {both}", ra or "")
# A picture goes only when the words and codes can't do it. (lines, picture wanted)
PIC = [("0:00 add this to my bedroom cupboard\n0:01 [SEEN] in view: A blurry object, a yellow and pink box with HOT CHOCO text", 1), ("0:00 put this in the garage\n0:01 [SEEN] in view: a blurry grey thing", 1),
       ("0:00 add this to my bedroom cupboard\n0:01 [SEEN] barcode 038000175916", 0), ("0:00 add two of these to the kitchen cupboard\n0:02 [SEEN] in view: Cheez-It Extra Toasty crackers 12.4 oz\n0:03 [SEEN] barcode 888109113742", 0),
       ("0:00 remind me to call the dentist on friday", 0), ("0:00 turn the heater on", 0)]
pic = 0
for lines, want in PIC:
    got = [r for r in intents.extract(lines.split("\n"), g) if r["kind"] == "change"]
    said = int(bool(got) and bool(got[0].get("needs_picture")) and bool(got[0]["shown"])); pic += said == want
    if said != want: print("   picture", want, "got", said, "|", got[0]["want"] if got else None, got[0]["facts"] if got else None)
print(f"picture called for, {len(PIC)} cases: {pic} right")
