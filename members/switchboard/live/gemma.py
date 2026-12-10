"""The one Gemma setting every caller shares. A different name or num_ctx makes Ollama reload the model (4 to 9 s measured), and a shorter
keep_alive lets it be unloaded: so nothing else in live builds its own request body."""

import json
import os
import urllib.request

MODEL = "gemma4:12b-it-q4_K_M"
NUM_CTX = 4096
KEEP_ALIVE = "60m"
HOST = os.environ.get("LIVE_OLLAMA", "http://127.0.0.1:11434")


class Gemma:
    model, keep_alive, extra = MODEL, KEEP_ALIVE, {"num_ctx": NUM_CTX}  # a subclass changes these three and nothing else

    def __init__(self, host=HOST):
        self.host = host

    def _post(self, path, body, timeout):
        r = urllib.request.Request(self.host + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=timeout) as f:
            return json.load(f)

    def ask(self, messages, schema, *, num_predict, temperature=0.0, timeout=90):
        """One chat turn that answers as the schema says. Blocking: callers run it in a thread."""
        body = {
            "model": self.model, "stream": False, "think": False, "format": schema, "keep_alive": self.keep_alive,
            "options": {"temperature": temperature, "num_predict": num_predict, **self.extra}, "messages": messages,
        }  # fmt: skip
        return json.loads(self._post("/api/chat", body, timeout)["message"]["content"])

    def warm(self):
        """Loads the model (or just renews its keep_alive) with one token."""
        body = {
            "model": self.model,
            "keep_alive": self.keep_alive,
            "prompt": "hi",
            "stream": False,
            "options": {"num_predict": 1, **self.extra},
        }
        self._post("/api/generate", body, 300)

    def unload(self):
        """Frees the model's memory now (keep_alive 0), for a game that wants the card."""
        self._post("/api/generate", {"model": self.model, "keep_alive": 0, "stream": False}, 30)


class Small(Gemma):
    """The busy PC's brain: qwen3.5:4b on the processor only (num_gpu 0), so it takes no graphics memory. Sorts 42/45 and chats; it makes no list (ticket 13). Unloads itself after 5 idle minutes."""

    model, keep_alive, extra = "qwen3.5:4b", "5m", {"num_ctx": NUM_CTX, "num_gpu": 0}
