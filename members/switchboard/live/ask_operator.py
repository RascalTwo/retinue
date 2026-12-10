"""Hands a request to switchboard, which gives it to the Operator and watches for its answer. Live never touches herdr: that is switchboard's, and it already
opens the Operator, closes it after 55 idle minutes, and notifies. The answer comes back as a POST to live.py's /live/answer (see live.py).
A picture goes up through switchboard's /media like any upload from the phone, as a private file unless it is kept, so switchboard's rules for deleting them apply. Live writes nothing to disk."""

import asyncio
import json
import urllib.error
import urllib.request
import uuid

MAX_PIECE = 8_000_000  # switchboard's limit for one piece; a picture the socket carried is far smaller (shortcut: no pieces, so a bigger one is refused, not split)


class Operator:
    def __init__(self, secret, url):
        self.secret, self.url = secret, url  # secret: a function, read each time, as live.py's tickets do

    def post(self, path, body, headers, timeout):
        req = urllib.request.Request(self.url + path, body, {"Authorization": "Bearer " + self.secret(), **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode()
        except urllib.error.HTTPError as e:
            raise OSError(f"switchboard said {e.code}: {e.read().decode()[:80]}") from None

    def upload(self, jpg, timeout=30):
        """One picture to switchboard's /media; its id, and its size."""
        if len(jpg) > MAX_PIECE:
            raise OSError("a picture is too big to send")
        fid = uuid.uuid4().hex
        self.post("/media", jpg, {"X-Media-Id": fid, "X-Media-Offset": "0", "X-Media-Size": str(len(jpg)), "Content-Type": "application/octet-stream"}, timeout)
        return fid

    def send(self, ids, text, pictures=(), keep=False, timeout=30):
        """The words, to the Operator, tagged with the cards they answer, and the pictures (private unless keep). Raises when switchboard doesn't say it went."""
        media = [{"id": self.upload(jpg), "size": len(jpg), "name": f"live-{i}.jpg", "private": not keep} for i, jpg in enumerate(pictures, 1)]
        body = {"text": text, "to": "operator", "live": ids, **({"media": media} if media else {})}
        said = self.post("/voice", json.dumps(body).encode(), {"Content-Type": "application/json"}, timeout)
        if said != "Sent to Operator":  # "Mac asleep, not sent", "Too many messages, not sent", "Files not all here, not sent"
            raise OSError(said)

    async def wake(self):
        """Asks switchboard to have an Operator tab open (it sends the Operator nothing), so the first request doesn't wait for one to start."""
        await asyncio.to_thread(self.post, "/operator/wake", b"", {}, 10)

    async def ask(self, ids, text, pictures=(), keep=False):
        await asyncio.to_thread(self.send, ids, text, pictures, keep)
