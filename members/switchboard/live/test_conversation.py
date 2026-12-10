#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp==3.14.5", "numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1"]
# ///
"""Journeys through the real socket with a fake ear, Gemma and Harper, and a clock the test moves: no network, no models. Run: ./test_conversation.py"""

import asyncio, faulthandler, io, json, logging, os, struct, tempfile
import numpy
import zxingcpp
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

import busy
import conversation
import ear
import fakes
import live

SECRET = "fake-secret"
logging.disable(logging.CRITICAL)
live.read = lambda name: SECRET
OK = {"Authorization": "Bearer " + SECRET}
FRONT, BACK = "#c8a050", "#e0e0e0"
CASE_S = 120  # a case that takes longer than this has hung: the process exits with its stack


class Phone:
    """A phone on the socket: sends audio and pictures, and keeps everything the PC sent."""

    def __init__(self, rig, ws):
        self.rig, self.ws, self.msgs, self.blobs = rig, ws, [], []
        self.reader = asyncio.create_task(self.read())

    async def read(self):
        async for m in self.ws:
            if m.type == WSMsgType.TEXT:
                self.msgs.append(json.loads(m.data))
            elif m.type == WSMsgType.BINARY:
                self.blobs.append(m.data)

    def of(self, type):
        return [m for m in self.msgs if m["type"] == type]

    async def wait(self, what, timeout=5):
        for _ in range(int(timeout / 0.01)):
            if got := what():
                return got
            await asyncio.sleep(0.01)
        raise AssertionError(f"waited {timeout} s: {what.__doc__ or ''} {[m['type'] for m in self.msgs]}")

    async def barrier(self):
        """Everything sent so far has been taken in, and picture-reading is done."""
        for _ in range(2):  # the second round trip is after the settled work's messages, so this client has read them
            n = len(self.of("pong"))
            await self.ws.send_json({"type": "ping", "id": 0})
            await self.wait(lambda: len(self.of("pong")) > n)
            await self.rig.app["tasks"].settle()

    async def send(self, kind, body=b""):
        await self.ws.send_bytes(bytes([kind]) + body)

    async def says(self, text, pictures=(), seconds=1.2, quiet=True):
        """Talks for a while, with these pictures taken along the way, then stops. Waits for the PC to have understood it."""
        rig, pc = self.rig, self
        before = len(pc.of("said"))
        rig.ear.text = text
        steps = round(seconds * 10)
        for i in range(steps):
            await pc.send(fakes_AUDIO, fakes.tone(0.1))
            if pictures and i % 3 == 0:
                await pc.send(fakes_PICTURE, pictures[(i // 3) % len(pictures)])
            rig.clock.advance(0.1)
            await pc.barrier()
        for _ in range(round(ear.QUIET_S * 10) + 1 if quiet else 0):  # just enough quiet to end the sentence, whatever the setting
            await pc.send(
                fakes_AUDIO, fakes.tone(0.1, 40)
            )  # room noise: without it the loudest sentence so far would set the floor
            rig.clock.advance(0.1)
        await pc.wait(lambda: len(pc.of("said")) > before)
        await pc.settled(text)

    async def settled(self, text):
        """The PC has finished with that sentence: its list-maker and answer, and the voice."""
        await self.barrier()
        for _ in range(500):
            if (
                not self.rig.conv.extracting
                and not self.rig.conv.tasks.running
                and not self.rig.conv.listener.tasks.running
            ):
                return
            await asyncio.sleep(0.01)


fakes_AUDIO, fakes_PICTURE = live.AUDIO, live.PICTURE


class Rig:
    def __init__(self, folder, voice=None):
        self.folder = folder
        self.start(voice)

    def start(self, voice=None):
        self.conv, self.ear, self.gemma, self.voice, self.clock = fakes.make(
            self.folder, getattr(self, "clock", None), voice
        )
        
        self.app = live.make_app(self.conv)

    async def __aenter__(self):
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        return self

    async def __aexit__(self, *a):
        await self.client.close()

    async def connect(self):
        r = await self.client.post("/live/ticket", headers=OK)
        ws = await self.client.ws_connect("/live/ws?t=" + (await r.json())["t"])
        pc = Phone(self, ws)
        await pc.wait(lambda: pc.of("status"))
        for _ in range(10):  # a second of the room before anyone speaks: the floor a sentence is measured against
            await pc.send(live.AUDIO, fakes.tone(0.1, 40))
        await pc.barrier()
        return pc


def answers(pc):
    """What was said back to them, not the "got it" a new card is given."""
    return [m for m in pc.of("answer") if m["text"] and m["text"] not in conversation.ACKS]


async def waking():
    # GIVEN switchboard can't be reached, WHEN a phone connects, THEN Live opens all the same, and the next connection asks again
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            rig.conv.operator.down = True
            pc = await rig.connect()
            await rig.conv.tasks.settle()
            assert pc.of("hello") and pc.of("history") and rig.conv.operator.woken == 0 and not pc.of("problem")
            rig.conv.operator.down = False
            await pc.ws.close()
            pc = await rig.connect()
            await rig.conv.tasks.settle()
            assert rig.conv.operator.woken == 1


async def connecting():
    # GIVEN a phone, WHEN it connects, THEN it is sent the history and what is ready, and Gemma is warmed
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            assert pc.of("hello") and pc.of("history")[0] == {"type": "history", "log": [], "items": []}
            assert pc.of("status")[0] == {"type": "status", "ear": True, "voice": True, "busy": False}
            await rig.conv.tasks.settle()
            assert rig.gemma.calls == ["warm"]  # warmed on connect, so the first sentence isn't slow
            assert rig.conv.operator.woken == 1  # an Operator is asked for as the phone opens Live, so the first request doesn't wait for one to start
            assert rig.conv.operator.asked == []  # and nothing is sent to it

            # WHEN the ear isn't ready, THEN the phone is told, and audio is dropped
            rig.ear.ready = False
            await pc.send(live.AUDIO, fakes.tone(0.3))
            await pc.wait(lambda: len(pc.of("status")) == 2 and not pc.of("status")[1]["ear"])
            assert pc.of("hush") == []


async def talking():
    # GIVEN a camera showing a box, WHEN they ask what they're holding, THEN there are partial words, one answer, and Harper's voice
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("what am I holding?", [fakes.jpeg(FRONT), fakes.jpeg("#905030")])
            assert pc.of("hush") and pc.of("partial")
            said = pc.of("said")[0]
            assert (
                said["text"] == "what am I holding?"
                and said["route"] == "look"
                and len(said["thumbs"]) == 2
                and said["seen"] == "Cheez-It Extra Toasty"
            )
            [a] = answers(pc)
            assert a["text"] == "It's a box of Cheez-It Extra Toasty." and a["n"] == said["n"]
            frame = await pc.wait(
                lambda: [b for b in pc.blobs if b[0] == 3]
            )  # Harper's WAV for that answer, tagged with its id
            assert struct.unpack("<I", frame[0][1:5])[0] == a["say"] and frame[0][5:9] == b"RIFF"
            assert rig.voice.said == [a["text"]]

            # WHEN Harper fails, THEN the page is told to use the phone's voice for that answer
            rig.voice.ready = False
            await pc.says("what is this?", [fakes.jpeg(FRONT)])
            fallback = await pc.wait(lambda: pc.of("voice"))
            assert fallback == [{"type": "voice", "id": answers(pc)[-1]["say"], "phone": True}]

            # WHEN they ask something general, THEN it is one answer, and pictures aren't needed
            await pc.says("what's two plus two", [])
            assert answers(pc)[-1]["text"] == "Four." and len(answers(pc)) == 3
            # WHEN they talk to somebody else, THEN nothing answers
            await pc.says("hey mom I'll be right there", [])
            assert len(answers(pc)) == 3 and pc.of("said")[-1]["route"] == "none"
            # THEN every sentence the small model answered is settled, so the list-maker can't make it a request later
            assert {m["at"] for m in pc.of("said") if m["route"] in ("look", "chat")} == rig.conv.settled


async def looking_closer():
    # GIVEN a date visible in one picture of a sentence, WHEN three pictures can't read it, THEN it looks closer, and the sentence has ONE answer that reads it
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            pics = [fakes.jpeg(FRONT)] * 3 + [fakes.jpeg(BACK, "BEST BY 14 MAR 2027")] + [fakes.jpeg("#306090")] * 5
            await pc.says("what's the best by date on this box?", pics, seconds=3.2)
            [deeper] = pc.of("deeper")
            assert deeper["count"] == 8 and deeper["thumbs"], deeper["count"]
            [a] = answers(pc)
            assert "2027" in a["text"] and a["n"] == deeper["n"]
            assert rig.gemma.calls.count("answer") == 2  # three pictures, then everything

            # WHEN the camera is off, THEN a look question says so and nothing is asked of Gemma
            await pc.ws.send_json({"type": "camera", "on": False})
            await pc.barrier()
            asked = len(rig.gemma.calls)
            await pc.says("what is this?", [fakes.jpeg(FRONT)])
            assert answers(pc)[-1]["text"] == "I can't see anything: the camera is off." and rig.gemma.calls[
                asked:
            ] == ["sort"]
            assert pc.of("said")[-1]["thumbs"] == []  # pictures sent after "off" were dropped at once
            assert not rig.conv.eyes.frames


async def requests():
    # GIVEN a spoken request, THEN it goes to the Operator at once and is not answered by the small model; a question goes at once even while a change is unanswered, a second change is held on a card, a spoken "never mind" removes a held card, and one with the Operator can't be called back
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("remind me to call the dentist on Friday", [])
            [r] = pc.of("requests")[-1]["items"]
            assert r["want"] == "remind me to call the dentist on Friday" and r["kind"] == "change" and r["state"] == "sent"
            assert len(rig.conv.operator.asked) == 1  # no countdown: it went as it was listed
            assert answers(pc) == []  # a request is not a sentence for the small model to answer
            await pc.says("how many of these do I have left?", [fakes.jpeg(FRONT)])
            items = pc.of("requests")[-1]["items"]
            assert [i["kind"] for i in items] == ["change", "question"] and len(items[1]["thumbs"]) == 1 and answers(pc) == []  # one sentence, one answer: the list took it, so Gemma doesn't also answer
            assert [i["state"] for i in items] == ["sent", "sent"] and len(rig.conv.operator.asked) == 2  # the question didn't wait for the reminder's answer
            await pc.says("remind me to buy milk", [])
            assert [i["state"] for i in pc.of("requests")[-1]["items"]] == ["sent", "sent", "waiting"] and len(rig.conv.operator.asked) == 2  # a change is held

            await pc.says("scrap that one", [])
            assert [i["state"] for i in pc.of("requests")[-1]["items"]] == ["sent", "sent"]  # the held one, not the ones with the Operator
            assert answers(pc)[-1]["text"] == "Cancelled."
            await pc.says("cancel everything", [])
            assert answers(pc)[-1]["text"] == "That one is already with the Operator, so I can't take it back."
            await pc.says("never mind", [])
            assert answers(pc)[-1]["text"] == "That one is already with the Operator, so I can't take it back."

            # WHEN a card's ✕ is pressed, THEN it is gone, and one the Operator has can't be pressed away
            await pc.says("remind me to buy eggs", [])
            [mine] = [i for i in pc.of("requests")[-1]["items"] if i["state"] == "waiting"]
            await pc.ws.send_json({"type": "remove", "id": mine["id"]})
            await pc.wait(lambda: [i["state"] for i in pc.of("requests")[-1]["items"]] == ["sent", "sent"])
            assert any("[USER] removed: remind me to buy eggs" in line for line in rig.conv.lines)  # so the list-maker doesn't bring it back
            await pc.ws.send_json({"type": "remove", "id": pc.of("requests")[-1]["items"][0]["id"]})
            await pc.barrier()
            assert [i["state"] for i in pc.of("requests")[-1]["items"]] == ["sent", "sent"]


async def settled_sentences():
    # GIVEN a sentence already answered, WHEN the list-maker lists it again from the transcript, THEN it is not a request; a sentence not answered is
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            rig.conv.settled.add("0:05")
            rig.gemma.list = lambda lines: [
                {"want": "x", "kind": "question", "facts": [], "unsure": "", "from": ["0:05"], "shown": False},
                {"want": "y", "kind": "change", "facts": [], "unsure": "", "from": ["0:06"], "shown": False},
            ]
            await rig.conv.extract(0)
            assert [r["want"] for r in rig.conv.requests] == ["y"]


async def barcodes():
    # GIVEN a barcode in front of the camera, THEN it is announced once it has been read twice, and not again at once
    image = io.BytesIO()
    bars = numpy.array(
        zxingcpp.write_barcode_to_image(zxingcpp.create_barcode("5901234123457", zxingcpp.BarcodeFormat.EAN13), scale=3)
    )
    Image.fromarray(bars).convert("RGB").save(image, "JPEG", quality=95)
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.send(live.PICTURE, image.getvalue())
            await pc.barrier()
            assert pc.of("seen") == []  # one read can be wrong
            rig.clock.advance(0.5)
            await pc.send(live.PICTURE, image.getvalue())
            await pc.barrier()
            await rig.conv.tasks.settle()
            assert pc.of("seen") == [{"type": "seen", "kind": "barcode", "text": "5901234123457"}]
            assert any("[SEEN] barcode 5901234123457" in line for line in rig.conv.lines)
            for _ in range(2):  # again, a second later: not news
                rig.clock.advance(1)
                await pc.send(live.PICTURE, image.getvalue())
                await pc.barrier()
            assert len(pc.of("seen")) == 1
            # WHEN the page reads one itself, THEN the same rule applies
            await pc.ws.send_json({"type": "code", "kind": "barcode", "text": "5901234123457"})
            await pc.barrier()
            await asyncio.sleep(0.05)
            assert len(pc.of("seen")) == 1


async def pictures():
    # GIVEN a sentence with pictures, THEN a thumbnail's whole picture can be asked for over the socket, and a gone one says so
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            big = fakes.jpeg(FRONT, size=(1280, 720))
            await pc.says("what am I holding?", [big])
            pid = pc.of("said")[0]["thumbs"][0]["id"]
            await pc.ws.send_json({"type": "pic", "id": pid})
            [frame] = await pc.wait(lambda: [b for b in pc.blobs if b[0] == 4])
            n = frame[1]
            assert frame[2 : 2 + n].decode() == pid and frame[2 + n :] == big
            await pc.ws.send_json({"type": "pic", "id": "nope"})
            assert await pc.wait(lambda: pc.of("pic")) == [{"type": "pic", "id": "nope", "gone": True}]


async def reconnecting():
    # GIVEN a conversation, WHEN the phone comes back on a new socket, THEN it is shown the whole of it, thumbnails and cards included, and the old socket is closed
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            first = await rig.connect()
            await first.says("remind me to call the dentist on Friday", [fakes.jpeg(FRONT)])
            await first.says("what's two plus two", [])
            second = await rig.connect()
            h = second.of("history")[0]
            assert [e["type"] for e in h["log"]] == ["said", "req", "said", "answer"]
            assert h["log"][0]["thumbs"] and [i["want"] for i in h["items"]] == [
                "remind me to call the dentist on Friday"
            ]
            assert "Four." in [e.get("text") for e in h["log"]]
            await first.wait(lambda: first.ws.closed)
            # WHEN the camera was on and the phone goes away, THEN the eyes are shut
            await second.ws.close()
            await asyncio.sleep(0.05)
            assert not rig.conv.eyes.on and rig.conv.out is None


async def keeping():
    # GIVEN a conversation, WHEN the PC restarts, THEN what was said, answered and listed is still there, and no picture is on disk
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("what am I holding?", [fakes.jpeg(FRONT)])
            await pc.says("remind me to call the dentist on Friday", [])
        raw = open(os.path.join(d, "conversation.jsonl"), encoding="utf-8").read()
        assert "data:image" not in raw and "/9j/" not in raw  # not a thumbnail, not a JPEG
        assert "what am I holding?" in raw and "Cheez-It Extra Toasty" in raw and "dentist" in raw

        rig.clock.advance(3600)  # an hour later, in a new process
        rig.start()
        async with rig:
            pc = await rig.connect()
            h = pc.of("history")[0]
            assert [e["text"] for e in h["log"] if e["type"] == "said"] == [
                "what am I holding?",
                "remind me to call the dentist on Friday",
            ]
            assert all(e["thumbs"] == [] for e in h["log"] if e["type"] == "said")
            assert [i["want"] for i in h["items"]] == ["remind me to call the dentist on Friday"]
            assert rig.conv.n == 2 and any("Shown" not in x and "dentist" in x for x in rig.conv.lines)
            await pc.says("and turn the heater on", [])
            assert pc.of("said")[-1]["n"] == 3 and pc.of("said")[-1]["at"].startswith(
                "60:"
            )  # the clock carries on from the same start
            # WHEN they Start over, THEN the page and the PC's memory are empty, and the file keeps what was said before
            await pc.ws.send_json({"type": "fresh"})
            await pc.wait(lambda: len(pc.of("history")) == 2)
            assert pc.of("history")[1] == {"type": "history", "log": [], "items": []}
            assert rig.conv.requests == [] and rig.conv.lines == [] and rig.conv.eyes.pics == {}
        assert "what am I holding?" in open(os.path.join(d, "conversation.jsonl"), encoding="utf-8").read()
        rig.start()
        assert rig.conv.log == [] and rig.conv.requests == []  # after a restart too


async def failing():
    # GIVEN Gemma is away, WHEN they speak, THEN the page is told and the socket carries on
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            rig.gemma.fail = True
            await pc.ws.send_json({"type": "typed", "text": "what's two plus two"})
            await pc.wait(lambda: pc.of("problem"))
            assert answers(pc) == []
            rig.gemma.fail = False
            await pc.ws.send_json({"type": "typed", "text": "what's two plus two"})
            await pc.wait(lambda: answers(pc))
            assert answers(pc)[0]["text"] == "Four."


def card(pc, want):
    return next(i for i in pc.of("requests")[-1]["items"] if i["want"] == want)


async def post_answer(rig, ids, text, failed=False, headers=OK):
    r = await rig.client.post("/live/answer", json={"ids": ids, "text": text, "failed": failed}, headers=headers)
    return r.status, (await r.json() if r.status == 200 else None)


async def finish(rig):
    """The Operator answers everything it has: later changes are held until it does."""
    ids = [r["id"] for r in rig.conv.requests if r.get("state") == "sent"]
    if ids:
        await post_answer(rig, ids, "Done.")


async def operator():
    # GIVEN a question, WHEN it is classed as one, THEN the Operator is sent its words as a question with the note to change nothing, and no picture
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("how many of these do I have left?", [fakes.jpeg(FRONT)])
            [([qid], text)] = rig.conv.operator.asked
            want = "how many of these do I have left?"
            assert text == f"{conversation.ASK}\n\n{want}" and "Change nothing" in text and "answer it yourself" in text
            assert card(pc, want)["state"] == "sent" and card(pc, want)["id"] == qid
            # a later sentence makes the list-maker list it again: it is not asked twice, and keeps its state
            await pc.says("remind me to call the dentist on Friday", [])
            assert len(rig.conv.operator.asked) == 1
            assert [i["state"] for i in pc.of("requests")[-1]["items"]] == ["sent", "waiting"]

            # WHEN the Operator answers and the phone is there, THEN the card has it, Harper says it, and no bubble is added
            bubbles = len(pc.of("answer"))
            assert await post_answer(rig, [qid], "Two boxes.") == (200, {"shown": True})
            assert card(pc, want)["state"] == "done" and card(pc, want)["answer"] == "Two boxes."
            [a] = [m for m in pc.of("answer") if m["text"] == "Two boxes."]
            assert a["quiet"] is True and a["say"] and len(pc.of("answer")) == bubbles + 1  # the page says it and shows no bubble
            await pc.wait(lambda: [b for b in pc.blobs if b[0] == 3 and struct.unpack("<I", b[1:5])[0] == a["say"]])
            assert rig.voice.said[-1] == "Two boxes."
            assert all(e["text"] != "Two boxes." for e in rig.conv.log if e["type"] == "answer")  # a returning page gets the card instead

            # WHEN the card was asked again later (answer twice), THEN nothing changes
            assert await post_answer(rig, [qid], "Late.") == (200, {"shown": False})
            assert card(pc, want)["answer"] == "Two boxes."

            # WHEN the phone is away, THEN the answer waits on the card, is not spoken, and says so to switchboard, which notifies
            await pc.says("what is the temperature in the garage?", [])
            [*_, ([q2], _)] = rig.conv.operator.asked  # (the reminder, held for the first answer, went when it landed)
            await pc.ws.close()
            await asyncio.sleep(0.05)
            said = len(rig.voice.said)
            assert await post_answer(rig, [q2], "Fine.") == (200, {"shown": False})
            assert len(rig.voice.said) == said
            back = await rig.connect()
            items = back.of("history")[0]["items"]
            assert [(i["state"], i["answer"]) for i in items if i["id"] in (qid, q2)] == [("done", "Two boxes."), ("done", "Fine.")]

            # WHEN Start over came first, THEN the answer finds no card and switchboard is told to notify
            await back.ws.send_json({"type": "fresh"})
            await back.wait(lambda: len(back.of("history")) == 2)
            assert await post_answer(rig, [qid], "Orphan.") == (200, {"shown": False})

            # The door: the secret, and a body that makes sense
            assert (await post_answer(rig, [qid], "x", headers={"Authorization": "Bearer nope"}))[0] == 401
            r = await rig.client.post("/live/answer", json={"ids": 5}, headers=OK)
            assert r.status == 400


async def questions_only():
    # GIVEN a change and a sentence about the camera, THEN only the change reaches the Operator; GIVEN a question about their things the list-maker found nothing in, THEN it is the Operator's, not the camera's
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("turn the heater on", [])
            await pc.says("what is this?", [fakes.jpeg(FRONT)])
            assert len(rig.conv.operator.asked) == 1 and len(answers(pc)) == 1  # the heater went; the camera question was answered by Gemma
            await finish(rig)

            # bug 1: "what's in my bedroom cupboard" was answered "I can't see inside"
            await pc.says("what's in my bedroom cupboard?", [fakes.jpeg(FRONT)])
            assert len([a for a in answers(pc) if not a.get("quiet")]) == 1, answers(pc)  # no camera answer
            c = card(pc, "what's in my bedroom cupboard?")
            assert c["kind"] == "question" and c["state"] == "sent" and c["thumbs"] == []
            assert rig.conv.operator.asked[1][1].endswith("what's in my bedroom cupboard?")
            assert c["from"] and set(c["from"]) <= rig.conv.settled  # so the list-maker can't add a second card for it

            # bug 2: "ask caretaker what's…" came back a change; asking someone is asking a question
            await post_answer(rig, [c["id"]], "Boxes.")
            rig.clock.advance(5)  # a new second, so a new sentence label
            await pc.ws.send_json({"type": "typed", "text": "ask caretaker what's in the garage"})
            await pc.wait(lambda: len(rig.conv.operator.asked) == 3)
            assert card(pc, "ask caretaker what's in the garage")["kind"] == "question"
            assert [i["kind"] for i in pc.of("requests")[-1]["items"]].count("change") == 1  # only the heater, which went

            # a question the list-maker marks unsure waits for them to say go
            rig.gemma.list = lambda lines: [
                {"want": "Is it ready?", "kind": "question", "facts": [], "unsure": "Ready what?", "from": ["9:00"], "shown": False}
            ]
            await rig.conv.extract(0)
            await pc.barrier()
            u = next(i for i in pc.of("requests")[-1]["items"] if i["want"] == "Is it ready?")
            assert u["state"] == "" and len(rig.conv.operator.asked) == 3
            await pc.ws.send_json({"type": "send", "id": u["id"]})
            await pc.wait(lambda: len(rig.conv.operator.asked) == 4)
            await pc.ws.send_json({"type": "send", "id": "nope"})  # not a card: nothing happens
            await pc.barrier()
            assert len(rig.conv.operator.asked) == 4


async def batching():
    # GIVEN three questions listed at once, THEN they go as ONE numbered message, and the one answer is split so each card gets its own line
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            wants = ["Is the oven off?", "How many eggs are left?", "What is the garage temperature?"]
            rig.gemma.list = lambda lines: [
                {"want": w, "kind": "question", "facts": ["12"] if i == 1 else [], "unsure": "", "from": [f"0:0{i}"], "shown": False}
                for i, w in enumerate(wants)
            ]
            rig.clock.advance(10)
            await rig.conv.extract(0)
            await pc.barrier()
            [(ids, text)] = rig.conv.operator.asked
            assert len(ids) == 3 and text.startswith(conversation.ASK)
            assert "There are 3 questions. Answer each on its own line, starting with its number." in text
            assert text.endswith("1. Is the oven off?\n2. How many eggs are left? (12)\n3. What is the garage temperature?")
            assert [i["state"] for i in pc.of("requests")[-1]["items"]] == ["sent"] * 3
            reply = "1. Yes, it is off.\n2. Seven.\n3. 19 degrees."
            assert await post_answer(rig, ids, reply) == (200, {"shown": True})
            await pc.barrier()
            assert [i["answer"] for i in pc.of("requests")[-1]["items"]] == ["Yes, it is off.", "Seven.", "19 degrees."]
            await pc.wait(lambda: rig.voice.said)
            assert rig.voice.said == ["Yes, it is off. Seven. 19 degrees."]  # said once, without the numbers

            # WHEN a reply doesn't number them, THEN every card shows it whole, and it is said once
            rig.gemma.list = lambda lines: [
                {"want": w, "kind": "question", "facts": [], "unsure": "", "from": [f"1:0{i}"], "shown": False}
                for i, w in enumerate(["Is it cold?", "Is it late?"])
            ]
            rig.clock.advance(10)
            await rig.conv.extract(0)
            await pc.barrier()
            ids = rig.conv.operator.asked[-1][0]
            assert len(ids) == 2
            await post_answer(rig, ids, "Cold, and yes late.")
            await pc.barrier()
            assert [i["answer"] for i in pc.of("requests")[-1]["items"][-2:]] == ["Cold, and yes late."] * 2
            assert rig.voice.said[-1] == "Cold, and yes late." and len(rig.voice.said) == 2


async def acknowledging():
    # GIVEN a sentence that makes a card, THEN a very short "got it" is said at once and the card shows it; GIVEN one that doesn't, or a correction of a card, or them talking over it, THEN nothing is said
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("add milk to the list", [])
            await pc.wait(lambda: rig.voice.acks)
            [ack] = [m for m in pc.of("answer") if m["text"] in conversation.ACKS]
            assert ack["quiet"] is True and ack["say"] and len(ack["text"].split()) <= 3  # the page says it, and shows no bubble
            await pc.wait(lambda: [b for b in pc.blobs if b[0] == 3 and struct.unpack("<I", b[1:5])[0] == ack["say"]])
            assert states(pc) == {"add milk to the list": "sent"} and answers(pc) == []
            assert ("it", ack["text"]) not in rig.conv.talk  # not part of what the small model remembers
            # a question gets one too, and a second sentence a second one, a little different
            await pc.says("how many eggs are left?", [])
            await pc.says("add bread to the list", [])
            assert len(rig.voice.acks) == 3 and len(set(rig.voice.acks)) > 1
            # a sentence about the camera, or one that only corrects a card, makes none
            await pc.says("what is this?", [fakes.jpeg(FRONT)])
            first = card(pc, "add bread to the list")  # still held: the milk is with the Operator
            rig.gemma.list = lambda lines: [
                {"want": "add rye bread to the list", "kind": "change", "facts": [], "unsure": "", "from": first["from"] + ["9:99"], "shown": False, "risky": False, "needs_picture": False}
            ]
            await pc.says("add rye bread instead", [])
            assert len(rig.voice.acks) == 3
            # WHEN they are talking as the card is made, THEN it is not said over them
            rig.gemma.list = lambda lines: [
                {"want": "add tea to the list", "kind": "change", "facts": [], "unsure": "", "from": ["8:00"], "shown": False, "risky": False, "needs_picture": False}
            ]
            rig.conv.listener.talking = True
            await rig.conv.extract(9)
            rig.conv.listener.talking = False
            assert len(rig.voice.acks) == 3 and any(r["want"] == "add tea to the list" for r in rig.conv.requests)


async def changes_held():
    # GIVEN a message still with the Operator, WHEN more changes become ready, THEN they are held, said so on their cards, and go together as one numbered message once the answer lands; a question is never held; and a reply that numbers them is split, one that doesn't is shown whole
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("add milk to the list", [])
            await pc.wait(lambda: len(rig.conv.operator.asked) == 1)  # nothing pending: at once, no countdown
            [(first, _)] = rig.conv.operator.asked
            for what in ("eggs", "bread", "butter"):
                await pc.says(f"add {what} to the list", [])
            await pc.says("what is the temperature in the garage?", [])
            rig.clock.advance(100)
            await asyncio.sleep(0.2)
            wants = ("add eggs to the list", "add bread to the list", "add butter to the list")
            held = {w: card(pc, w) for w in wants}
            assert all(c["state"] == "waiting" for c in held.values()) and len(rig.conv.operator.asked) == 2  # however long the quiet
            [(qids, qtext)] = rig.conv.operator.asked[1:]  # the question went at once, as its own message
            assert len(qids) == 1 and qtext == f"{conversation.ASK}\n\nwhat is the temperature in the garage?"
            assert states(pc)["what is the temperature in the garage?"] == "sent"
            assert (await post_answer(rig, first, "Milk added."))[0] == 200
            await asyncio.sleep(0.2)
            assert len(rig.conv.operator.asked) == 2  # the question is still with the Operator: they wait for every earlier message
            assert (await post_answer(rig, qids, "Nineteen degrees."))[0] == 200
            await pc.wait(lambda: len(rig.conv.operator.asked) == 3)
            [(ids, text)] = rig.conv.operator.asked[2:]
            assert len(ids) == 3 and "There are 3 requests. Answer each on its own line, starting with its number." in text
            assert text.endswith("1. add eggs to the list.\n2. add bread to the list.\n3. add butter to the list.")
            assert states(pc)["add eggs to the list"] == "sent"
            await post_answer(rig, ids, "1. Eggs added.\n2. Bread added.\n3. Butter held: wrong code.")
            await pc.barrier()
            assert [card(pc, w)["answer"] for w in wants] == ["Eggs added.", "Bread added.", "Butter held: wrong code."]
        # a reply that doesn't number them shows whole on each; and several messages answered by one reply are never split by number, whatever the reply looks like
        async with Rig(d) as rig:
            pc = await rig.connect()
            conv = rig.conv
            for k, w in enumerate(("one", "two", "three")):
                rig.gemma.list = lambda lines, w=w, k=k: [{"want": f"add {w}", "kind": "change", "facts": [], "unsure": "", "from": [f"7:0{k}"], "shown": False, "risky": False, "needs_picture": False}]
                await conv.extract(0)
                for r in [r for r in conv.requests if r["state"] == "waiting"]:
                    await conv.send([r])  # three separate messages, as on 2026-11-26 (the later ones were held, so are sent by hand)
            await pc.barrier()
            ids = [r["id"] for r in conv.requests if r["want"] in ("add one", "add two", "add three")]
            assert len(ids) == 3 and len(conv.operator.asked) == 3  # (the first part's cards are still in this folder's conversation)
            await post_answer(rig, ids, "1. Done.\n2. Done too.\n3. Held.")
            await pc.barrier()
            assert [c["answer"] for c in cards(pc)[-3:]] == ["1. Done.\n2. Done too.\n3. Held."] * 3 and all(c["state"] == "done" for c in cards(pc)[-3:])


async def long_talk():
    # GIVEN a talk of 60 requests with one still waiting for a tap, THEN the list-maker is shown about the same number of lines for the 60th as for the 10th (it once listed the whole talk again and its answer was cut off), the card that waits is still there, and nothing sent is listed twice
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            sizes = []
            real = rig.gemma.list
            rig.gemma.list = lambda lines: sizes.append(len(lines)) or real(lines)
            await pc.says("delete the old photos", [])  # hard to undo: waits for a tap for the whole talk
            for k in range(1, 61):
                rig.clock.advance(3)
                await pc.ws.send_json({"type": "typed", "text": f"add item {k} to the list"})
                await pc.settled("")
                await finish(rig)
            sizes_at = lambda a, b: sizes[a:b]
            assert len(rig.conv.operator.asked) == 60 and all(len(ids) == 1 for ids, _ in rig.conv.operator.asked)  # each said once
            bound = conversation.TAIL + conversation.SENT_CONTEXT + 3
            assert max(sizes) <= bound, sizes  # however long the talk
            assert abs(max(sizes_at(10, 20)) - max(sizes_at(-10, None))) <= 1, (sizes_at(10, 20), sizes_at(-10, None))  # flat: the 60th costs what the 10th did
            assert states(pc)["delete the old photos"] == "confirm"  # the card still waiting is still there, and its sentence was still shown
            assert any("delete the old photos" in line for line in rig.gemma.lists[-1])
            assert len([r for r in rig.conv.requests if r["want"] == "add item 7 to the list"]) == 1


async def list_maker_fails():
    # GIVEN the list-maker's answer is cut off once, THEN it is asked again and the card is made; GIVEN it fails twice, THEN they are told to say it again (spoken and on screen), never left in silence
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            real, tries = rig.gemma.list, []
            def once(lines):
                tries.append(1)
                if len(tries) == 1:
                    raise ValueError("Unterminated string starting at: line 1 column 3252")
                return real(lines)
            rig.gemma.list = once
            await pc.says("add milk to the list", [])
            assert len(tries) == 2 and states(pc) == {"add milk to the list": "sent"} and conversation.LOST not in [a["text"] for a in answers(pc)]
            await finish(rig)
            def never(lines):
                tries.append(1)
                raise ValueError("Unterminated string starting at: line 1 column 3252")
            rig.gemma.list = never
            before = len(tries)
            await pc.says("add eggs to the list", [])
            assert len(tries) == before + 2  # once more, no more
            assert answers(pc)[-1]["text"] == conversation.LOST
            await pc.wait(lambda: conversation.LOST in rig.voice.said)
            assert "add eggs to the list" not in states(pc)
            # the next sentence is listed as usual
            rig.gemma.list = real
            rig.clock.advance(3)
            await pc.says("add bread to the list", [])
            assert states(pc)["add bread to the list"] == "sent"


async def stale_questions():
    # GIVEN a conversation from before questions went to the Operator, WHEN a new question is asked, THEN only the new one is sent, and the old ones say why they weren't
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            old = [{"id": f"1-{i}", "want": w, "kind": "question", "facts": [], "unsure": "", "from": [f"{i}:00"], "shown": False}
                   for i, w in enumerate(["What is in the cupboard?", "What is the information for the pastries box?"], 1)]
            # the file as step 2 wrote it: cards with no sent, state or answer
            rig.conv.requests = [{k: v for k, v in o.items() if k != "shown"} | {"thumbs": []} for o in old]
            rig.conv.note("requests", items=rig.conv.requests)
        rig.clock.advance(3600)  # an hour later, the PC restarted
        rig.start()
        async with rig:
            pc = await rig.connect()
            rig.gemma.list = lambda lines: [
                *old,
                {"id": "x", "want": "What is the temperature in the bedroom?", "kind": "question", "facts": [], "unsure": "", "from": ["60:30"], "shown": False},
            ]
            await rig.conv.extract(0)
            await pc.barrier()
            assert len(rig.conv.operator.asked) == 1 and rig.conv.operator.asked[0][1].endswith("What is the temperature in the bedroom?")
            states = {i["want"]: i["state"] for i in pc.of("requests")[-1]["items"]}
            assert states == {
                "What is in the cupboard?": "stale",
                "What is the information for the pastries box?": "stale",
                "What is the temperature in the bedroom?": "sent",
            }
            # they can still be sent by hand, once
            [one] = [i for i in pc.of("requests")[-1]["items"] if i["want"].startswith("What is in")]
            await pc.ws.send_json({"type": "send", "id": one["id"]})
            await pc.wait(lambda: len(rig.conv.operator.asked) == 2)
            assert [i["state"] for i in pc.of("requests")[-1]["items"]].count("stale") == 1
            # a question asked ten minutes ago or less is sent
            assert not rig.conv.stale({"from": ["50:30"]}) and rig.conv.stale({"from": ["40:00"]}) and not rig.conv.stale({"from": []})


async def operator_away():
    # GIVEN switchboard is off, WHEN a question is asked, THEN the card says it couldn't be sent and the phone isn't left waiting; Try again sends it
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            rig.conv.operator.down = True
            await pc.says("how many of these do I have left?", [])
            want = "how many of these do I have left?"
            await pc.wait(lambda: card(pc, want)["state"] == "failed")
            assert card(pc, want)["answer"] == "The Operator couldn't be reached." and answers(pc) == []
            rig.conv.operator.down = False
            await pc.ws.send_json({"type": "send", "id": card(pc, want)["id"]})
            await pc.wait(lambda: card(pc, want)["state"] == "sent")
            assert len(rig.conv.operator.asked) == 1


async def operator_keeps():
    # GIVEN an asked and an answered question, WHEN the PC restarts, THEN the cards are as they were and nobody asks again
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("how many of these do I have left?", [])
            [([q1], _)] = rig.conv.operator.asked
            await post_answer(rig, [q1], "Two.")
            await pc.says("what is the temperature in the garage?", [])
            [_, ([q2], _)] = rig.conv.operator.asked
        rig.start()
        async with rig:
            pc = await rig.connect()
            items = pc.of("history")[0]["items"]
            assert [(i["state"], i["answer"]) for i in items] == [("done", "Two."), ("sent", "")]
            assert rig.conv.operator.asked == []
            assert await post_answer(rig, [q2], "Yes.") == (200, {"shown": True})  # an answer that was on its way when it restarted


def cards(pc):
    return pc.of("requests")[-1]["items"]


def states(pc):
    return {i["want"]: i["state"] for i in cards(pc)}


async def changes_go():
    # GIVEN a change, THEN it goes to the Operator the moment it is listed, as one plain sentence under the note to carry it out; the card is sent, then done with the Operator's reply, which Harper says
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            want = "add 2 of these to the bedroom cupboard"
            await pc.says(want, [fakes.jpeg(FRONT)])
            assert states(pc) == {want: "sent"} and not pc.of("countdown")  # no count, no waiting for a quiet moment
            [([qid], text)] = rig.conv.operator.asked
            assert text == f"{conversation.DO}\n\nadd 2 of these to the bedroom cupboard." and "request to carry out" in text
            assert card(pc, want)["sent"] is True
            # WHEN the Operator answers and the phone is there, THEN the card is done with its words, and Harper says them, with no bubble
            assert await post_answer(rig, [qid], "Added two to the bedroom cupboard.") == (200, {"shown": True})
            assert states(pc) == {want: "done"} and card(pc, want)["answer"] == "Added two to the bedroom cupboard."
            await pc.wait(lambda: rig.voice.said == ["Added two to the bedroom cupboard."])
            assert [a for a in answers(pc) if not a.get("quiet")] == [] and len(rig.conv.operator.asked) == 1  # said once, sent once


async def changes_corrected():
    # GIVEN a change that went, WHEN they correct it, THEN the correction is a new request (the first can't be called back); WHEN they say never mind, THEN what is held is gone and what went is not, and the page says so; a held card that is corrected stays the same card
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("add 2 of these to the bedroom cupboard", [])
            [first] = cards(pc)
            assert first["state"] == "sent"
            rig.gemma.list = lambda lines: [
                {"want": "add 3 of these to the bedroom cupboard", "kind": "change", "facts": ["3"], "unsure": "", "from": first["from"] + ["0:09"], "shown": False, "risky": False, "needs_picture": False}
            ]
            await pc.says("actually three", [])
            [was, fixed] = cards(pc)
            assert was["id"] == first["id"] and was["state"] == "sent" and fixed["id"] != first["id"] and fixed["state"] == "waiting"  # a new request, held until the first is answered
            assert len(rig.conv.operator.asked) == 1 and rig.conv.operator.asked[0][1].endswith("add 2 of these to the bedroom cupboard.")
            await pc.says("never mind", [])
            assert answers(pc)[-1]["text"] == "Cancelled." and states(pc) == {"add 2 of these to the bedroom cupboard": "sent"}  # the held one
            await pc.says("never mind", [])
            assert answers(pc)[-1]["text"] == "That one is already with the Operator, so I can't take it back."
            # a held card that is corrected stays one card, with the corrected words
            rig.gemma.list = fakes.FakeGemma.list.__get__(rig.gemma)
            await pc.says("remind me to buy milk", [])
            [m] = [c for c in cards(pc) if c["want"] == "remind me to buy milk"]
            assert m["state"] == "waiting"
            rig.gemma.list = lambda lines: [
                {"want": "remind me to buy oat milk", "kind": "change", "facts": [], "unsure": "", "from": m["from"] + ["9:98"], "shown": False, "risky": False, "needs_picture": False}
            ]
            await pc.says("remind me to buy oat milk", [])
            [m2] = [c for c in cards(pc) if c["state"] == "waiting"]
            assert m2["id"] == m["id"] and m2["want"] == "remind me to buy oat milk"
            rig.clock.advance(30)
            await asyncio.sleep(0.2)
            assert len(rig.conv.operator.asked) == 1  # still waiting for the first answer


async def hard_changes_wait():
    # GIVEN a change that is hard to undo, THEN it waits for a tap however long it is quiet and even when the phone is put away, and an ordinary change beside it still goes; the tap sends it
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("turn the heater on", [])
            for hard in ("unlock the front door", "email Sam the invoice", "order more printer paper", "delete the old photos"):
                await pc.says(hard, [])
            assert {w: st for w, st in states(pc).items() if w != "turn the heater on"} == {
                w: "confirm" for w in ("unlock the front door", "email Sam the invoice", "order more printer paper", "delete the old photos")
            }
            rig.clock.advance(300)  # five quiet minutes (still inside what counts as fresh)
            await pc.wait(lambda: rig.conv.operator.asked)
            assert [t.split("\n\n")[-1] for _, t in rig.conv.operator.asked] == ["turn the heater on."]  # only the ordinary one went
            rig.clock.advance(300)
            await pc.ws.close()  # and they put the phone away
            await asyncio.sleep(0.3)
            assert len(rig.conv.operator.asked) == 1
            pc = await rig.connect()
            assert [i["state"] for i in pc.of("history")[0]["items"]].count("confirm") == 4
            # WHEN they tap Send on one, THEN that one goes, with the note to carry it out, and only that one
            one = next(i for i in pc.of("history")[0]["items"] if i["want"] == "email Sam the invoice")
            await pc.ws.send_json({"type": "send", "id": one["id"]})
            await pc.wait(lambda: len(rig.conv.operator.asked) == 2)
            assert rig.conv.operator.asked[1][1] == f"{conversation.DO}\n\nemail Sam the invoice."
            assert states(pc)["email Sam the invoice"] == "sent" and list(states(pc).values()).count("confirm") == 3
            # the model's own say-so is enough: a request the word list wouldn't catch
            rig.gemma.list = lambda lines: [
                {"want": "Do the thing with the account", "kind": "change", "facts": [], "unsure": "", "from": ["9:00"], "shown": False, "risky": True, "needs_picture": False}
            ]
            await rig.conv.extract(0)
            await pc.barrier()
            assert states(pc)["Do the thing with the account"] == "confirm"


async def closing_sends():
    # GIVEN a change and one the user must say go to (unsure), THEN the change goes at once and the other doesn't, however long, and closing the phone changes neither
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            rig.gemma.list = lambda lines: [
                {"want": "turn the heater on", "kind": "change", "facts": [], "unsure": "", "from": ["0:01"], "shown": False, "risky": False, "needs_picture": False},
                {"want": "turn it up", "kind": "change", "facts": [], "unsure": "Turn what up?", "from": ["0:05"], "shown": False, "risky": False, "needs_picture": False},
            ]
            await rig.conv.extract(0)
            await pc.barrier()
            [([qid], text)] = rig.conv.operator.asked
            assert text.endswith("turn the heater on.")
            await pc.ws.close()
            rig.clock.advance(60)
            await asyncio.sleep(0.3)
            assert len(rig.conv.operator.asked) == 1
            # the phone comes back: the card is sent, the unsure one is still waiting for a word, and the answer lands on the card
            pc = await rig.connect()
            assert {i["want"]: i["state"] for i in pc.of("history")[0]["items"]} == {"turn the heater on": "sent", "turn it up": ""}
            assert await post_answer(rig, [qid], "It's on.") == (200, {"shown": True})
            await pc.wait(lambda: card(pc, "turn the heater on")["state"] == "done")


async def changes_not_delivered():
    # GIVEN switchboard is away, THEN the card says it wasn't sent and Try again sends it; GIVEN the Operator was given it but never answered, THEN the card says it can't tell whether it was done, and a tap does not send it again
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            rig.conv.operator.down = True
            await pc.says("turn the heater on", [])
            rig.clock.advance(5)
            await pc.wait(lambda: card(pc, "turn the heater on")["state"] == "failed")
            assert card(pc, "turn the heater on")["answer"] == "The Operator couldn't be reached."
            rig.conv.operator.down = False
            await pc.ws.send_json({"type": "send", "id": card(pc, "turn the heater on")["id"]})
            await pc.wait(lambda: card(pc, "turn the heater on")["state"] == "sent")
            [([qid], _)] = rig.conv.operator.asked
            assert await post_answer(rig, [qid], "The Operator didn't answer.", failed=True) == (200, {"shown": True})
            c = card(pc, "turn the heater on")
            assert c["state"] == "lost" and "can't say whether it was done" in c["answer"]
            await pc.ws.send_json({"type": "send", "id": c["id"]})
            await pc.barrier()
            assert len(rig.conv.operator.asked) == 1 and card(pc, "turn the heater on")["state"] == "lost"


async def old_changes():
    # GIVEN changes from before they could be sent, or from a long time ago, THEN they say so and wait for Send anyway; none goes by itself
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            old = {"id": "1-0", "want": "Add this to the bedroom cupboard", "kind": "change", "facts": ["038000175916"], "unsure": "", "from": ["3:00"], "thumbs": [], "sent": False, "state": "", "answer": ""}
            waiting = {**old, "id": "1-1", "want": "Turn the porch light on", "from": ["3:05"], "state": "waiting"}  # one that was held for an answer when the PC stopped
            rig.conv.requests = [old, waiting]  # the file as the step before wrote it: an unsent change with no state
            rig.conv.note("requests", items=rig.conv.requests)
        rig.clock.advance(3600)
        rig.start()
        async with rig:
            pc = await rig.connect()
            assert [i["state"] for i in pc.of("history")[0]["items"]] == ["stale", "stale"]  # the second was held when the PC stopped: nothing is left to send it
            assert rig.conv.operator.asked == []
            # WHEN a new change is listed beside a stale one, THEN only the new one goes
            rig.gemma.list = lambda lines: [
                {**old, "shown": False, "risky": False, "needs_picture": False},
                {"want": "turn the heater on", "kind": "change", "facts": [], "unsure": "", "from": ["61:00"], "shown": False, "risky": False, "needs_picture": False},
            ]
            await rig.conv.extract(0)
            await pc.wait(lambda: rig.conv.operator.asked)
            assert states(pc) == {"Add this to the bedroom cupboard": "stale", "Turn the porch light on": "stale", "turn the heater on": "sent"} and len(rig.conv.operator.asked) == 1  # a stale card is kept as it is, listed again or not
            # they can send the old one, once
            await pc.ws.send_json({"type": "send", "id": "1-0"})
            await pc.wait(lambda: len(rig.conv.operator.asked) == 2)
            assert rig.conv.operator.asked[1][1].endswith("Add this to the bedroom cupboard (038000175916).")


async def pictures_go():
    # GIVEN a request that can't be done from words and codes, THEN its pictures go with it, as private files unless "Keep pictures" is on; one with a code, or that doesn't need them, goes without; Live writes none to disk
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            real_list = rig.gemma.list
            await pc.says("put this thing in the bedroom cupboard", [fakes.jpeg(FRONT), fakes.jpeg("#905030")])
            [c] = cards(pc)
            assert len(c["thumbs"]) == 2
            rig.clock.advance(5)
            await pc.wait(lambda: rig.conv.operator.pictured)
            [(ids, jpgs, keep)] = rig.conv.operator.pictured
            assert ids == [c["id"]] and keep is False  # private by default
            assert len(jpgs) == 2 and [rig.conv.eyes.pics[t["id"]] for t in c["thumbs"]] == jpgs and all(j[:2] == b"\xff\xd8" for j in jpgs)
            await pc.barrier()  # the card's update has reached the phone
            assert card(pc, "put this thing in the bedroom cupboard")["sent_pictures"] == {"count": 2, "private": True}
            await finish(rig)
            # WHEN "Keep pictures" is on, THEN the next ones are sent to be kept, and the card says so
            await pc.ws.send_json({"type": "keeppics", "on": True})
            await pc.says("put this thing in the garage", [fakes.jpeg("#306090")])
            rig.clock.advance(5)
            await pc.wait(lambda: len(rig.conv.operator.pictured) == 2)
            assert rig.conv.operator.pictured[1][2] is True
            await pc.barrier()
            assert card(pc, "put this thing in the garage")["sent_pictures"] == {"count": 1, "private": False}
            await finish(rig)
            # WHEN the request has a code, or the list-maker says the words do it, THEN no picture goes, though pictures were taken
            before = len(rig.conv.operator.asked)
            for k, (want, facts, needs) in enumerate((("add this to the pantry", ["038000175916"], True), ("add this to the freezer", [], False))):
                rig.gemma.list = lambda lines, w=want, f=facts, n=needs, t=f"9:0{k}": [
                    {"want": w, "kind": "change", "facts": f, "unsure": "", "from": [t], "shown": True, "risky": False, "needs_picture": n}
                ]
                rig.conv.views[f"9:0{k}"] = {"text": "", "thumbs": [c["thumbs"][0]]}  # the camera had it in view
                await rig.conv.extract(0)
                await pc.barrier()
                rig.clock.advance(5)
                await pc.wait(lambda w=want: card(pc, w)["state"] == "sent")
                assert not card(pc, want).get("sent_pictures") and card(pc, want)["thumbs"], want
                await finish(rig)
            assert len(rig.conv.operator.pictured) == 2 and len(rig.conv.operator.asked) == before + 2
            assert rig.conv.operator.asked[-2][1].endswith("add this to the pantry (038000175916).")
            # WHEN the upload is refused, THEN the card says it wasn't sent and claims no picture
            rig.gemma.list = real_list
            rig.conv.operator.down = True
            await pc.says("put this thing in the attic", [fakes.jpeg("#aa3030")])
            rig.clock.advance(5)
            await pc.wait(lambda: card(pc, "put this thing in the attic")["state"] == "failed")
            assert not card(pc, "put this thing in the attic").get("sent_pictures")
        raw = open(os.path.join(d, "conversation.jsonl"), encoding="utf-8").read()
        assert os.listdir(d) == ["conversation.jsonl"] and "/9j/" not in raw and "data:image" not in raw  # Live wrote no picture anywhere


async def code_and_looks():
    # GIVEN a code the scanner read just before the sentence, and a description of the item in view that doesn't match it (the real session's Golden Grahams box, described as a cocoa box), THEN the card carries the code and the description side by side, the code is what is sent, and nothing is held back for the disagreement
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            rig.conv.line(f"{rig.conv.clock()} [SEEN] barcode 016000120259")
            await pc.says("add 2 of these to my bedroom cupboard", [fakes.jpeg(FRONT)])
            [c] = cards(pc)
            assert c["facts"] == ["016000120259"] and c["looks"] == "Cheez-It Extra Toasty"  # what the page shows, to catch a real mismatch
            assert c["state"] == "sent" and c["unsure"] == ""  # not unsure: an exact code beats a description
            await pc.wait(lambda: rig.conv.operator.asked)
            assert rig.conv.operator.asked[0][1].endswith("add 2 of these to my bedroom cupboard (016000120259).")
            # WHEN it wasn't about anything shown, THEN there is no description
            await pc.says("remind me to call the dentist", [])
            assert card(pc, "remind me to call the dentist")["looks"] == ""


async def after_a_sent_change():
    # GIVEN a change that has gone and been done, WHEN they ask for the opposite ("delete the reminder"), THEN it is its own card, hard to undo, waiting for the tap; the list-maker is shown what was sent first; and a request that yields nothing is answered, never silent
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            add = "add a reminder called Live test for tomorrow at nine"
            await pc.says(add, [])
            rig.clock.advance(5)
            await pc.wait(lambda: rig.conv.operator.asked)
            await post_answer(rig, [rig.conv.operator.asked[0][0][0]], "Added.")
            await pc.wait(lambda: card(pc, add)["state"] == "done")
            gone = "delete the reminder called Live test"
            await pc.says(gone, [])
            lines = rig.gemma.lists[-1]
            assert lines[0].startswith("[SENT]") and "NEW request" in lines[0] and lines[0].endswith(add)  # what was sent comes first
            assert lines[-1].endswith(gone) and "[SENT]" not in lines[-1]
            assert states(pc) == {add: "done", gone: "confirm"}
            rig.clock.advance(120)
            await asyncio.sleep(0.3)
            assert len(rig.conv.operator.asked) == 1  # it waits for the tap
            await pc.ws.send_json({"type": "send", "id": card(pc, gone)["id"]})
            await pc.wait(lambda: len(rig.conv.operator.asked) == 2)
            assert rig.conv.operator.asked[1][1].endswith(gone + ".")
            # WHEN a sentence sorted as a request lists as nothing, THEN Live says so, once, and makes no card
            rig.gemma.list = lambda lines: []
            said = len(answers(pc))
            await pc.says("delete the old thing", [])
            assert len(answers(pc)) == said + 1 and answers(pc)[-1]["text"] == "I didn't catch a new request there."
            assert states(pc) == {add: "done", gone: "sent"}
            # WHEN the list-maker is down, THEN the page is told that instead
            rig.gemma.fail = True
            await pc.ws.send_json({"type": "typed", "text": "delete the other thing"})
            await pc.wait(lambda: pc.of("problem"))
            assert len(answers(pc)) == said + 1


async def not_requests():
    # GIVEN "ask caretaker" said to nobody (not for the assistant), THEN a request the list-maker makes of it a few sentences later ("Tell the caretaker to perform the task.", or a real-looking one) is no card, and a real request beside it is
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("um ask caretaker", [])
            assert pc.of("said")[-1]["route"] == "none" and any("(not for you) um ask caretaker" in l for l in rig.conv.lines)

            def made(lines):
                t = next(l.split()[0] for l in lines if "(not for you)" in l)
                req = lambda want, at, unsure="": {"want": want, "kind": "change", "facts": [], "unsure": unsure, "from": at, "shown": False, "risky": False, "needs_picture": False}
                real = [req("remind me to buy milk", [l.split()[0]]) for l in lines if l.endswith("buy milk")]
                return [req("Tell the caretaker to perform the task.", [t], "What is the task?"), req("Order paper.", [t]), *real]

            rig.gemma.list = made
            await pc.says("remind me to buy milk", [])
            assert states(pc) == {"remind me to buy milk": "sent"}  # no stray card


async def misfires():
    # GIVEN what went wrong in the first real session, THEN "Ask caretaker." makes no card; "And this to my bedroom cupboard." right after an add is a change; "What is one plus seven?" is answered by Live
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            await pc.says("Ask caretaker.", [])
            assert cards(pc) == [] if pc.of("requests") else True
            assert rig.conv.operator.asked == [] and rig.conv.requests == []
            rig.clock.advance(5)
            await asyncio.sleep(0.1)
            assert rig.conv.operator.asked == []
            await pc.says("okay add this to my bedroom cupboard", [])
            await pc.says("And this to my bedroom cupboard.", [])
            assert pc.of("said")[-1]["route"] == "do"
            assert "A moment ago they asked: okay add this to my bedroom cupboard" in rig.gemma.sorted[-1]
            assert sorted(states(pc).items()) == [("And this to my bedroom cupboard.", "waiting"), ("okay add this to my bedroom cupboard", "sent")]  # the second is held for the first's answer
            # a minute later, with nothing asked just before, the same words are not taken as a request
            rig.clock.advance(60)
            await pc.says("And this to my bedroom cupboard.", [])
            assert "A moment ago" not in rig.gemma.sorted[-1] and pc.of("said")[-1]["route"] == "none"
            n = len(rig.conv.operator.asked)
            await pc.says("What is one plus seven?", [])
            assert pc.of("said")[-1]["route"] == "chat" and answers(pc)[-1]["text"] == "Eight."
            assert len(rig.conv.operator.asked) == n and "What is one plus seven?" not in {i["want"] for i in cards(pc)}



async def busy_pc():
    # GIVEN a phone with its camera on, WHEN another program wants the graphics card, THEN Gemma is let go and the camera is off by itself;
    # sentences are sorted and chatted by the small model, each request is one card in the words said and goes to the Operator as it would have (questions at once, changes after the quiet, hard ones on a tap),
    # and WHEN the card is free again Gemma comes back, the camera may return, and it says so once.
    with tempfile.TemporaryDirectory() as d:
        async with Rig(d) as rig:
            pc = await rig.connect()
            conv, gemma, small, now = rig.conv, rig.gemma, rig.conv.small, [None]
            await pc.says("what is this", [fakes.jpeg(FRONT)])
            assert "answer" in gemma.calls and conv.eyes.on and pc.of("status")[-1]["busy"] is False
            watcher = asyncio.create_task(busy.watch(lambda: now[0], conv.set_busy, poll=0.01, enter=2, leave=3))
            now[0] = "a game wants the card"
            await pc.wait(lambda: pc.of("status")[-1]["busy"])
            await pc.wait(lambda: gemma.calls[-1] == "unload")
            assert conv.eyes.on is False
            await pc.wait(lambda: rig.voice.said and rig.voice.said[-1] == conversation.BUSY_SAID)  # said once, as the card goes
            before = len(gemma.calls)
            await pc.send(fakes_PICTURE, fakes.jpeg(BACK))
            await pc.barrier()
            assert list(conv.eyes.frames) == []  # no picture is kept for a model
            # chat and a look
            await pc.says("What is one plus seven?", [])
            assert answers(pc)[-1]["text"] == "Eight." and small.calls == ["sort", "answer"] and small.systems == [conversation.ASSISTANT_BUSY]
            await pc.says("what is this", [])
            assert "can't look through the camera" in answers(pc)[-1]["text"]
            # a question goes at once, in the words said; a plain card, no list
            await pc.says("what's the temperature in the bedroom", [])
            [([qid], text)] = conv.operator.asked
            assert text == f"{conversation.ASK}\n\nwhat's the temperature in the bedroom?"
            assert card(pc, "what's the temperature in the bedroom")["plain"] is True and states(pc) == {"what's the temperature in the bedroom": "sent"}
            # a change goes at once too, one card per sentence, unless the question is still with the Operator: then both wait for its answer
            await pc.says("add milk to the list", [])
            await pc.says("add eggs to the list", [])
            assert states(pc)["add milk to the list"] == "waiting" and states(pc)["add eggs to the list"] == "waiting" and len(conv.operator.asked) == 1
            await asyncio.sleep(0.2)
            assert len(conv.operator.asked) == 1
            assert (await post_answer(rig, [qid], "Nineteen degrees."))[0] == 200
            await pc.wait(lambda: len(conv.operator.asked) == 2)
            _, text = conv.operator.asked[1]  # waiting together they go as one numbered message, as any two changes do: each sentence still its own card and its own words
            assert text.startswith(conversation.DO) and text.endswith("1. add milk to the list.\n2. add eggs to the list.")
            # a hard-to-undo one waits for a tap
            await pc.says("delete the old photos", [])
            rig.clock.advance(30)
            await asyncio.sleep(0.2)
            assert states(pc)["delete the old photos"] == "confirm" and len(conv.operator.asked) == 2
            cid = card(pc, "delete the old photos")["id"]
            await pc.ws.send_json({"type": "send", "id": cid})
            await pc.wait(lambda: len(conv.operator.asked) == 3)
            # Gemma and pictures were never used, the list-maker never ran, and a phone coming back is told, with no warming
            assert gemma.calls[before:] == [] and "list" not in small.calls
            await pc.ws.send_json({"type": "camera", "on": True})
            await pc.barrier()
            assert conv.eyes.on is False  # asked for the camera: the PC says no while it is busy
            await pc.ws.close()
            pc = await rig.connect()
            await rig.conv.tasks.settle()
            assert pc.of("status")[0]["busy"] is True and conv.eyes.on is False and "warm" not in gemma.calls[before:]
            # WHEN it is free again
            now[0] = None
            await pc.wait(lambda: pc.of("status")[-1]["busy"] is False)
            await pc.wait(lambda: gemma.calls[-1] == "warm")
            await pc.wait(lambda: rig.voice.said[-1] == conversation.FREE_SAID)
            assert rig.voice.said.count(conversation.FREE_SAID) == 1 and rig.voice.said.count(conversation.BUSY_SAID) == 1
            await pc.ws.send_json({"type": "camera", "on": True})  # what the phone does when it hears the card is free
            await pc.barrier()
            assert conv.eyes.on is True
            await pc.says("what is this", [fakes.jpeg(FRONT)])
            assert gemma.calls[-1] == "answer" and "It's a box of Cheez-It" in answers(pc)[-1]["text"]
            watcher.cancel()


for case in (
    busy_pc,
    waking,
    connecting,
    talking,
    looking_closer,
    requests,
    settled_sentences,
    barcodes,
    pictures,
    reconnecting,
    keeping,
    failing,
    operator,
    batching,
    stale_questions,
    questions_only,
    operator_away,
    operator_keeps,
    acknowledging,
    long_talk,
    list_maker_fails,
    changes_held,
    changes_go,
    changes_corrected,
    hard_changes_wait,
    closing_sends,
    changes_not_delivered,
    old_changes,
    pictures_go,
    misfires,
    code_and_looks,
    after_a_sent_change,
    not_requests,
):
    if os.environ.get("ONLY", case.__name__) != case.__name__:  # ONLY=barcodes ./test_conversation.py: one case, to repeat it
        continue
    faulthandler.dump_traceback_later(CASE_S, exit=True)  # asyncio.wait_for can't stop a case that is stuck without yielding to the loop; this does, with the stack
    asyncio.run(asyncio.wait_for(case(), 60))
    faulthandler.cancel_dump_traceback_later()
    print("ok", case.__name__)
print("ok")
