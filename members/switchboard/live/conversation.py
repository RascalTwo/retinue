"""The one conversation: what was said and shown, the answers, and the list of requests. It outlives the phone's socket and the process (store.py).

A request the list-maker made goes to the Operator as words (ask_operator.py) as soon as it is listed, a question as a question and a change as a request to carry out, except that one hard to undo waits for a tap. While an earlier message is still unanswered a change that becomes ready is held, and goes with the others as one numbered message when that answer lands (release, flush); questions are never held. A card made is acknowledged aloud at once (ack). The answer comes back on the card.

When the PC is busy (busy.py says so through set_busy) Gemma is unloaded, no picture goes to any model, and the small model on the processor sorts and chats; each request sentence becomes one card in the words said, with no list-maker (busy_sentence)."""

import asyncio
import logging
import re
import struct
import time

import eyes as eyesight
import intents
import understand
from ear import Listener
from eyes import Eyes
from tasks import Tasks

log = logging.getLogger("live")
CANCEL = re.compile(
    r"(no,? |oh,? |actually,? |wait,? |um,? )*(never ?mind|cancel (that|it|this)|scrap (that|it)|forget (it|that|about it)|don't do (that|it)|undo that)( (last )?one)?[.!]?$",
    re.I,
)
CANCEL_ALL = re.compile(
    r"(no,? |actually,? |wait,? )*(cancel|forget|scrap|drop|stop) (everything|all of (it|that|them)|them all)[.!]?$",
    re.I,
)
QUESTION = re.compile(
    r"(hey,? |so,? |and |ok(ay)?,? )*(what|which|who|where|how|is|are|does|do|can you (see|read|tell)|could you (see|read)|tell me a|give me)\b",
    re.I,
)
CANT = re.compile(
    r"\b(can't|cannot|can not|couldn't|unable to) (quite |clearly )?(see|read|make out|tell)|not (visible|legible|readable)|doesn't show",
    re.I,
)
ENOUGH = {
    "type": "object",
    "properties": {"enough": {"type": "boolean"}, "answer": {"type": "string"}},
    "required": ["enough", "answer"],
}
ASSISTANT = (
    "You are a live voice assistant on a phone. Answer aloud in one short plain sentence. If the picture doesn't show it, say you can't see it. "
    'Never claim to have done anything. The pictures are from their phone\'s camera while they spoke: "holding" or "this" means whatever they are showing, '
    "whether or not a hand is visible. Use the pictures only when the question is about what is in view; otherwise answer from the conversation. "
    "enough: false if the question is about what is in view and these pictures don't show or can't be read well enough to answer it; more pictures will then be fetched. Otherwise true."
)
ASSISTANT_BUSY = (
    "You are a live voice assistant on a phone. The camera is off, so there is nothing to see. Answer aloud in one short plain sentence, from what you know. "
    "If you can't know it (it needs their home, the internet or the camera), say so in a few words. Never claim to have done anything. enough: always true."
)  # the small model took "if the picture doesn't show it, say you can't see it" for every question, so it gets its own
ASK = (
    "A question from Live, which the user is speaking aloud to their phone. Change nothing: don't edit, send, run or start anything, "
    "and don't hand it off for someone else to answer later. Look things up if you need to: for the home (temperatures, devices, stock) ask the caretaker with its skill and wait for its reply. "
    "Then answer it yourself in one or two plain sentences, because the answer is read aloud."
)
DO = (
    "A request from Live, which the user is speaking aloud to their phone. It is a request to carry out, not a question: do it. For the home, its devices or the lab you may ask the caretaker with its skill and wait for its reply. "
    "Then reply briefly, in one plain sentence, with what was done or why it couldn't be, because the reply is read aloud."
)
TAIL = 16  # the list-maker always sees this many of the newest lines
SENT_CONTEXT = 12  # and the words of this many requests already sent, so that it doesn't list them again
LOST = "I didn't catch that, say it again?"
HOLD_S = 600  # a change waits for an earlier message's answer this long at most (switchboard gives up on the Operator after as long)
ACKS = ("Got it.", "On it.", "Okay.", "Sure.")  # said the moment a request becomes a card
LATELY_S = 30  # a sentence this soon after a request may be carrying on from it ("and this to my bedroom cupboard")
CODE = re.compile(r"\b\d{8,14}\b")  # a barcode or any exact code: with one, the words are enough
MAX_PICTURES = 3
STALE_S = 600  # a question from a sentence older than this isn't sent by itself: it was listed in an earlier talk, or before questions went to the Operator
BUSY_SAID = "The PC is busy, so I'm voice only for now: no camera, and I'll pass on what you say just as you say it."
FREE_SAID = "The PC is free again. The camera is back."
DEEPER = " These are all the pictures there are: answer from them, or say what would help, like holding it steadier."
VOICE, PICTURE = 3, 4  # binary frame types going to the phone: an answer's WAV, and a whole picture


def phrase(r):
    """One request as one plain sentence, a question as a question, with the exact values that belong to it."""
    q = r["want"].strip().rstrip(".!?")
    facts = [f for f in r["facts"] if f not in q]
    note = f" ({'; '.join(facts)})" if facts else ""
    return f"{q}?{note}" if r["kind"] == "question" else f"{q}{note}."


def asking(rs):
    """What the Operator is sent: the questions with the note to change nothing, or the changes with the note to carry them out. Several at once go as one numbered message, so one answer covers them and each card gets its own line."""
    head, noun = (ASK, "questions") if rs[0]["kind"] == "question" else (DO, "requests")
    if len(rs) == 1:
        return f"{head}\n\n{phrase(rs[0])}"
    numbered = "\n".join(f"{i}. {phrase(r)}" for i, r in enumerate(rs, 1))
    return f"{head}\n\nThere are {len(rs)} {noun}. Answer each on its own line, starting with its number.\n\n{numbered}"


def by_number(text, n):
    """The n answers of a reply that numbers them 1 to n, or None when it doesn't."""
    parts = re.split(r"(?m)^\s*(\d+)[.)]\s*", text)  # ['', '1', 'a\n', '2', 'b']
    return [b.strip() for b in parts[2::2]] if [int(x) for x in parts[1::2]] == list(range(1, n + 1)) else None


class Conversation:
    COMMANDS = {
        "speaking",
        "code",
        "remove",
        "send",
        "typed",
        "camera",
        "pic",
        "fresh",
        "keeppics",
    }  # what the page may send as JSON, besides a ping

    def __init__(self, ear, gemma, voice, store, clock=time.time, operator=None, small=None):
        self.gemma, self.voice, self.store, self.time, self.operator = gemma, voice, store, clock, operator
        self.small, self.busy, self.watcher = small or gemma, False, None  # small: what sorts and chats while the PC is busy
        self.eyes, self.tasks, self.out = (
            Eyes(clock),
            Tasks(),
            None,
        )  # out: (send_json, send_bytes) while a phone is connected
        self.listener = Listener(ear, self.hush, self.partial, self.heard, clock)
        self.ear, self.ear_ready = ear, True
        self.keep_pictures = False  # the phone's "Keep pictures" switch, told on every connect: pictures sent with a request are private files unless it is on
        self.sending = asyncio.Lock()  # messages reach the Operator one at a time, in the order made: its answers are matched to them in that order
        self.reset()
        self.restore(store.records())

    # --- state, and what is saved of it
    def reset(self, t0=None):
        self.t0 = t0 or self.time()
        self.lines, self.requests, self.talk, self.log = (
            [],
            [],
            [],
            [],
        )  # timed lines for the list-maker; the list; what the small model remembers; what a returning page is shown
        self.views, self.settled = (
            {},
            set(),
        )  # what was in view with each sentence; sentences already answered, never requests again
        self.n = self.say_id = self.asked = self.cards = 0
        self.ack_for = 0  # the sentence whose cards are owed a "got it" (0: none)
        self.last_do = ""  # their last request, said aloud
        self.extracting = self.again = self.failed = False  # failed: the list-maker didn't answer the last time

    def note(self, k, **data):
        self.store.append(k, **data)

    def restore(self, records):
        if not records or records[0]["k"] != "start":
            self.t0 = self.time()
            self.note("start", t0=self.t0)
        for r in records:
            k = r["k"]
            if k == "start":
                self.t0 = r["t0"]
            elif k == "line":
                self.lines.append(r["text"])
            elif k == "relabel":
                self.lines[r["i"]] = r["text"]
            elif k == "talk":
                self.talk.append((r["who"], r["words"]))
            elif k == "settled":
                self.settled.add(r["at"])
            elif k == "requests":
                self.requests = r["items"]
                for c in self.requests:  # a change listed before changes could be sent: it is the user's to send, not ours
                    if not c.get("sent") and (c.get("state") == "waiting" or (c["kind"] == "change" and not c.get("state"))):
                        c["state"] = "stale"  # held, or listed before changes could be sent: nothing is left to send it, so it is the user's to
            elif k == "log":
                m = {x: v for x, v in r.items() if x not in ("k", "ts")}
                self.log.append(m)
                if m["type"] == "said":
                    self.n = max(self.n, m["n"])
                    self.views[m["at"]] = {"text": m["seen"], "thumbs": []}
        self.log = self.log[-400:]
        self.talk = self.talk[-60:]

    def clock(self):
        s = int(self.time() - self.t0)
        return f"{s // 60}:{s % 60:02d}"

    def line(self, text):
        self.lines.append(text)
        self.note("line", text=text)

    def relabel(self, i, text):
        self.lines[i] = text
        self.note("relabel", i=i, text=text)

    async def keep(self, **m):
        self.log = [*self.log, m][-400:]
        self.note("log", **{**m, "thumbs": []} if "thumbs" in m else m)  # the pictures stay in memory
        await self.tell(**m)

    # --- the phone
    async def tell(self, **m):
        if self.out:
            try:
                await self.out[0](m)
            except ConnectionError:
                pass

    async def attach(self, send_json, send_bytes):
        self.out = (send_json, send_bytes)
        self.eyes.on = not self.busy  # the page says if it isn't; while the PC is busy it is off whatever the page says
        self.listener.talking = False
        await self.tell(type="history", log=self.log, items=self.requests)
        await self.status()
        self.tasks.spawn(self.warm())
        self.tasks.spawn(self.wake())

    def detach(self):
        self.out = None
        self.eyes.off()  # a phone that's gone sends nothing

    async def stop(self):
        if self.watcher:
            self.watcher.cancel()

    async def status(self):
        await self.tell(type="status", ear=bool(getattr(self.ear, "ready", True)), voice=self.voice.ready, busy=self.busy)

    def brain(self):
        """The model that sorts and chats now."""
        return self.small if self.busy else self.gemma

    async def set_busy(self, on, why=""):
        """busy.py's word that another program wants the graphics card (or no longer does). Busy: the camera is off, Gemma is let go, and the small model on the processor takes over. Free: Gemma is warmed back if a phone is here."""
        if on == self.busy:
            return
        self.busy = on
        log.info("the PC is %s: %s", "busy" if on else "free", why)
        if on:
            self.eyes.off()
        await self.status()
        if self.out:
            await self.it(0, BUSY_SAID if on else FREE_SAID, {})
        if on:
            self.tasks.spawn(self.let_go())
        elif self.out:
            self.tasks.spawn(self.warm())

    async def let_go(self):
        """Unloads Gemma once nothing is asking it, so the game gets its memory: a sentence or list already with it is let finish (20 s at most)."""
        for _ in range(80):
            if not (self.extracting or self.listener.tasks.running):
                break
            await asyncio.sleep(0.25)
        try:
            if self.busy:
                await asyncio.to_thread(self.gemma.unload)
        except Exception:
            log.exception("Gemma wouldn't unload")

    async def wake(self):
        """A phone opened Live: have an Operator tab ready, so the first request doesn't wait about 100 s for one to start. Nothing is sent to it."""
        if not self.operator:
            return
        try:
            await self.operator.wake()
        except Exception as e:
            log.warning("the Operator wasn't woken: %r", e)

    async def warm(self):
        if self.busy:
            return  # the game has the memory
        try:
            await asyncio.to_thread(self.gemma.warm)
        except Exception:
            log.exception("Gemma didn't warm")
            await self.tell(type="problem", text="The PC's model isn't answering yet.")

    # --- ears
    async def audio(self, pcm):
        ready = getattr(self.ear, "ready", True)
        if ready != self.ear_ready:
            self.ear_ready = ready
            await self.status()
        if ready:
            await self.listener.feed(pcm)

    async def hush(self):
        await self.tell(type="hush")  # stop talking: I am

    async def partial(self, text, ms):
        await self.tell(type="partial", text=text, ms=ms)

    async def heard(self, text, ms, began, ended, heard):
        if not any(c.isalnum() for c in text):
            return await self.tell(type="partial", text="")
        await self.words(text, {"words": round((heard - ended) * 1000)}, (began, ended))

    async def words(self, text, times, span=None):
        try:
            await self.sentence(text, times, span)
        except Exception:
            log.exception("a sentence failed")
            await self.tell(type="problem", text="The PC's model didn't answer that one.")

    async def sentence(self, text, times, span):
        self.n += 1
        n, said = self.n, text.strip()
        if CANCEL.match(said) or CANCEL_ALL.match(said):  # a rule, not a model's opinion
            waiting = [r for r in self.requests if r.get("state") != "sent" and not r.get("answer")]  # a card with the Operator can't be called back
            gone = waiting if CANCEL_ALL.match(said) else waiting[-1:]
            for r in gone:
                self.requests.remove(r)
                self.line(f"{self.clock()} [USER] removed: {r['want']}")
            await self.keep(type="said", n=n, at=self.clock(), text=text, route="do", times=times, thumbs=[], seen="")
            await self.show()
            late = "That one is already with the Operator, so I can't take it back." if any(r.get("state") == "sent" for r in self.requests) else "Nothing is waiting to cancel."
            return await self.it(n, "Cancelled." if gone else late, {})
        if self.busy:
            return await self.busy_sentence(n, text, times)
        now = self.time()
        pictures = await asyncio.to_thread(
            self.eyes.pick, span or (now - 0.5, now)
        )  # from when you started to when you stopped
        t, at = self.time(), self.clock()
        before = self.talk[-1][1][:160] if self.talk and self.talk[-1][0] == "it" else ""
        thumbs = [self.eyes.thumb(p) for p in pictures]
        previous = self.last_do if self.time() - self.asked < LATELY_S else ""
        route, seen = await asyncio.to_thread(
            understand.sort, self.gemma, text, before, [eyesight.small(p, 768, 85) for p in pictures], previous
        )
        seen = seen[:220] if pictures else ""
        times["decide"] = round((self.time() - t) * 1000)
        await self.keep(type="said", n=n, at=at, text=text, route=route, times=times, thumbs=thumbs, seen=seen)
        if route != "none":
            self.remember("me", text)
        self.views[at] = {"text": seen, "thumbs": thumbs}
        if seen and route != "none":
            self.line(f"{at} [SEEN] in view: {seen}")
        lately = self.time() - self.asked < 12  # "and that one too" means something only just after a request
        if route == "do":
            self.asked, self.last_do = self.time(), text
        # Unsure, or maybe a "never mind": the list-maker decides.
        listen = route == "do" or (
            (route == "none" or (route == "chat" and not QUESTION.match(text)))
            and (self.requests or (lately and len(text.split()) < 9))
        )
        tag = "" if listen else {"look": "(about the camera) ", "chat": "(chat) "}.get(route, "(not for you) ")
        i = len(self.lines)
        self.line(f"{at} {tag}{text}")
        handled, self.failed = False, False
        if listen:
            before_ids = {r["id"] for r in self.requests}
            await self.extract(n)
            while self.extracting:
                await asyncio.sleep(0.05)
            handled = any(at in r.get("from", []) for r in self.requests) or bool(
                before_ids - {r["id"] for r in self.requests}
            )  # it made, changed or removed a request
        if not handled and route == "do" and QUESTION.match(text):
            # The list-maker returned nothing for a question about their things ("what's in my bedroom cupboard"). It is for the Operator, not the camera.
            await self.ask_anyway(text, at)
        elif not handled and route == "do" and not self.failed:  # said as a request, listed as nothing: never silence
            await self.it(n, "I didn't catch a new request there.", {})
        elif not handled and route in ("look", "chat"):  # one sentence, one answer
            if listen:
                self.relabel(i, f"{at} (answered) {text}")
            self.settled.add(at)
            self.note("settled", at=at)
            await self.answer(n, text, route, pictures, span)

    async def busy_sentence(self, n, text, times):
        """A sentence while the PC is busy: the small model sorts it (no pictures); a request becomes one card in the words said, a look is declined, a chat is answered."""
        t, at = self.time(), self.clock()
        before = self.talk[-1][1][:160] if self.talk and self.talk[-1][0] == "it" else ""
        previous = self.last_do if self.time() - self.asked < LATELY_S else ""
        route, _ = await asyncio.to_thread(understand.sort, self.small, text, before, [], previous)
        times["decide"] = round((self.time() - t) * 1000)
        await self.keep(type="said", n=n, at=at, text=text, route=route, times=times, thumbs=[], seen="")
        if route != "none":
            self.remember("me", text)
        self.line(f"{at} {text}")
        if route == "do":
            self.asked, self.last_do = self.time(), text
            await self.plain_card(n, text.strip(), at)
        elif route == "look":
            await self.it(n, "The PC is busy, so I can't look through the camera right now.", {"answer": 0})
        elif route == "chat":
            await self.answer(n, text, route)

    async def plain_card(self, n, text, at):
        """One request, one card, the words as said: no list-maker, no tidying. It goes at once, or for a tap when its words are hard to undo."""
        question = intents.asks_by_words(text)
        r = {"id": f"{self.time():.3f}-b{n}", "want": text, "kind": "question" if question else "change", "facts": [], "unsure": "", "from": [at], "thumbs": [], "plain": True}
        r |= {"sent": False, "state": "", "answer": "", "confirm": intents.hard_to_undo({"kind": "change", "want": text})}
        if not question and r["confirm"]:
            r["state"] = "confirm"
        self.requests = [*self.requests, r]
        await self.keep(type="req", id=r["id"])
        await self.show()
        await self.ack()
        if question or not r["confirm"]:
            await self.release([r])

    def remember(self, who, words):
        self.talk = [*self.talk, (who, words)][-60:]
        self.note("talk", who=who, words=words)

    # --- eyes
    async def picture(self, jpg):
        for kind, text in await asyncio.to_thread(self.eyes.look, jpg):
            await self.code(kind, text)

    async def code(self, kind, text):
        if self.busy:
            return  # nothing to read it with: the list-maker is Gemma
        text = self.eyes.confirm(kind, text)
        if text is None:
            return
        self.line(f"{self.clock()} [SEEN] {kind} {text}")
        await self.tell(type="seen", kind=kind, text=text)
        if self.requests or self.listener.talking:
            await self.extract(0)

    async def answer(self, n, text, route, pictures=(), span=None):
        t = self.time()
        if route == "look" and not pictures:
            return await self.it(
                n,
                "I can't see anything: the camera is off."
                if not self.eyes.on
                else "I can't see a picture from the camera just now.",
                {"answer": 0},
            )
        system = ASSISTANT_BUSY if self.busy else ASSISTANT
        earlier = [] if self.busy else [f"{a}: {v['text']}" for a, v in list(self.views.items())[-8:-1] if v["text"]]
        if earlier:
            system += " Shown to you earlier, by time: " + "; ".join(earlier) + "."
        history = [
            {"role": "user" if who == "me" else "assistant", "content": words} for who, words in self.talk[-21:-1]
        ]
        m = {"role": "user", "content": text}
        if pictures:
            m["images"] = [
                eyesight.small(p, 768 if len(pictures) == 1 else 640, 85) for p in pictures
            ]  # the camera is on, so it's part of the conversation

        async def ask():
            j = await asyncio.to_thread(
                self.brain().ask,
                [{"role": "system", "content": system}, *history, m],
                ENOUGH,
                num_predict=140,
                temperature=0.2,
            )
            return j["answer"].strip(), j["enough"]

        words, enough = await ask()
        if pictures and (not enough or CANT.search(words)):  # three weren't enough: give it everything
            more = await asyncio.to_thread(self.eyes.everything, span or (t - 1.5, t))
            await self.keep(
                type="deeper", n=n, count=len(more), thumbs=[self.eyes.thumb(p) for p in eyesight.distinct(more)]
            )
            m["images"] = [eyesight.small(p, 1024, 88) for p in (more or pictures)]
            system = system.split(" enough: false")[0] + DEEPER
            words, _ = await ask()
        await self.it(n, words, {"answer": round((self.time() - t) * 1000)})

    async def it(self, n, words, times, quiet=False):
        """quiet: said aloud, but the card shows it, not a bubble (and it is not kept for a returning page: the card is)."""
        self.remember("it", words)
        self.say_id += 1
        sid = self.say_id
        await (self.tell(type="answer", n=n, text=words, times=times, say=sid, quiet=True) if quiet else self.keep(type="answer", n=n, text=words, times=times, say=sid))
        self.tasks.spawn(self.speak(sid, words))

    async def speak(self, sid, words):
        """Harper's WAV, or a word for the page to use the phone's own voice."""
        wav = await self.voice.say(words)
        if wav and self.out:
            await self.out[1](bytes([VOICE]) + struct.pack("<I", sid) + wav)
        else:
            await self.tell(type="voice", id=sid, phone=True)

    # --- the list
    async def show(self):
        self.note("requests", items=[{**r, "thumbs": []} for r in self.requests])
        await self.tell(type="requests", items=self.requests)

    def list_lines(self):
        """The lines the list-maker is shown: only what can still change, so that its answer stays the size of what is open however long the talk goes (it once listed the whole talk again and was cut off).
        The source sentences of every card not yet sent, the newest TAIL lines except sentences already sent or answered, and the codes read just before a source sentence."""
        label = lambda text: text.split(" ", 1)[0]
        mine = {a.strip() for r in self.requests if not r.get("sent") and r.get("state") != "stale" for a in r["from"]}
        take = set()
        for i, text in enumerate(self.lines):
            if label(text) in mine:
                take.add(i)
                for j in range(i - 1, max(i - 4, -1), -1):  # a code the sentence goes with
                    if "[SEEN]" not in self.lines[j]:
                        break
                    take.add(j)
            elif i >= len(self.lines) - TAIL and ("[SEEN]" in text or label(text) not in self.settled):
                take.add(i)
        return [self.lines[i] for i in sorted(take)]

    async def ack(self):
        """A very short spoken "got it", so they know it was heard before the Operator answers anything. The card shows it, so it isn't kept as a bubble or in what the small model remembers, and it isn't said over them."""
        if not self.out or self.listener.talking:
            return
        self.say_id += 1
        words = ACKS[self.say_id % len(ACKS)]
        await self.tell(type="answer", n=0, text=words, times={}, say=self.say_id, quiet=True)
        self.tasks.spawn(self.speak(self.say_id, words))

    async def extract(self, n):
        if n:
            self.ack_for = n
        if self.extracting:
            self.again = True
            return
        self.extracting = True
        try:
            while True:
                self.again, t = False, self.time()
                done = [r for r in self.requests if r.get("sent")]
                lines = intents.with_sent(self.list_lines(), [r["want"] for r in done[-SENT_CONTEXT:]])
                got = None
                for attempt in (1, 2):  # a cut-off or slow answer is tried once more
                    try:
                        got = await asyncio.to_thread(intents.extract, lines, self.gemma)
                        break
                    except Exception:
                        log.exception("the list-maker failed (try %d of 2, %d lines)", attempt, len(lines))
                if got is None:
                    self.failed = True
                    if n or self.ack_for:
                        await self.it(n or self.ack_for, LOST, {})  # never silence
                    else:
                        await self.tell(type="problem", text="The list-maker didn't answer.")
                    return
                done = [r for r in self.requests if r.get("sent")]  # again: a card may have been sent while the list-maker thought
                kept = [r for r in self.requests if not r.get("sent") and r.get("state") == "stale"]  # too old to change: the list-maker isn't asked about them
                gone = {r["want"].lower() for r in done + kept}
                new = [
                    {"id": f"{self.time():.3f}-{self.cards + i}", "sent": False, "state": "", "answer": "", **g}
                    for i, g in enumerate(got)
                    if g["want"].lower() not in gone and not (g["from"] and set(map(str.strip, g["from"])) <= self.settled)
                ]
                left = [r for r in self.requests if not r.get("sent") and r.get("state") != "stale"]
                for r in (
                    new
                ):  # a corrected request stays the same card: same words, or from a sentence it already came from
                    src = set(r["from"])
                    same = next((o for o in left if o["want"] == r["want"]), None) or next(
                        (o for o in left if src & set(o["from"])), None
                    )
                    if same:
                        r["id"] = same["id"]
                        left.remove(same)
                    shown = r.pop("shown")
                    # What the camera made of the thing in view, beside the exact code: the card shows both, so a code that belongs to another item can be caught on the card. The code wins; a mismatch is not a reason to doubt it.
                    r["looks"] = "; ".join(
                        dict.fromkeys(v for a in (r["from"] if shown else []) if (v := self.views.get(a.strip(), {}).get("text")))
                    )[:160]
                    r["thumbs"] = list(
                        {
                            p["id"]: p
                            for a in (r["from"] if shown else [])
                            for p in self.views.get(a.strip(), {}).get("thumbs", [])
                        }.values()
                    )[:3]
                    if not any(e["type"] == "req" and e["id"] == r["id"] for e in self.log):
                        await self.keep(type="req", id=r["id"])
                asking = []
                for r in new:
                    r["confirm"] = intents.hard_to_undo(r)
                    if r["unsure"]:
                        continue  # the user says go
                    if self.stale(r):
                        r["state"] = "stale"
                    elif r["kind"] == "change" and r["confirm"]:
                        r["state"] = "confirm"  # waits for a tap
                    else:
                        asking.append(r)
                self.cards += len(new)  # so that two cards made in the same second never share an id
                known = {r["id"] for r in self.requests}
                self.requests = done[-200:] + kept + new
                await self.show()
                if self.ack_for and any(r["id"] not in known and r["state"] != "stale" for r in new):
                    await self.ack()  # one for the sentence, however many cards it made
                await self.tell(type="times", n=n, times={"list": round((self.time() - t) * 1000)})
                await self.release(asking)
                if not self.again:
                    return
        finally:
            self.extracting, self.ack_for = False, 0

    async def ask_anyway(self, text, at):
        """A question card made from the sentence itself."""
        r = {"id": f"{self.time():.3f}-q", "want": text, "kind": "question", "facts": [], "unsure": "", "from": [at], "thumbs": []}
        r |= {"sent": False, "state": "", "answer": "", "confirm": False}
        self.requests = [*self.requests, r]
        await self.keep(type="req", id=r["id"])
        await self.show()
        await self.ack()
        await self.release([r])

    # --- the Operator
    def stale(self, r):
        """True when the sentence a question came from (its newest, if several) is older than STALE_S: the clock is the talk's, so this holds across a restart."""
        ages = []
        for at in r["from"]:
            try:
                m, sec = at.strip().split(":")
                ages.append(self.time() - self.t0 - int(m) * 60 - int(sec))
            except ValueError:
                pass
        return bool(ages) and min(ages) > STALE_S

    def pictures(self, r):
        """The whole pictures that go with a request: only when its words and exact codes can't do it, and only ones the camera took for it."""
        if not r.get("needs_picture") or any(CODE.search(f) for f in r["facts"]):
            return []
        return [self.eyes.pics[t["id"]] for t in r["thumbs"] if t["id"] in self.eyes.pics][:MAX_PICTURES]

    async def send(self, rs):
        """Gives requests to the Operator, as words. Each answer comes back through answered(). A request with pictures goes alone, so its files are only its own."""
        alone = {}
        for r in rs:
            r["sent"], r["state"], r["sent_at"] = True, "sent", self.time()
            if pics := self.pictures(r):
                alone[r["id"]] = pics
                r["sent_pictures"] = {"count": len(pics), "private": not self.keep_pictures}
            for at in r["from"]:
                self.settled.add(at.strip())  # so the list-maker can't make it a second card
                self.note("settled", at=at.strip())
        await self.show()
        rest = [[r for r in rs if r["id"] not in alone and r["kind"] == kind] for kind in ("question", "change")]  # a message is all questions or all changes: each has its own standing note
        for group in rest:
            for r in group:
                r["batch"] = group[0]["id"]  # one numbered message: only these can be told apart by number
        for batch in [*([r] for r in rs if r["id"] in alone), *(g for g in rest if g)]:
            self.tasks.spawn(self.ask(batch, alone.get(batch[0]["id"], [])))

    async def ask(self, rs, pictures=()):
        ids = [r["id"] for r in rs]
        async with self.sending:
            try:
                await self.operator.ask(ids, asking(rs), pictures, self.keep_pictures)
            except Exception as e:
                log.error("the Operator didn't take %s: %r", ids, e)
                for r in rs:
                    r.pop("sent_pictures", None)  # nothing went
                await self.answered(ids, "The Operator couldn't be reached.", failed=True, unsent=True)

    async def answered(self, ids, text, failed=False, unsent=False):
        """What the Operator said to these requests, from switchboard. Several numbered answers go to their own cards, in the order asked. True when a phone is here to see it, which is when Harper says it.
        failed: no answer came. A question may be asked again; a change that was handed over (not unsent) may have been done, so it is "lost", not retried by a tap."""
        cards = [r for i in ids for r in self.requests if r["id"] == i and r.get("state") == "sent"]
        together = len(cards) > 1 and len({r.get("batch") for r in cards}) == 1 and cards[0].get("batch")  # asked in one numbered message
        each = by_number(text, len(cards)) if together and not failed else None
        for k, r in enumerate(cards):
            lost = failed and r["kind"] == "change" and not unsent
            r["state"] = "done" if not failed else "lost" if lost else "failed"
            r["answer"] = (
                "The Operator didn't answer, so I can't say whether it was done. It was not sent again."
                if lost
                else each[k]
                if each
                else text
            )
        if cards:
            await self.show()
        shown = bool(cards) and self.out is not None  # no card (Start over came first) or no phone: switchboard notifies
        if shown and not failed:
            await self.it(0, " ".join(each) if each else text, {}, quiet=True)
        await self.flush()
        return shown

    # --- requests go as soon as they are listed
    def unanswered(self):
        """True while an earlier message to the Operator is still waiting for its answer (not for ever: HOLD_S)."""
        return any(r.get("state") == "sent" and self.time() - r.get("sent_at", 0) < HOLD_S for r in self.requests)

    async def release(self, rs):
        """Sends requests that are ready. A question always goes at once. A change is held (state "waiting") while an earlier message is unanswered: a busy Operator joins what it is sent into one turn and answers it with one reply (2026-11-26: five messages, one reply), so changes that are ready meanwhile go together, as one numbered message, once that answer lands."""
        held = self.unanswered()
        now = [r for r in rs if r["kind"] == "question" or not held]
        for r in rs:
            if r not in now:
                r["state"] = "waiting"
        if now:
            await self.send(now)  # shows
        elif rs:
            await self.show()

    async def flush(self):
        """An answer landed: what was held goes now, unless it has got stale (a restart, a long wait): that is the user's to send."""
        held = [r for r in self.requests if r.get("state") == "waiting"]
        for r in held:
            if self.stale(r):
                r["state"] = "stale"
        ready = [r for r in held if r["state"] == "waiting"]
        if ready and not self.unanswered():
            await self.send(ready)
        elif held:
            await self.show()

    # --- what the page sends
    async def command(self, m):
        k = m.get("type")
        r = next((x for x in self.requests if x["id"] == m.get("id")), None)
        if k == "speaking":
            self.listener.speaking = bool(m["on"])
        elif k == "code":
            await self.code(m["kind"], m["text"])
        elif k == "keeppics":
            self.keep_pictures = bool(m.get("on"))
        elif k == "remove" and r and r.get("state") != "sent":
            self.requests.remove(r)
            self.line(f"{self.clock()} [USER] removed: {r['want']}")
            await self.show()
        elif k == "send" and r and (r["unsure"] or r.get("state") in ("failed", "stale", "confirm")):  # a tap: the only way past "confirm"
            r["unsure"] = ""
            await self.send([r])
        elif k == "typed" and str(m.get("text", "")).strip():
            self.listener.last_voice = self.time()
            await self.words(m["text"].strip(), {})
        elif k == "camera":
            if m["on"]:
                self.eyes.on = not self.busy  # the phone says what it wants once the PC is free again
            else:
                self.eyes.off()
        elif k == "pic":
            jpg = self.eyes.pics.get(str(m.get("id")))
            pid = str(m.get("id")).encode()[:255]
            if jpg and self.out:
                await self.out[1](bytes([PICTURE, len(pid)]) + pid + jpg)
            else:
                await self.tell(type="pic", id=m.get("id"), gone=True)
        elif k == "fresh":
            self.note("over")
            self.eyes.pics.clear()
            self.reset()
            self.note("start", t0=self.t0)
            await self.tell(type="history", log=[], items=[])
