"""The conversation on disk: one JSON line per thing that happened, only ever appended to. Words, never pictures or audio."""

import json
import logging
import os
import time

log = logging.getLogger("live")
STATE = os.environ.get("LIVE_STATE", os.path.join(os.path.expanduser("~"), ".agents", "state", "switchboard", "live"))


class Store:
    def __init__(self, folder=STATE, clock=time.time):
        self.path, self.clock = os.path.join(folder, "conversation.jsonl"), clock
        os.makedirs(folder, exist_ok=True)

    def append(self, k, **data):
        """Adds one record. A full disk or a locked file is logged, and the conversation carries on in memory."""
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"k": k, "ts": round(self.clock(), 3), **data}, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("couldn't save the conversation")

    def records(self):
        """Everything since the last "over" (Start over), oldest first. A torn last line from a crash is skipped."""
        out = []
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get("k") == "over":
                        out = []
                    else:
                        out.append(r)
        except FileNotFoundError:
            pass
        return out
