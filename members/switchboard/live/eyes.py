"""The eyes: the phone's pictures, kept in memory only. Never written to disk."""

import base64
import collections
import io
import time

import numpy as np
import zxingcpp
from PIL import Image

KINDS = [zxingcpp.BarcodeFormat[n] for n in ("EAN13", "EAN8", "UPCA", "UPCE", "QRCode", "DataMatrix", "Code128")]
SAME_CODE_S, SECOND_READ_S = (
    6,
    1.5,
)  # a code seen this recently isn't news; a first read waits this long for a second one
KEEP_PICTURES = 150  # full-size copies of what sentences were shown, for tapping a thumbnail


def small(jpg, side, quality):
    """A JPEG as base64, no longer than `side` pixels either way."""
    im = Image.open(io.BytesIO(jpg))
    im.thumbnail((side, side))
    b = io.BytesIO()
    im.convert("RGB").save(b, "JPEG", quality=quality)
    return base64.b64encode(b.getvalue()).decode()


def distinct(got):
    """The pictures that differ from every one kept before them."""
    out, kept = [], []
    for j in got:
        tiny = np.asarray(Image.open(io.BytesIO(j)).convert("L").resize((24, 24)), np.float32)
        if all(np.abs(tiny - k).mean() > 14 for k in kept):
            out.append(j)
            kept.append(tiny)
    return out


def scan(jpg):
    """Barcodes and QR codes in one picture, as (kind, text)."""
    try:
        im = Image.open(io.BytesIO(jpg)).convert("L")
    except OSError:
        return []
    out = []
    for b in zxingcpp.read_barcodes(im, formats=KINDS):
        kind, text = str(b.format).split(".")[-1].replace(" ", "").replace("-", ""), b.text
        out.append(("QR", text) if kind in ("QRCode", "DataMatrix") else ("barcode", text))
    return out


class Eyes:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.on = True
        self.frames = collections.deque(maxlen=120)  # (time, jpeg): the last half minute at 4 a second
        self.pics = collections.OrderedDict()  # id -> jpeg, for what sentences were shown
        self.seen, self.maybe = {}, {}

    def off(self):
        """Camera off means off, from this moment: what's held is dropped, and pictures already on their way are ignored."""
        self.on = False
        self.frames.clear()

    def look(self, jpg):
        """Takes a picture, if the camera is on. Returns what it holds that is a code."""
        if not self.on:
            return []
        self.frames.append((self.clock(), jpg))
        return scan(jpg)

    def newest(self):
        return self.frames[-1] if self.frames else None

    def pick(self, span):
        """Up to three pictures that differ: as you started, midway, and as you stopped."""
        got = [j for t, j in self.frames if span[0] - 0.4 <= t <= span[1] + 0.3]
        if not got and (last := self.newest()) and self.clock() - last[0] < 5:
            got = [last[1]]
        return distinct(got if len(got) <= 3 else [got[0], got[len(got) // 2], got[-1]])

    def everything(self, span):
        """Up to eight pictures, spread over the sentence and two seconds before it: for when three weren't enough."""
        got = [j for t, j in self.frames if span[0] - 2.0 <= t <= span[1] + 0.5]
        return got if len(got) <= 8 else [got[round(i * (len(got) - 1) / 7)] for i in range(8)]

    def thumb(self, jpg):
        """A small copy for the page, and an id for asking for the whole picture."""
        pid = f"{self.clock():.4f}{len(self.pics)}".replace(".", "")
        self.pics[pid] = jpg
        while len(self.pics) > KEEP_PICTURES:
            self.pics.popitem(last=False)
        return {"id": pid, "small": "data:image/jpeg;base64," + small(jpg, 240, 70)}

    def confirm(self, kind, text):
        """The code's text when it should be announced, else None: not one just seen, and read twice (one read can be wrong)."""
        if kind == "barcode" and len(text) == 13 and text.startswith("0"):
            text = text[1:]  # the phone reads a UPC-A as an EAN-13 with a leading 0
        now = self.clock()
        if now - self.seen.get(text, 0) < SAME_CODE_S:
            self.seen[text] = now
            return None
        if now - self.maybe.get(text, 0) > SECOND_READ_S:
            self.maybe[text] = now
            return None
        self.seen[text] = now
        return text
