"""What kind of thing was said, and what was being shown, in one call."""

ROUTES = {"do": "a request, or a correction to one: do, add, move, put, remind, send, set, start, stop, buy, order, save, find out, check. Also a short follow-on to the request just before it (\"and this to my bedroom cupboard\", \"that one too\", \"same place\"). Also any question about their own things or the outside world: temperature, stock, how many are left, calendar, email, weather, is a door closed, did it work, did it go through. Not a general question.",
          "look": "a question answered only by looking at what's in front of the camera now: what is this, what does it say, read me what's printed on it (expiry date, serial number, price), what colour, how many do you see, is this one open.",
          "chat": "small talk, thanks, a short reaction (cool, nice), a joke, and anything you can answer from knowledge alone, with nothing of theirs or the outside world's to look up: arithmetic (what is one plus seven), a definition, a name or idea they ask you for.",
          "none": "not for the assistant: talking to another person, a filler word, thinking aloud."}
SCHEMA = {"type": "object", "properties": {"kind": {"type": "string", "enum": list(ROUTES)}, "seen": {"type": "string"}}, "required": ["kind", "seen"]}
SYSTEM = "Someone talks aloud to a live assistant. Sort the sentence.\nkind:\n" + "\n".join(f"- {k}: {v}" for k, v in ROUTES.items()) + "\nseen: if there are pictures, they're from the phone's camera while the sentence was said, in order. Name the main thing shown (each different one, in order), copying brand, variety and size exactly as printed, in at most 20 words. \"\" when there are no pictures or nothing in particular is shown. The pictures don't change kind."


def sort(gemma, text, before="", images=(), previous=""):
    """(kind, seen) for one sentence and the pictures taken while it was said. previous: their request a moment ago, which a follow-on sentence continues. Blocking."""
    user = {"role": "user", "content": (f"The assistant just said: {before}\n" if before else "") + (f"A moment ago they asked: {previous}\n" if previous else "") + f"The person said: {text}"}
    if images:
        user["images"] = list(images)
    j = gemma.ask([{"role": "system", "content": SYSTEM}, user], SCHEMA, num_predict=90)
    return j["kind"], " ".join(j["seen"].split())
