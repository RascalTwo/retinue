"""The ears: the transcriber process, and the part that hears when a sentence starts and ends."""

import asyncio
import collections
import json
import os
import struct
import time

import numpy as np

from tasks import Tasks

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
BARK = os.path.join(
    HOME, ".cache", "transcribe-media", "bark", "venv", "Scripts" if os.name == "nt" else "bin"
)  # transcribe-media's venv, as the POC used
PYTHON = os.environ.get("LIVE_EAR_PYTHON", os.path.join(BARK, "python.exe" if os.name == "nt" else "python"))
LOG = os.path.join(
    os.environ.get("LIVE_STATE", os.path.join(HOME, ".agents", "state", "switchboard", "live")), "ear.log"
)
RATE, SLICE = 16000, 1600  # 100 ms of 16 kHz 16-bit mono
QUIET_S, MAX_S = 1.5, 15.0  # this much quiet ends a sentence (0.7 cut Joseph off mid-thought, 2.5 felt slow in his first real session: 1.5); this much talk is cut into one anyway
# A recording over 2 minutes is heard in pieces of at most CHUNK_S, each cut at the quietest tenth of a second in the last SEEK_S;
# the worker was measured holding 125 s in one pass inside its memory cap.
CHUNK_S, SEEK_S = 110.0, 20.0


class EarError(RuntimeError):
    """The transcriber could not hear this: not ready, stopped, or failed on it. Never to be shown as empty text."""


class EarBusy(EarError):
    """Another sentence held the transcriber longer than the caller would wait."""


class Ear:
    """The transcriber, one sentence at a time."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.ready = False

    @property
    def busy(self):
        return self.lock.locked()

    async def start(self):
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        self.p = await asyncio.create_subprocess_exec(
            PYTHON, os.path.join(HERE, "ear_worker.py"),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=open(LOG, "ab"),
        )  # fmt: skip
        while True:
            line = await self.p.stdout.readline()
            if not line:
                raise RuntimeError(f"the transcriber didn't start: see {LOG}")
            if line.startswith(b"{"):
                self.ready = True
                return

    async def hear(self, pcm16, wait=None):
        """(text, milliseconds) for 16 kHz 16-bit mono audio. Raises EarBusy when `wait` seconds pass before its turn (None: waits as long as it takes), EarError when it can't be heard."""
        if not self.ready:
            raise EarError("the transcriber isn't running")
        x = (np.frombuffer(pcm16, np.int16).astype(np.float32) / 32768).tobytes()
        try:
            await asyncio.wait_for(self.lock.acquire(), wait)
        except TimeoutError:
            raise EarBusy(f"the transcriber was busy for {wait} s") from None
        try:
            try:
                self.p.stdin.write(struct.pack("<I", len(x)) + x)
                await self.p.stdin.drain()
                while not (line := await self.p.stdout.readline()).startswith(b"{"):
                    if not line:
                        raise RuntimeError("the transcriber stopped")
            except (RuntimeError, OSError) as e:
                self.ready = (
                    False  # the phone is told (status), and what's said is dropped until the PC's live service restarts
                )
                raise EarError(str(e)) from e
        finally:
            self.lock.release()
        j = json.loads(line)
        if "error" in j:
            raise EarError(j["error"])  # this audio failed, the next may not
        return j["text"], j["ms"]


def cut(pcm16):
    """A recording as pieces the transcriber takes in one pass: itself when it is up to 2 minutes, else cut at the quietest 100 ms before each CHUNK_S. shortcut: no overlap, so a word spoken without a pause can split, when it does, use bark.py's overlap merge."""
    x, pieces = np.frombuffer(pcm16, np.int16), []
    while len(x) > 120 * RATE:
        lo = int((CHUNK_S - SEEK_S) * RATE)
        w = x[lo : int(CHUNK_S * RATE)].astype(np.float32).reshape(-1, SLICE)
        at = lo + int(np.argmin((w * w).mean(axis=1))) * SLICE + SLICE // 2  # in the middle of the quietest slice
        pieces.append(x[:at].tobytes())
        x = x[at:]
    return pieces + [x.tobytes()]


async def hear_all(ear, pcm16, wait=None):
    """(text, milliseconds, pieces) for a recording of any length; `wait` is per piece. Any piece failing fails all: half a recording is not an answer."""
    texts, ms, pieces = [], 0, cut(pcm16)
    for piece in pieces:
        text, took = await ear.hear(piece, wait)
        texts.append(text)
        ms += took
    return " ".join(" ".join(texts).split()), ms, len(pieces)


class Listener:
    """Cuts the phone's audio into sentences. Louder than the room starts one, quiet ends it, and partial words come out meanwhile.

    on_hush(): they started talking. on_partial(text, ms): what's been said so far. on_said(text, ms, began, ended, heard): a sentence, with the times it began, ended and was understood."""

    def __init__(self, ear, on_hush, on_partial, on_said, clock=time.time):
        self.ear, self.on_hush, self.on_partial, self.on_said, self.clock = ear, on_hush, on_partial, on_said, clock
        self.left, self.pre, self.utt = b"", collections.deque(maxlen=4), bytearray()
        self.talking, self.quiet, self.loud, self.began, self.partial_at = False, 0, 0, 0.0, 0.0
        self.levels = collections.deque(maxlen=100)
        self.speaking = False  # the phone is talking: it takes more to talk over it
        self.last_voice = clock()
        self.tasks = Tasks()

    async def feed(self, pcm):
        pcm = self.left + pcm
        while len(pcm) >= SLICE * 2:
            await self.slice(pcm[: SLICE * 2])
            pcm = pcm[SLICE * 2 :]
        self.left = pcm

    async def slice(self, s):
        x = np.frombuffer(s, np.int16).astype(np.float32)
        rms = float(np.sqrt((x * x).mean()))
        if rms > 0:
            self.levels.append(rms)
        floor = float(np.percentile(self.levels, 10)) if len(self.levels) > 5 else 60
        loud = rms > max(floor, 35) * (6 if self.speaking else 3)
        if not self.talking:
            self.pre.append(s)
            self.loud = self.loud + 1 if loud else 0
            if self.loud >= (3 if self.speaking else 2):
                self.began = self.clock() - len(self.pre) * 0.1
                self.talking, self.utt, self.quiet, self.partial_at = True, bytearray(b"".join(self.pre)), 0, 0.0
                await self.on_hush()
            return
        self.utt += s
        self.quiet = 0 if loud else self.quiet + 1
        self.last_voice = self.clock()
        long = len(self.utt) / 2 / RATE
        if self.quiet * 0.1 >= QUIET_S or long >= MAX_S:
            said, self.talking, self.loud = bytes(self.utt), False, 0
            self.pre.clear()
            self.tasks.spawn(self.finish(said, self.began, self.clock() - self.quiet * 0.1))
        elif long - self.partial_at >= 0.4 and not self.ear.busy:
            self.partial_at = long
            self.tasks.spawn(self.partial(bytes(self.utt)))

    async def partial(self, pcm):
        text, ms = await self.ear.hear(pcm)
        if self.talking:
            await self.on_partial(text, ms)

    async def finish(self, pcm, began, ended):
        text, ms = await self.ear.hear(pcm)
        await self.on_said(text, ms, began, ended, self.clock())
