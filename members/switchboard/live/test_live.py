#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp==3.14.5", "numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1"]
# ///
"""The live socket's rules: ticket, socket, one session. In-process on loopback, no secret file, no real clock. Run: ./test_live.py"""
import asyncio, faulthandler, logging, types
import aiohttp
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
import ear, fakes, live

SECRET = "fake-secret"
logging.disable(logging.CRITICAL)
faulthandler.dump_traceback_later(120, exit=True)  # a hang is a failure, with its stack (wait_for can't stop a spin)
live.read = lambda name: SECRET
OK = {"Authorization": "Bearer " + SECRET}
clock = types.SimpleNamespace(now=1000.0)
live.time = types.SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 1_700_000_000.0)


async def served():
    clock.now = 1000.0
    client = TestClient(TestServer(live.make_app()))
    await client.start_server()
    return client


async def ticket(c, headers=OK):
    r = await c.post("/live/ticket", headers=headers)
    return r.status, (await r.json())["t"] if r.status == 200 else None


async def opens(c, t, **kw):
    """The socket, or the status the handshake was refused with."""
    try:
        return await c.ws_connect("/live/ws?t=" + t, **kw)
    except aiohttp.WSServerHandshakeError as e:
        return e.status


async def tickets():
    c = await served()
    assert (await c.post("/live/ticket")).status == 401
    assert (await c.post("/live/ticket", headers={"Authorization": "Bearer wrong"})).status == 401
    assert (await c.post("/live/ticket", headers={"Authorization": "Bearer café"})).status == 401  # not ASCII: refused, not a crash
    assert (await c.get("/live/ticket", headers=OK)).status == 405
    status, t = await ticket(c)
    assert status == 200 and len(t) >= 22, t  # 128 bits is 22 URL-safe characters
    assert (await ticket(c))[1] != t
    await c.close()

    c = await served()  # asks per minute: refused asks count too, and a minute later it's fine
    for _ in range(live.MAX_PER_MINUTE):
        await c.post("/live/ticket", headers={"Authorization": "x"})
    assert (await c.post("/live/ticket", headers=OK)).status == 429
    clock.now += 61
    assert (await ticket(c))[0] == 200
    await c.close()

    c = await served()  # outstanding tickets are capped, and expired ones don't count
    live.MAX_PER_MINUTE, per_minute = 1000, live.MAX_PER_MINUTE
    for _ in range(live.MAX_TICKETS):
        assert (await ticket(c))[0] == 200
    assert (await ticket(c))[0] == 429
    clock.now += live.TICKET_TTL + 1
    assert (await ticket(c))[0] == 200
    live.MAX_PER_MINUTE = per_minute
    await c.close()


async def sockets():
    c = await served()
    assert await opens(c, "") == 401  # refused before any upgrade
    assert await opens(c, "guess") == 401
    _, t = await ticket(c)
    ws = await opens(c, t)
    hello = await ws.receive_json()
    assert hello["type"] == "hello" and hello["max"] == live.MAX_MESSAGE and hello["heartbeat"] == live.HEARTBEAT, hello
    await ws.send_json({"type": "ping", "id": 7})
    assert await ws.receive_json() == {"type": "pong", "id": 7, "now": 1_700_000_000_000}
    audio = bytes(range(256)) * 12 + b"\x00\xff"
    await ws.send_bytes(audio)
    m = await ws.receive()
    assert m.type == WSMsgType.BINARY and m.data == audio  # the same bytes come back
    await ws.send_str("not json")
    assert (await ws.receive_json())["type"] == "error"
    await ws.send_json({"type": "nope"})
    assert (await ws.receive_json())["type"] == "error"
    await ws.send_json({"type": "ping", "id": 8})
    assert (await ws.receive_json())["id"] == 8  # a bad message didn't end the session
    assert await opens(c, t) == 401  # one use
    await ws.close()
    _, t = await ticket(c)
    clock.now += live.TICKET_TTL + 1
    assert await opens(c, t) == 401  # expired
    await c.close()


async def one_session():
    c = await served()
    first = await opens(c, (await ticket(c))[1])
    await first.receive_json()
    second = await opens(c, (await ticket(c))[1])
    await second.receive_json()
    m = await first.receive()
    assert m.type == WSMsgType.CLOSE and m.data == live.REPLACED and m.extra == "replaced by a newer session", m  # the newest wins
    await second.send_json({"type": "ping", "id": 1})
    assert (await second.receive_json())["id"] == 1
    await second.close()
    await asyncio.sleep(0.05)
    assert c.app["state"]["session"] is None
    await c.close()


async def limits():
    live.MAX_MESSAGE = 10_000  # small, so the refusal doesn't race the rest of a megabyte still being sent
    c = await served()
    ws = await opens(c, (await ticket(c))[1])
    await ws.receive_json()
    await ws.send_bytes(b"x" * (live.MAX_MESSAGE + 1))
    m = await ws.receive()
    assert m.type == WSMsgType.CLOSE and m.data == 1009, m  # message too big
    await c.close()
    live.MAX_MESSAGE = 1_000_000

    live.ORIGINS = ["https://concierge.example"]
    c = await served()
    assert await opens(c, (await ticket(c))[1], headers={"Origin": "https://evil.example"}) == 403
    assert await opens(c, (await ticket(c))[1]) == 403  # no Origin: not a browser page of ours
    t = (await ticket(c))[1]
    assert await opens(c, t, headers={"Origin": "https://evil.example"}) == 403
    assert await opens(c, t, headers={"Origin": "https://concierge.example"}) == 401  # the wrong Origin still spent it
    ws = await opens(c, (await ticket(c))[1], headers={"Origin": "https://concierge.example"})
    assert (await ws.receive_json())["type"] == "hello"
    await ws.close()
    live.ORIGINS = []
    await c.close()

    live.HEARTBEAT = 0.1  # it pings by itself, so a silent phone's socket carries traffic
    c = await served()
    ws = await opens(c, (await ticket(c))[1], autoping=False)
    await ws.receive_json()
    assert (await asyncio.wait_for(ws.receive(), 2)).type == WSMsgType.PING
    await c.close()


async def transcribing():
    # GIVEN switchboard with a recording, THEN the ear that is already loaded here hears it, whole or in pieces
    e = fakes.FakeEar()
    e.text = "turn on the lights"
    c = TestClient(TestServer(live.make_app(ear=e)))
    await c.start_server()
    seconds = lambda s: fakes.tone(s, 8000)
    r = await c.post("/live/transcribe", data=seconds(3), headers=OK)
    assert r.status == 200 and await r.json() == {"text": "turn on the lights", "ms": 5, "pieces": 1} and e.heard == [96000]
    r = await c.post("/live/transcribe", data=seconds(260), headers=OK)
    assert (await r.json())["pieces"] == 3  # over 2 minutes is cut
    # THEN a wrong secret, an empty body, half a sample and more than 10 minutes are refused, and the ear hears none of them
    heard = len(e.heard)
    assert (await c.post("/live/transcribe", data=seconds(1))).status == 401
    assert (await c.post("/live/transcribe", data=seconds(1), headers={"Authorization": "Bearer café"})).status == 401
    assert (await c.post("/live/transcribe", data=b"", headers=OK)).status == 400
    assert (await c.post("/live/transcribe", data=b"\0\0\0", headers=OK)).status == 400
    assert (await c.post("/live/transcribe", data=b"\0" * (live.MAX_AUDIO + 2), headers=OK)).status == 413
    assert len(e.heard) == heard
    # WHEN the ear is busy past its wait, THEN it says so (503 busy), and WHEN it fails or is not there, THEN an error, never an empty text
    class Busy(fakes.FakeEar):
        async def hear(self, pcm16, wait=None):
            raise ear.EarBusy("busy")

    class Broken(fakes.FakeEar):
        async def hear(self, pcm16, wait=None):
            raise ear.EarError("out of memory")

    for ears, status, body in ((Busy(), 503, {"error": "busy", "busy": True}), (Broken(), 500, {"error": "out of memory"}), (None, 503, {"error": "no ear here", "busy": True})):
        k = TestClient(TestServer(live.make_app(ear=ears)))
        await k.start_server()
        r = await k.post("/live/transcribe", data=seconds(1), headers=OK)
        assert (r.status, await r.json()) == (status, body), (r.status, await r.json())
        await k.close()
    await c.close()


for case in (tickets, sockets, one_session, limits, transcribing):
    asyncio.run(asyncio.wait_for(case(), 15))  # a hang is a failure
print("ok")
