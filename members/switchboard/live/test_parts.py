#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp==3.14.5", "numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1"]
# ///
"""The small parts on their own, where a rule has many cases: the barcode rule, picking pictures, cutting speech into sentences, the voice's fallbacks, the file. Run: ./test_parts.py"""

import asyncio, faulthandler, io, logging, os, tempfile, wave
import numpy, zxingcpp
from PIL import Image

import ask_operator, busy, tasks, conversation, ear, eyes, fakes, gemma, intents, store, voice

logging.disable(logging.CRITICAL)
faulthandler.dump_traceback_later(300, exit=True)  # a hang is a failure, with its stack: the whole file takes about 10 s
CODE = ("barcode", "5901234123457")


def barcodes():
    # GIVEN a code, THEN it is announced on its second read, not its first, and then not again for 6 seconds
    clock = fakes.Clock()
    e = eyes.Eyes(clock)
    assert e.confirm(*CODE) is None
    clock.advance(1)
    assert e.confirm(*CODE) == "5901234123457"
    clock.advance(5.9)
    assert e.confirm(*CODE) is None  # still the same one
    clock.advance(6.5)  # six seconds since the last read: news again, but it takes a second read
    assert e.confirm(*CODE) is None
    clock.advance(1)
    assert e.confirm(*CODE) == "5901234123457"
    # a first read is forgotten when the second comes too late
    clock.advance(30)
    assert e.confirm("QR", "WIFI:S:x;;") is None
    clock.advance(2)
    assert e.confirm("QR", "WIFI:S:x;;") is None
    # the phone reads a UPC-A as an EAN-13 with a leading 0: it is the same code
    clock.advance(30)
    assert e.confirm("barcode", "0123456789012") is None
    clock.advance(0.5)
    assert e.confirm("barcode", "123456789012") == "123456789012"
    # and the server's own reading finds a real one in a picture
    image = io.BytesIO()
    bars = numpy.array(
        zxingcpp.write_barcode_to_image(zxingcpp.create_barcode("5901234123457", zxingcpp.BarcodeFormat.EAN13), scale=3)
    )
    Image.fromarray(bars).convert("RGB").save(image, "JPEG")
    assert eyes.scan(image.getvalue()) == [CODE]
    assert eyes.scan(b"not a picture") == []


def looking():
    # GIVEN pictures through a sentence, THEN three that differ are picked, and everything gives eight
    clock = fakes.Clock()
    e = eyes.Eyes(clock)
    colors = ["#c8a050"] * 4 + ["#e0e0e0"] * 4 + ["#306090"] * 4
    for c in colors:
        e.look(fakes.jpeg(c))
        clock.advance(0.3)
    span = (1000.0, 1000.0 + 3.3)
    assert len(e.pick(span)) == 3 and len(e.everything(span)) == 8
    assert len(e.pick((1000.0, 1000.2))) == 1  # one picture is as many as there are
    # no picture within the span, but one in the last 5 seconds: it is what they are looking at
    clock.advance(2)
    assert len(e.pick((clock() - 0.5, clock()))) == 1
    clock.advance(10)
    assert e.pick((clock() - 0.5, clock())) == []
    # WHEN the camera goes off, THEN everything held is dropped and nothing new is taken
    e.off()
    assert not e.frames and e.look(fakes.jpeg("#fff")) == [] and not e.frames
    # the whole picture of a thumbnail is kept, up to a limit, and is only in memory
    e.on = True
    for i in range(eyes.KEEP_PICTURES + 5):
        e.thumb(fakes.jpeg("#fff"))
    assert len(e.pics) == eyes.KEEP_PICTURES


async def hearing():
    # GIVEN a quiet room, THEN loud audio starts a sentence, partial words come while it goes on, and quiet ends it
    clock, heard = fakes.Clock(), fakes.FakeEar()
    seen = []

    async def hush():
        seen.append("hush")

    async def partial(text, ms):
        seen.append(("partial", text))

    async def said(text, ms, began, ended, at):
        seen.append(("said", text, round(began, 1), round(ended, 1)))

    async def go(listener, seconds, amplitude):
        for _ in range(round(seconds * 10)):
            await listener.feed(fakes.tone(0.1, amplitude))
            clock.advance(0.1)
            await asyncio.sleep(0)

    heard.text = "hello there"
    l = ear.Listener(heard, hush, partial, said, clock)
    await go(l, 1, 40)  # the room
    await go(l, 1.5, 8000)
    await go(l, ear.QUIET_S + 0.3, 40)  # enough quiet to end it, whatever the setting
    await l.tasks.settle()
    assert seen[0] == "hush" and ("partial", "hello there") in seen and seen[-1][:2] == ("said", "hello there")
    assert seen.count("hush") == 1 and sum(1 for x in seen if x[0] == "said") == 1
    assert (
        1000.5 <= seen[-1][2] <= 1001.0 and 1002.2 <= seen[-1][3] <= 1002.7
    )  # began just before the loud (the room kept for it), ended where the quiet began

    # WHEN they talk for more than 15 seconds, THEN it is cut into a sentence anyway
    seen.clear()
    for i in range(165):  # real speech dips now and then, which keeps the room's level in what the floor is made from
        await l.feed(fakes.tone(0.1, 40 if i % 5 == 4 else 8000))
        clock.advance(0.1)
    await l.tasks.settle()
    assert [x[0] for x in seen if x != "hush"].count("said") == 1 and clock() < 1100

    # WHEN the phone itself is speaking, THEN it takes more to talk over it: the same sound doesn't start a sentence
    seen.clear()
    l = ear.Listener(heard, hush, partial, said, clock)
    await go(l, 1, 40)
    l.speaking = True
    await go(l, 1, 150)  # 5x the room: enough on a quiet phone, not over its own voice
    assert seen == []
    await go(l, 1, 400)
    assert seen[:1] == ["hush"]
    # audio that arrives in pieces that don't divide into 100 ms is kept for the next
    l = ear.Listener(heard, hush, partial, said, clock)
    await l.feed(b"\x01\x00" * 800)
    assert len(l.left) == 1600


FAKE_WORKER = """import json, struct, sys
src = sys.stdin.buffer
print(json.dumps({"ready": True}), flush=True)
while len(h := src.read(4)) == 4:
    n = struct.unpack("<I", h)[0]; b = src.read(n)
    if n == 4 * 3: print("noise", flush=True); print(json.dumps({"error": "RuntimeError: out of memory", "ms": 1}), flush=True)  # a line that isn't JSON first
    elif n == 4 * 4: sys.exit(1)
    else: print(json.dumps({"text": f"{n // 4} samples", "ms": 7}), flush=True)
"""


async def the_ear():
    # GIVEN the real Ear speaking to a worker that follows its protocol, THEN audio goes in and text comes out
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "ear_worker.py"), "w") as f:
        f.write(FAKE_WORKER)
    ear.HERE, ear.PYTHON, ear.LOG = folder, __import__("sys").executable, os.path.join(folder, "ear.log")
    e = ear.Ear()
    try:
        await e.hear(b"\0\0")
        raise SystemExit("a transcriber that wasn't started was asked")
    except ear.EarError:
        pass
    await e.start()
    assert await e.hear(b"\0\0" * 5) == ("5 samples", 7)
    # WHEN it fails on this audio, THEN that is an error and not empty text, and the next audio is still heard
    try:
        await e.hear(b"\0\0" * 3)
        raise SystemExit("a failure came back as text")
    except ear.EarError as x:
        assert "out of memory" in str(x) and e.ready
    assert (await e.hear(b"\0\0" * 5))[0] == "5 samples"
    # WHEN another sentence holds it, THEN a caller that will only wait a little is told it is busy, and one that waits gets its turn
    await e.lock.acquire()
    try:
        await e.hear(b"\0\0", wait=0.05)
        raise SystemExit("waited for nothing")
    except ear.EarBusy:
        pass
    later = asyncio.create_task(e.hear(b"\0\0" * 5))
    await asyncio.sleep(0.05)
    assert not later.done()
    e.lock.release()
    assert (await later)[0] == "5 samples"
    # WHEN the process dies, THEN it is an error, and it stays one: the phone is told it isn't ready
    try:
        await e.hear(b"\0\0" * 4)
        raise SystemExit("a dead transcriber answered")
    except ear.EarError:
        assert not e.ready
    try:
        await e.hear(b"\0\0")
        raise SystemExit("a dead transcriber answered")
    except ear.EarError:
        pass


async def long_recordings():
    # GIVEN 5 minutes with a quiet moment near 100 s and 200 s, THEN it is cut there and nowhere else, and nothing is lost
    rate = 16000
    audio = bytearray(fakes.tone(300, 8000))
    for at in (97.3, 203.1):
        audio[round(at * rate) * 2 : round(at * rate) * 2 + 3200] = bytes(3200)  # 100 ms of silence
    pieces = ear.cut(bytes(audio))
    assert len(pieces) == 3 and b"".join(pieces) == bytes(audio)
    assert abs(len(pieces[0]) / 2 / rate - 97.35) < 0.1 and all(len(p) / 2 / rate <= 120 for p in pieces), [len(p) / 32000 for p in pieces]
    # WHEN it is 2 minutes or less, THEN it is one piece, untouched
    assert ear.cut(fakes.tone(120, 8000)) == [fakes.tone(120, 8000)] and ear.cut(b"") == [b""]
    # THEN the pieces are heard one by one and the words joined; a piece that fails fails the recording
    e = fakes.FakeEar()
    e.text = " two  words "
    assert await ear.hear_all(e, bytes(audio)) == ("two words two words two words", 15, 3) and len(e.heard) == 3

    class Fails(fakes.FakeEar):
        async def hear(self, pcm16, wait=None):
            if len(self.heard) == 1:
                raise ear.EarBusy("busy")
            return await super().hear(pcm16, wait)

    try:
        await ear.hear_all(Fails(), bytes(audio))
        raise SystemExit("half a recording was returned")
    except ear.EarBusy:
        pass


async def speaking():
    # GIVEN Harper, THEN an answer is a WAV, and a failure, a slow engine or no engine is None, for the phone's voice
    data = voice.wav(numpy.sin(numpy.arange(2400) / 10).astype("float32"), 24000)
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 24000, 2400)
    assert voice.wav(numpy.array([2.0, -2.0], "float32"), 8000)[44:] == b"\xff\x7f\x01\x80"  # clipped, not wrapped
    calls = []
    v = voice.Voice(lambda: lambda text: calls.append(text) or data)
    assert not v.ready and await v.say("hi") is None  # before it has loaded
    await v.start()
    assert v.ready and await v.say("hi" * 1000) == data and len(calls[0]) == voice.MAX_CHARS
    v = voice.Voice(lambda: 1 / 0)
    await v.start()
    assert not v.ready and await v.say("hi") is None  # the engine didn't load
    broken = voice.Voice(lambda: lambda text: 1 / 0)
    await broken.start()
    assert await broken.say("hi") is None
    voice.GIVE_UP_S = 0.05
    slow = voice.Voice(lambda: lambda text: __import__("time").sleep(0.5))
    await slow.start()
    assert await slow.say("hi") is None


def saving():
    # GIVEN a file, THEN records come back in order, from the last Start over, and a torn last line from a crash is skipped
    with tempfile.TemporaryDirectory() as d:
        s = store.Store(d, fakes.Clock())
        assert s.records() == []
        s.append("line", text="one")
        s.append("over")
        s.append("line", text="two ü")
        s.append("line", text="three")
        with open(s.path, "a", encoding="utf-8") as f:
            f.write('{"k": "line", "te')
        assert [r["text"] for r in s.records()] == ["two ü", "three"]
        assert open(s.path, encoding="utf-8").read().count("\n") == 4  # nothing was rewritten
        # WHEN the disk refuses, THEN the conversation carries on
        os.chmod(s.path, 0o400)
        s.append("line", text="four")
        os.chmod(s.path, 0o600)


def finding_out():
    # GIVEN the list-maker called a request a change, THEN a request phrased as asking someone, or finding out, is a question, and a change that merely mentions one stays a change
    def kinds(*wants):
        class G:
            def ask(self, *a, **k):
                return {"requests": [{"want": w, "kind": "change", "facts": [], "unsure": "", "from": [], "shown": False} for w in wants]}

        return [r["kind"] for r in intents.extract(["0:00 x"], G())]

    assert kinds(
        "Ask caretaker what's in my bedroom cupboard.",  # the one from the real conversation
        "ask the plumber when he can come",
        "Ask Claude to look into why the concierge was slow this morning.",
        "Have Claude check if the checks passed for the PR opened last night.",
        "Check whether the garage door is closed",
        "Find out what time the pharmacy shuts",
    ) == ["question"] * 6
    assert kinds(
        "Remind me to check if the oven is off",
        "Ask Claude to set the thermostat to 20",
        "Tell mom the blue one is in the closet",
        "Turn the heater on",
        "Order more paper, and see whether it ships by Friday",
    ) == ["change"] * 5


def hard_to_undo():
    # GIVEN a change, THEN it waits for a tap when it deletes or removes, tells or sends to a person, buys or orders, unlocks or disarms, by its words or the model's say-so; and not when it only adds, moves, switches, or reminds them
    c = lambda want, risky=False: {"kind": "change", "want": want, "risky": risky}
    for want in ("Delete the old photos", "Remove the beans from the basement", "Throw away the old paint", "Email Sam the invoice", "Text my sister that I'll be late",
                 "Tell Sarah to bring the contract", "Set up a meeting with Sarah on Thursday", "Order more printer paper", "Buy milk", "Pay the electric bill",
                 "Unlock the front door", "Open the garage door", "Disarm the alarm", "Cancel my subscription", "Take one of these off the list", "Reply to Dana's email"):
        assert intents.hard_to_undo(c(want)), want
    for want in ("Add 038000175916 to the bedroom cupboard", "Add three cans of beans to the basement", "Turn the living room heater on", "Turn off the office lights", "Save the wifi password for the guest room",
                 "Move the paint to the garage shelf", "Remind me on Tuesday to call the dentist", "Remind me tomorrow to email the landlord", "Add a reminder to order paper", "Add milk to my shopping list", "Set a timer for ten minutes"):
        assert not intents.hard_to_undo(c(want)), want
    assert intents.hard_to_undo(c("Do the thing with the account", risky=True))  # the model's say-so alone is enough
    assert not intents.hard_to_undo(c("Remind me to delete the old photos", risky=True))  # a reminder to themselves does nothing to anyone
    assert not intents.hard_to_undo({"kind": "question", "want": "Did the order go through?", "risky": True})  # a question changes nothing


def bare_ask():
    # GIVEN the list-maker made a request of "Ask caretaker.", THEN there is none; asking about something is still one
    class G:
        def ask(self, *a, **k):
            return {"requests": [{"want": w, "kind": "change", "facts": [], "unsure": "", "from": [], "shown": False, "risky": False, "needs_picture": False} for w in WANTS]}

    for bare in ("Ask caretaker.", "Ask the caretaker", "ask Claude", "Tell Sarah.", "Ping the Operator"):
        WANTS = [bare, "Turn the heater on."]
        assert [r["want"] for r in intents.extract(["0:00 x"], G())] == ["Turn the heater on."], bare
    WANTS = ["Ask caretaker what is in my bedroom cupboard.", "Tell Sarah to bring the contract."]
    assert [r["want"] for r in intents.extract(["0:00 x"], G())] == WANTS


def invented_requests():
    # GIVEN the list-maker made a request from sentences the router said weren't requests, or from nothing but an ask, THEN it is dropped; one made from a real sentence stays; and what was sent comes first in the lines it reads
    class G:
        def ask(self, *a, **k):
            r = lambda want, at: {"want": want, "kind": "change", "facts": [], "unsure": "", "from": at, "shown": False, "risky": False, "needs_picture": False}
            return {"requests": [r("Tell the caretaker to perform the task.", ["44:49"]), r("Order paper.", ["44:50"]), r("Do chat things.", ["44:55", "44:56"]),
                                 r("Tell the caretaker to perform the task.", ["45:00"]), r("Add milk.", ["45:01"]), r("Add eggs.", ["44:50", "45:01"])]}

    lines = ["44:49 (not for you) ask caretaker", "44:50 (not for you) hmm", "44:55 (chat) what is one plus seven", "44:56 (chat) thanks", "45:00 ask caretaker", "45:01 add milk"]
    got = [r["want"] for r in intents.extract(lines, G())]
    assert "Order paper." not in got and "Do chat things." not in got  # only from sentences that weren't requests
    assert got == ["Add milk.", "Add eggs."]  # "ask caretaker" said as a request is nothing either; a request from a real sentence beside a tagged one stays
    for bare in ("Tell the caretaker to perform the task.", "Ask the caretaker to do the task", "ask Claude to handle it"):
        assert intents.BARE.match(bare), bare
    for real in ("Ask the caretaker to turn off the heater", "Tell Sarah to bring the contract", "Ask Claude to check the PR"):
        assert not intents.BARE.match(real), real
    assert intents.with_sent(["45:01 a", "46:41 b"], ["x", "y"]) == [intents.SENT + "x", intents.SENT + "y", "45:01 a", "46:41 b"]
    assert "NEW request" in intents.SENT and "never list it again" in intents.SENT


def asking_the_operator():
    # THEN the Operator is sent a question as a question, with the values that belong to it and the note to change nothing; several go as one numbered message; and switchboard's reply is read strictly
    q = lambda want, *facts: {"want": want, "kind": "question", "facts": list(facts)}
    c = lambda want, *facts: {"want": want, "kind": "change", "facts": list(facts)}
    r = q("How many of these do I have left.", "884912379276")
    assert conversation.asking([r]) == f"{conversation.ASK}\n\nHow many of these do I have left? (884912379276)"
    assert conversation.asking([q("Is it open?")]).endswith("\n\nIs it open?")
    assert conversation.asking([r, q("Is it open?")]).endswith(
        "starting with its number.\n\n1. How many of these do I have left? (884912379276)\n2. Is it open?"
    )
    # a change is one plain sentence with its exact values, under the note to carry it out, and several are numbered the same way
    add = c("Add 038000175916 to the bedroom cupboard", "038000175916", "2")
    assert conversation.asking([add]) == f"{conversation.DO}\n\nAdd 038000175916 to the bedroom cupboard (2)."  # a value already in the words isn't said twice
    assert "request to carry out" in conversation.DO and "Change nothing" not in conversation.DO and "caretaker" in conversation.DO
    assert conversation.asking([add, c("Turn the heater on.")]).endswith("There are 2 requests. Answer each on its own line, starting with its number.\n\n1. Add 038000175916 to the bedroom cupboard (2).\n2. Turn the heater on.")
    assert conversation.by_number("1. Yes.\n2) No, two.\n3.  Maybe", 3) == ["Yes.", "No, two.", "Maybe"]
    assert conversation.by_number("1. Yes. It is 2. Odd.", 2) is None  # numbers have to start lines
    assert conversation.by_number("Yes.\n2. No.", 2) is None and conversation.by_number("1. a\n3. b", 2) is None
    import http.server, threading

    seen = {}

    class Door(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            seen["body"] = __import__("json").loads(raw) if raw else None
            seen["auth"], seen["path"] = self.headers["Authorization"], self.path
            out = Door.say.encode()
            self.send_response(Door.status)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Door)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    op = ask_operator.Operator(lambda: "s3cret", f"http://127.0.0.1:{server.server_port}")
    Door.status, Door.say = 200, "Sent to Operator"
    op.send(["r1", "r2"], "question")
    assert seen == {"body": {"text": "question", "to": "operator", "live": ["r1", "r2"]}, "auth": "Bearer s3cret", "path": "/voice"}  # no files: the message is as it was
    seen.clear(); Door.status, Door.say = 200, "Waking"
    asyncio.run(op.wake())
    assert seen["path"] == "/operator/wake" and seen["auth"] == "Bearer s3cret"  # and no words: nothing is sent to the Operator
    Door.status, Door.say = 200, "Sent to Operator"
    for status, said in ((200, "Mac asleep, not sent"), (429, "Too many messages, not sent"), (401, "Refused")):
        Door.status, Door.say = status, said
        try:
            op.send(["r1"], "q")
            raise SystemExit(f"{status} {said} counted as sent")
        except OSError as e:
            assert said in str(e)
    server.shutdown()
    try:
        op.send(["r1"], "q", timeout=1)  # nothing is listening
        raise SystemExit("sent to nobody")
    except OSError:
        pass


def sending_pictures():
    # GIVEN a fake switchboard with /media and /voice, WHEN a request goes with two pictures, THEN each is one piece to /media, and the message lists them as PRIVATE unless kept; a refused upload sends no message
    import http.server, json, re, threading

    got = {"media": [], "voice": []}

    class Door(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            assert self.headers["Authorization"] == "Bearer s3cret"
            if self.path == "/media":
                h = self.headers
                got["media"].append((h["X-Media-Id"], h["X-Media-Offset"], h["X-Media-Size"], body))
                out, status = json.dumps({"have": len(body)}), Door.media_status
            else:
                got["voice"].append(json.loads(body))
                out, status = "Sent to Operator", 200
            self.send_response(status)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out.encode())

        def log_message(self, *a):
            pass

    Door.media_status = 200
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Door)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    op = ask_operator.Operator(lambda: "s3cret", f"http://127.0.0.1:{server.server_port}")
    pics = [b"\xff\xd8first", b"\xff\xd8second!"]
    op.send(["r1"], "Add this to the cupboard.", pics)
    [msg] = got["voice"]
    assert [(m[1], m[2], m[3]) for m in got["media"]] == [("0", str(len(p)), p) for p in pics]  # one piece each, from the start
    assert all(re.fullmatch(r"[0-9a-f]{32}", m[0]) for m in got["media"])  # the id switchboard accepts as a name
    assert msg["media"] == [{"id": m[0], "size": len(m[3]), "name": f"live-{i}.jpg", "private": True} for i, m in enumerate(got["media"], 1)]  # private unless said
    assert msg["to"] == "operator" and msg["live"] == ["r1"] and msg["text"] == "Add this to the cupboard."
    op.send(["r2"], "again", pics[:1], keep=True)
    assert got["voice"][1]["media"][0]["private"] is False  # "Keep pictures" on: an ordinary upload
    assert len({m[0] for m in got["media"]}) == 3  # a fresh id every time: a retry never finds half a file
    Door.media_status, sent = 507, len(got["voice"])
    try:
        op.send(["r3"], "x", pics)
        raise SystemExit("a refused picture counted as sent")
    except OSError as e:
        assert "507" in str(e) and len(got["voice"]) == sent  # no message went without its pictures
    try:
        op.send(["r4"], "x", [b"x" * (ask_operator.MAX_PIECE + 1)])
        raise SystemExit("a picture too big was sent")
    except OSError:
        pass
    server.shutdown()


def asking_by_words():
    # GIVEN no list-maker, THEN a question word first or a closing ? is a question, and a polite request or an order never is
    for ask in ("What's the temperature in the living room", "how many cans of beans are left", "Is the garage door closed?", "did the last one go through", "Ask Claude what's in my bedroom cupboard",
                "hey, are the heaters on", "the heaters are on?", "Do you know if the NAS is okay"):
        assert intents.asks_by_words(ask), ask
    for do in ("Add milk to my shopping list", "Turn the heater on in the living room", "Could you turn the heater on?", "Can you remind me to call the dentist", "Please tell Sam I'm late",
               "Do the dishes reminder for six", "Remind me what to buy on Friday", "make it three instead", "And this to my bedroom cupboard."):
        assert not intents.asks_by_words(do), do


def judging_busy():
    # GIVEN the readings, THEN the file or a named program is enough, a hard-working program is enough, a full-screen one needs only a little, and a quiet desktop is never busy
    assert busy.judge(flag=True) and busy.judge(program="game.exe") and busy.judge(top3d=45)
    assert busy.judge(fullscreen=True, top3d=12) and busy.judge(fullscreen=True, top3d=0) is None
    assert busy.judge(top3d=29) is None and busy.judge(top3d=6.4) is None and busy.judge(fullscreen=False, top3d=12) is None
    assert "game.exe" in busy.judge(program="game.exe")


def debouncing():
    # GIVEN readings, THEN busy takes ENTER bad ones in a row and free takes LEAVE good ones, and one stray reading either way changes nothing
    d = busy.Debounce(2, 3)
    assert [d.feed(x) for x in (None, "g", None, "g", None)] == [None] * 5 and not d.busy  # a blip is not a game
    assert [d.feed(x) for x in ("g", "g")] == [None, True] and d.busy and d.why == "g"
    assert [d.feed(x) for x in (None, None, "g", None, None)] == [None] * 5 and d.busy  # alt-tabbed out for a moment: still busy
    d.feed("g")
    assert [d.feed(x) for x in (None, None, None)] == [None, None, False] and not d.busy


def reading_the_card():
    # GIVEN typeperf's answer, THEN the busiest program's 3D use is found, adding up one program's engines; nothing to read is 0
    head = r'"(PDH-CSV 4.0)","\\PC\GPU Engine(pid_2516_luid_0x0_0x1_phys_0_eng_0_engtype_3D)\Utilization Percentage","\\PC\GPU Engine(pid_700_luid_0x0_0x1_phys_0_eng_0_engtype_3D)\Utilization Percentage","\\PC\GPU Engine(pid_700_luid_0x0_0x1_phys_0_eng_1_engtype_3D)\Utilization Percentage"'
    assert busy.top_3d("\n" + head + '\n"11/26/2026 01:00:00.000","6.5","31.25","20.5"\n') == 51.75
    assert busy.top_3d("\n" + head + '\n"x","6.5","","0"\n') == 6.5
    assert busy.top_3d("Error: No valid counters.") == 0 == busy.top_3d("")
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "busy-programs.txt")
        assert busy.names(f) == set()  # no file: no names
        open(f, "w").write("# games\nCyberpunk2077.exe\n\n  Factorio.EXE \n")
        assert busy.names(f) == {"cyberpunk2077.exe", "factorio.exe"}


async def settling():
    # GIVEN a task that never ends, THEN settle fails after its limit naming the task; GIVEN tasks that have finished, THEN it returns at once even before their done-callbacks ran
    t = tasks.Tasks()

    async def forever():
        await asyncio.sleep(3600)

    t.spawn(forever())
    try:
        await t.settle(limit=0.1)
        raise SystemExit("settle waited for ever")
    except TimeoutError as e:
        assert "forever" in str(e) and "still running after 0.1 s" in str(e), str(e)
    for task in list(t.running):
        task.cancel()
    await t.settle()
    for _ in range(50):
        t.spawn(asyncio.sleep(0))
    await asyncio.wait_for(t.settle(), 5)
    assert not t.running


async def watching():
    # GIVEN a reading that changes, WHEN it is stable long enough, THEN on_change hears once; a failing reading changes nothing
    now, heard, boom = [None], [], [False]

    def sample():
        if boom[0]:
            raise OSError("typeperf was away")
        return now[0]

    async def on_change(is_busy, why):
        heard.append((is_busy, why))

    task = asyncio.create_task(busy.watch(sample, on_change, poll=0.005, enter=2, leave=3))
    now[0] = "a game"
    for _ in range(200):
        if heard:
            break
        await asyncio.sleep(0.005)
    boom[0] = True
    await asyncio.sleep(0.1)
    assert heard == [(True, "a game")]  # failing readings did not free it
    boom[0], now[0] = False, None
    for _ in range(200):
        if len(heard) == 2:
            break
        await asyncio.sleep(0.005)
    task.cancel()
    assert heard == [(True, "a game"), (False, "")]


def two_models():
    # GIVEN Ollama, THEN Gemma is asked exactly as before, the small model on the processor with its own name and a short keep_alive, and unloading is keep_alive 0
    import http.server, json, threading

    got = []

    class Ollama(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append((self.path, body))
            out = {"message": {"content": json.dumps({"kind": "chat", "seen": ""})}} if self.path == "/api/chat" else {}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(out).encode())

        log_message = lambda *a: None

    server = http.server.HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"http://127.0.0.1:{server.server_port}"
    for model in (gemma.Gemma(host), gemma.Small(host)):
        model.ask([{"role": "user", "content": "hi"}], {"type": "object"}, num_predict=5)
        model.warm()
        model.unload()
    server.shutdown()
    (_, g_ask), (_, g_warm), (_, g_off), (_, s_ask), (_, s_warm), (_, s_off) = got
    assert (g_ask["model"], g_ask["keep_alive"], g_ask["options"]) == ("gemma4:12b-it-q4_K_M", "60m", {"temperature": 0.0, "num_predict": 5, "num_ctx": 4096})
    assert (g_warm["model"], g_warm["keep_alive"], g_warm["options"]) == ("gemma4:12b-it-q4_K_M", "60m", {"num_predict": 1, "num_ctx": 4096})
    assert (g_off["model"], g_off["keep_alive"]) == ("gemma4:12b-it-q4_K_M", 0)
    for b in (s_ask, s_warm):
        assert b["model"] == "qwen3.5:4b" and b["keep_alive"] == "5m" and b["options"]["num_gpu"] == 0 and b["options"]["num_ctx"] == 4096
    assert s_off["model"] == "qwen3.5:4b" and s_off["keep_alive"] == 0


barcodes()
asking_by_words()
judging_busy()
debouncing()
reading_the_card()
two_models()
asyncio.run(watching())
asyncio.run(settling())
finding_out()
hard_to_undo()
bare_ask()
invented_requests()
asking_the_operator()
sending_pictures()
looking()
asyncio.run(hearing())
asyncio.run(the_ear())
asyncio.run(long_recordings())
asyncio.run(speaking())
saving()
print("ok")
