"""Stand-ins for the tests: a working fake of each thing live talks to, honouring the same contract (no network, no models, no GPU)."""

import io
import re

import numpy as np
from PIL import Image, ImageDraw

import conversation
import intents
import understand
import voice as harper


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class FakeEar:
    """Hears whatever `text` is set to, however much audio it is given."""

    def __init__(self):
        self.text, self.ready, self.heard, self.busy = "", True, [], False

    async def hear(self, pcm16, wait=None):
        self.heard.append(len(pcm16))
        return self.text, 5


class FakeVoice:
    def __init__(self, ready=True):
        self.ready, self.said, self.acks = ready, [], []  # acks: the short "got it" a new card is given, kept apart so tests of what was answered needn't skip it

    async def say(self, text):
        (self.acks if text in conversation.ACKS else self.said).append(text)
        return harper.wav(np.zeros(240, np.float32), 24000) if self.ready else None


class FakeOperator:
    """Takes a question and keeps it; the test plays switchboard by calling live's /live/answer. `down` makes it refuse, as a switchboard that is off does."""

    def __init__(self):
        self.woken = 0  # how many times a phone connecting asked for an Operator to be ready
        self.asked, self.down, self.pictured = [], False, []  # pictured: (ids, pictures, keep) for each message that carried any

    async def wake(self):
        if self.down:
            raise OSError("switchboard is away")
        self.woken += 1

    async def ask(self, ids, text, pictures=(), keep=False):
        if self.down:
            raise OSError("switchboard is away")
        self.asked.append((ids, text))
        if pictures:
            self.pictured.append((ids, list(pictures), keep))


class FakeGemma:
    """Sorts, lists and answers by keywords, with the schemas the real one is given. `calls` records which kind of request came."""

    LOOK = re.compile(r"holding|what is this|what does it say|read me|date|how many cans", re.I)
    DO = re.compile(r"remind|turn .* on|how many of these|add |temperature|cupboard|^ask |delete|email|order|unlock|put ", re.I)
    UNLISTED = re.compile(r"^what's in my", re.I)  # sorted "do", but the list-maker finds no request in it: the bedroom cupboard that was answered from the camera
    FOLLOW = re.compile(r"(and|also|okay,?) (this|that|these)\b", re.I)
    NONE = re.compile(r"^(um|hold on)|mom", re.I)

    def __init__(self):
        self.calls, self.fail, self.date_after = [], False, 4  # the date is only readable from this many pictures
        self.sorted = []  # what each sentence was sorted with, as the router saw it
        self.lists = []  # the lines each list-maker call was given
        self.systems = []  # the instructions each answer was given

    def warm(self):
        self.calls.append("warm")

    def unload(self):
        self.calls.append("unload")

    def ask(self, messages, schema, **kw):
        if self.fail:
            raise OSError("Gemma is away")
        if schema is understand.SCHEMA:
            self.calls.append("sort")
            user = messages[-1]
            text = user["content"].split("The person said: ")[-1]
            self.sorted.append(user["content"])
            follows = "A moment ago they asked: " in user["content"] and self.FOLLOW.match(text)  # "and this to my bedroom cupboard", carrying on from a request
            kind = (
                "do"
                if follows
                else "none"
                if self.NONE.search(text) or self.FOLLOW.match(text)  # on its own, "and this to…" is nobody's request, as the real router once said
                else "look"
                if self.LOOK.search(text)
                else "do"
                if self.DO.search(text)
                else "chat"
            )
            return {"kind": kind, "seen": "Cheez-It Extra Toasty" if user.get("images") else ""}
        if schema is intents.SCHEMA:
            self.calls.append("list")
            self.lists.append(messages[-1]["content"].split("\n"))
            return {"requests": self.list(messages[-1]["content"].split("\n"))}
        self.calls.append("answer")
        self.systems.append(messages[0]["content"])
        user = messages[-1]
        images = len(user.get("images", []))
        if self.LOOK.search(user["content"]) and "date" in user["content"]:
            return {
                "enough": images >= self.date_after,
                "answer": "The best by date is March 14, 2027."
                if images >= self.date_after
                else "I can't see the date.",
            }
        if "two plus two" in user["content"]:
            return {"enough": True, "answer": "Four."}
        if "one plus seven" in user["content"]:
            return {"enough": True, "answer": "Eight."}
        return {"enough": True, "answer": "It's a box of Cheez-It Extra Toasty." if images else "Sure."}

    def list(self, lines):
        out = []
        for line in lines:
            if m := re.match(r"(\d+:\d\d) \[USER\] removed: (.*)", line):
                out = [r for r in out if r["want"] != m[2]]
            elif m := re.match(r"(\d+:\d\d) (never mind.*)", line):
                out = out[:-1]
            elif (m := re.match(r"(\d+:\d\d) ([^(\[].*)", line)) and self.DO.search(m[2]) and not self.UNLISTED.search(m[2]):
                kind = "question" if "?" in m[2] or "how many" in m[2] else "change"  # so "ask X what…" comes back a change, as Gemma once did
                out.append(
                    {
                        "want": m[2],
                        "kind": kind,
                        "facts": re.findall(r"\b\d{8,13}\b", "\n".join(lines)),
                        "unsure": "",
                        "from": [m[1]],
                        "shown": "of these" in m[2] or "this thing" in m[2],
                        "risky": False,  # the word list in intents.py is what catches "delete" and "email" here
                        "needs_picture": "this thing" in m[2],
                    }
                )
        return out


class FakeSmall(FakeGemma):
    """The busy PC's small model: sorts and chats like the other, but is never given a picture or the list-maker's job, as the real one has no eyes and was scored only at sorting."""

    def ask(self, messages, schema, **kw):
        assert schema is not intents.SCHEMA, "the small model makes no list"
        assert not any(m.get("images") for m in messages), "the small model is given no pictures"
        return super().ask(messages, schema, **kw)


def jpeg(color, words=None, size=(320, 240)):
    im = Image.new("RGB", size, color)
    if words:
        ImageDraw.Draw(im).text((20, 100), words, fill="black")
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    return b.getvalue()


def tone(seconds, amplitude=8000):
    """16 kHz 16-bit mono: a sine that is plainly louder than the room, or silence at 0."""
    t = np.arange(int(16000 * seconds)) / 16000
    return (np.sin(2 * np.pi * 440 * t) * amplitude).astype("<i2").tobytes()


def make(store_folder, clock=None, voice=None):
    clock = clock or Clock()
    ear, gemma, voice = FakeEar(), FakeGemma(), voice or FakeVoice()
    from store import Store

    conv = conversation.Conversation(ear, gemma, voice, Store(store_folder, clock), clock, FakeOperator(), small=FakeSmall())
    return conv, ear, gemma, voice, clock
