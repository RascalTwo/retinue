"""Harper, on this PC's processor, through Gradium's own engine (ptts). One answer at a time becomes one WAV."""

import asyncio
import io
import logging
import os
import wave

import numpy as np

log = logging.getLogger("live")
MODEL = "hf://gradium/phonon-31m-en"
VOICE = "Harper"
HF_HOME = os.environ.get(
    "LIVE_VOICE_HF", os.path.expanduser("~/.cache/live/hf")
)  # Harper's weights (323 MB); downloaded here on first start if missing
GIVE_UP_S = 8  # the page falls back to the phone's own voice after this
MAX_CHARS = 1200


def wav(samples, rate):
    """Float samples in -1..1 as a mono 16-bit WAV."""
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


def load_harper():
    os.makedirs(HF_HOME, exist_ok=True)
    os.environ["HF_HOME"] = HF_HOME  # not setdefault: the PC has a machine-wide HF_HOME that points somewhere else
    import ptts  # noqa: PLC0415 -- only the PC has the engine; tests bring their own

    tts = ptts.TTS(
        MODEL, lang="en"
    )  # the full weights: 0.02 to 0.04 s to first sound, against 1.4 s for q8 on a short line
    tts.synth("Hello there.", voice=VOICE)  # the first call is slow
    return lambda text: wav(tts.synth(text, voice=VOICE), tts.sample_rate)


class Voice:
    def __init__(self, load=load_harper):
        self.load, self.speak, self.lock = load, None, asyncio.Lock()

    @property
    def ready(self):
        return self.speak is not None

    async def start(self):
        """Loads the engine (about a minute). A failure is logged and leaves the phone's voice in charge."""
        try:
            self.speak = await asyncio.to_thread(self.load)
        except Exception:
            log.exception("Harper didn't load")

    async def say(self, text):
        """WAV bytes, or None when the engine isn't ready, fails or is too slow."""
        if self.speak is None:
            return None
        try:
            async with self.lock:
                return await asyncio.wait_for(asyncio.to_thread(self.speak, text[:MAX_CHARS]), GIVE_UP_S)
        except Exception:
            log.exception("Harper failed")
            return None
