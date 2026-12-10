#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp==3.14.5", "numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1", "ptts==0.7.1"]
# ///
"""The live socket: a one-use ticket, then a WebSocket from the phone. Also two POSTs for switchboard: /live/answer, the Operator's answer to a question from Live, and /live/transcribe, a recording to be heard by the ear that is loaded here. A separate process from switchboard.py so a crash here can't stop dictation.
The socket carries the phone's audio and pictures to the conversation (conversation.py) and its words, answers and Harper's voice back.
Every binary frame starts with a type byte: 0 echo (both ways, the #live-test page), 1 audio and 2 picture (phone to PC), 3 an answer's WAV and 4 a whole picture (PC to phone).
With no conversation, as in the tests of the ticket and the socket, it only echoes and times. See ../README.md and docs/adr/."""

import asyncio, collections, hmac, json, logging, os, secrets, sys, time
from aiohttp import WSMsgType, web
from ear import EarBusy, hear_all
from tasks import Tasks

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # switchboard's config.py
from config import need  # noqa: E402

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "switchboard")  # the same secret file as switchboard.py
HOST = os.environ.get("LIVE_HOST", "")  # the PC's Tailscale address: not on the LAN or the internet. Required to serve
PORT = int(os.environ.get("LIVE_PORT", 8792))
ORIGINS = [
    o for o in os.environ.get("LIVE_ORIGINS", "").split(",") if o
]  # e.g. https://concierge.example.com; empty = any, since a ticket is the gate
TICKET_TTL = 30  # seconds a ticket can be used in
MAX_TICKETS = 20  # outstanding at once
MAX_PER_MINUTE = 20  # ticket requests, refused ones included, so guessing the secret is slow too
MAX_MESSAGE = 2_000_000  # bytes; a 100 ms audio chunk is 3,201, and a 1280 px picture at JPEG 75 is 50 to 400 kB. The page drops a picture bigger than this instead of being cut off.
MAX_AUDIO = 20_000_000  # bytes of a recording switchboard sends to be transcribed: about 10 minutes, as its own limit
EAR_WAIT = (
    10  # seconds a recording waits for the ear's turn behind a sentence, per piece, before it is told to go elsewhere
)
ECHO, AUDIO, PICTURE = 0, 1, 2
HEARTBEAT = 20  # seconds between pings; keeps an idle socket alive through NAT, and drops a dead one in about 30
REPLACED = 4001  # close code for a session pushed out by a newer one

log = logging.getLogger("live")


def read(name):
    with open(os.path.join(CONFIG, name), encoding="utf-8") as f:
        return f.read().strip()


def refuse(status=401):
    return web.Response(status=status, text="Refused")


def authorised(req):
    return hmac.compare_digest(req.headers.get("Authorization", "").encode(), ("Bearer " + read("secret")).encode())


async def answer_card(req):
    """switchboard's call when the Operator has answered a question from Live (or can't). {shown: true} means a phone has it, so switchboard sends no notification.
    Only reachable on the tailnet address: the NAS's Caddy refuses every /live/ path but the ticket and the socket."""
    if not authorised(req):
        log.warning("refused: bad secret on an answer")
        return refuse()
    conv = req.app["conversation"]
    try:
        m = await req.json()
        ids, text = [str(i) for i in m["ids"]], str(m["text"]).strip()
    except (ValueError, KeyError, TypeError):
        return refuse(400)
    return web.json_response({"shown": bool(conv and await conv.answered(ids, text, bool(m.get("failed"))))})


async def transcribe(req):
    """switchboard's dictation, through the ear that is already loaded here. The body is 16 kHz 16-bit mono PCM; the reply {"text", "ms", "pieces"}.
    A failure is never an empty text: 503 {"error", "busy"} when the ear isn't running or couldn't take it in EAR_WAIT s (switchboard then runs its own), 500 {"error"} when it failed on this audio.
    Tailnet address only, like /live/answer."""
    if not authorised(req):
        log.warning("refused: bad secret on a transcription")
        return refuse()
    ear = req.app["ear"]
    pcm = await req.read()  # more than MAX_AUDIO is a 413 before it gets here
    if not pcm or len(pcm) % 2:
        return web.json_response({"error": "expected 16-bit samples"}, status=400)
    try:
        if ear is None:
            raise EarBusy("no ear here")  # the same advice: go elsewhere
        text, ms, pieces = await hear_all(ear, pcm, EAR_WAIT)
    except EarBusy as e:
        return web.json_response({"error": str(e), "busy": True}, status=503)
    except Exception as e:
        log.warning("a transcription failed: %r", e)
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"text": text, "ms": ms, "pieces": pieces})


async def ticket(req):
    state = req.app["state"]
    now = time.monotonic()
    while state["asked"] and now - state["asked"][0] > 60:
        state["asked"].popleft()
    state["asked"].append(now)
    if len(state["asked"]) > MAX_PER_MINUTE:
        return refuse(429)
    if not authorised(req):
        log.warning("refused: bad secret")
        return refuse()
    tickets = state["tickets"]
    for t in [t for t, until in tickets.items() if until < now]:
        del tickets[t]
    if len(tickets) >= MAX_TICKETS:
        return refuse(429)
    t = secrets.token_urlsafe(16)  # 128 bits
    tickets[t] = now + TICKET_TTL
    return web.json_response({"t": t})


async def socket(req):
    state = req.app["state"]
    until = state["tickets"].pop(
        req.query.get("t", ""), None
    )  # popped first: a ticket is spent even if the Origin is wrong
    if until is None or until < time.monotonic():
        return refuse()  # answered as a plain 401 before any upgrade
    if ORIGINS and req.headers.get("Origin") not in ORIGINS:
        return refuse(403)
    ws = web.WebSocketResponse(heartbeat=HEARTBEAT, max_msg_size=MAX_MESSAGE)
    await ws.prepare(req)
    old, state["session"] = (
        state["session"],
        ws,
    )  # one session: a new one replaces the old, because a phone that lost signal comes back before the PC notices the old socket is dead
    if old is not None and not old.closed:
        await old.close(code=REPLACED, message=b"replaced by a newer session")
    await ws.send_json({"type": "hello", "now": now_ms(), "max": MAX_MESSAGE, "heartbeat": HEARTBEAT})
    conv, scanning = req.app["conversation"], None
    if conv:
        await conv.attach(ws.send_json, ws.send_bytes)
    async for m in ws:
        try:
            if m.type == WSMsgType.BINARY:
                kind, body = (m.data[0] if m.data else -1), bytes(m.data[1:])
                if kind == ECHO:
                    await ws.send_bytes(m.data)  # the page plays its tone back from this
                elif conv and kind == AUDIO:
                    await conv.audio(body)
                elif conv and kind == PICTURE:
                    if (
                        scanning is None or scanning.done()
                    ):  # a picture that comes while the last is still being read is dropped
                        scanning = req.app["tasks"].spawn(conv.picture(body))
                else:
                    await ws.send_json({"type": "error", "error": "unknown binary frame type"})
            elif m.type == WSMsgType.TEXT:
                message = parse(m.data)
                if conv and message.get("type") in conv.COMMANDS:
                    req.app["tasks"].spawn(conv.command(message))
                else:
                    await ws.send_json(answer(m.data))
        except Exception:
            log.exception("a message failed")
    if state["session"] is ws:
        state["session"] = None
        if conv:
            conv.detach()
    return ws


def now_ms():
    return round(time.time() * 1000)


def parse(text):
    try:
        message = json.loads(text)
    except ValueError:
        return {}
    return message if isinstance(message, dict) else {}


def answer(text):
    message = parse(text)
    if isinstance(message, dict) and message.get("type") == "ping":
        return {"type": "pong", "id": message.get("id"), "now": now_ms()}
    return {"type": "error", "error": 'expected {"type": "ping"} or a binary frame'}


def make_app(conversation=None, startup=None, ear=None):
    """conversation: what the socket talks to (None: only echo and ping). startup: a coroutine function run in the background once serving, to load the models. ear: the transcriber switchboard may also use."""
    app = web.Application(client_max_size=MAX_AUDIO)
    app["conversation"], app["tasks"], app["ear"] = conversation, Tasks(), ear
    app["state"] = {"tickets": {}, "asked": collections.deque(), "session": None}
    app.router.add_post("/live/ticket", ticket)
    app.router.add_get("/live/ws", socket)
    app.router.add_post("/live/answer", answer_card)
    app.router.add_post("/live/transcribe", transcribe)

    async def begin(app):
        if startup:
            app["tasks"].spawn(startup())  # the socket opens at once; the ear and Harper take a minute

    async def end(app):
        if conversation:
            await conversation.stop()

    app.on_startup.append(begin)
    app.on_cleanup.append(end)
    return app


def real():
    """The conversation with the real ear, Gemma and Harper."""
    import busy
    from conversation import Conversation
    from ask_operator import Operator
    from ear import Ear
    from gemma import Gemma, Small
    from store import Store
    from voice import Voice

    ear, voice = Ear(), Voice()
    conv = Conversation(ear, Gemma(), voice, Store(), operator=Operator(lambda: read("secret"), need("LIVE_SWITCHBOARD", "switchboard's address, http://host:8791")), small=Small())

    async def load():
        conv.watcher = asyncio.create_task(busy.watch(busy.sample, conv.set_busy))  # a game wanting the card: Live gives it back
        for result in await asyncio.gather(ear.start(), voice.start(), return_exceptions=True):
            if isinstance(result, Exception):
                log.error("didn't start: %r", result)
        await conv.status()  # a failed ear is told to the phone: it says the PC's ear isn't ready

    return conv, load, ear


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    read("secret")  # stop at once, naming the file, if it's missing
    HOST = need("LIVE_HOST", "the Tailscale address of this machine")
    conversation, load, ear = real()
    web.run_app(
        make_app(conversation, load, ear),
        host=HOST,
        port=PORT,
        access_log=None,
        print=lambda *_: log.info("listening on %s:%s", HOST, PORT),
    )  # no access log: the ticket is in the URL
