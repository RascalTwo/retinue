#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp==3.14.5", "numpy==2.5.5", "pillow==13.0.0", "zxing-cpp==3.1.1"]
# ///
"""The NAS door with Caddyfile.patch applied, on a local Caddy: a fake Hono, the real live.py, loopback only.
Needs a Caddy binary and the real file: CADDY_BIN=... NAS_CADDYFILE=.../nas-apps/concierge/Caddyfile ./test_door.py"""
import asyncio, os, shutil, socket as sock, subprocess, sys, tempfile
import aiohttp
from aiohttp import web
from aiohttp.test_utils import unused_port
import live

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "Caddyfile.patch"), "rb") as f:
    assert b"\r" not in f.read(), "Caddyfile.patch has CRLF line endings: patch rejects it (see .gitattributes)"  # runs without Caddy, so a Windows checkout finds out
CADDY, STOCK = os.environ.get("CADDY_BIN"), os.environ.get("NAS_CADDYFILE")
if not (CADDY and STOCK):
    sys.exit("skipped: set CADDY_BIN and NAS_CADDYFILE")
SECRET = "fake-secret"
OK = {"Authorization": "Bearer " + SECRET}
live.read = lambda name: SECRET
logging_off = __import__("logging").disable(50)


def render(patched, door, hono, pc):
    """The real Caddyfile (plus the patch) pointed at local ports."""
    work = tempfile.mkdtemp()
    path = os.path.join(work, "nas-apps", "concierge", "Caddyfile")
    os.makedirs(os.path.dirname(path))
    shutil.copy(STOCK, path)
    if patched:
        subprocess.run(["patch", "-p1", "-s", "-d", work, "-i", os.path.join(HERE, "Caddyfile.patch")], check=True)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = text.replace(":8080 {", f":{door} {{").replace("app:3000", f"127.0.0.1:{hono}").replace("{$LIVE_UPSTREAM}", f"127.0.0.1:{pc}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


async def caddy(patched, hono, pc):
    door = unused_port()
    process = subprocess.Popen([CADDY, "run", "--config", render(patched, door, hono, pc), "--adapter", "caddyfile"],
                               env={**os.environ, "VOICE_SECRET": SECRET}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            sock.create_connection(("127.0.0.1", door), 0.2).close()
            return process, f"http://127.0.0.1:{door}"
        except OSError:
            await asyncio.sleep(0.1)
    raise RuntimeError("caddy didn't start")


async def serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    port = unused_port()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner, port


async def fake_hono(seen):
    async def any_route(req):
        seen.append(f"{req.method} {req.path}")
        return web.Response(text="hono")
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", any_route)
    return await serve(app)


async def look(s, base, method, path, **kw):
    async with s.request(method, base + path, **kw) as r:
        return r.status, await r.text()


EXISTING = [
    ("POST", "/voice", OK), ("POST", "/audio", OK), ("POST", "/latest", OK), ("POST", "/media", OK), ("POST", "/status", OK),
    ("POST", "/voice", {}), ("POST", "/voice", {"Authorization": "Bearer wrong"}), ("POST", "/media/remove", {}),
    ("POST", "/nothing", OK), ("PUT", "/voice", OK), ("GET", "/", {}), ("GET", "/health", {}), ("GET", "/assets/app.js", {}), ("HEAD", "/", {}),
]


async def refused(s, base, path, headers=None):
    try:
        await s.ws_connect(base + path, headers=headers)
    except aiohttp.WSServerHandshakeError as e:
        return e.status
    return "opened"


async def main():
    stock_seen, seen = [], []
    stock_hono, stock_hono_port = await fake_hono(stock_seen)
    hono, hono_port = await fake_hono(seen)
    reached = []  # what the PC saw: the door must refuse these without it

    @web.middleware
    async def count(req, handler):
        reached.append(f"{req.method} {req.path_qs}")
        return await handler(req)

    pc_app = live.make_app()
    pc_app.middlewares.append(count)
    pc, pc_port = await serve(pc_app)
    stock_door, stock_base = await caddy(False, stock_hono_port, pc_port)
    door, base = await caddy(True, hono_port, pc_port)
    try:
        async with aiohttp.ClientSession() as s:
            # What the patch must not change: every route that existed.
            for method, path, headers in EXISTING:
                assert await look(s, base, method, path, headers=headers) == await look(s, stock_base, method, path, headers=headers), (method, path)
            assert (await look(s, base, "POST", "/status", headers=OK)) == (200, "hono")
            # The hole it closes: stock sends a /live GET to the page handler, with no secret.
            assert await look(s, stock_base, "GET", "/live/anything") == (200, "hono")
            seen.clear()

            assert await refused(s, base, "/live/ws") == 401  # no ticket
            assert await look(s, base, "POST", "/live/ticket") == (401, "Refused")
            assert await look(s, base, "POST", "/live/ticket", headers={"Authorization": "Bearer wrong"}) == (401, "Refused")
            assert await look(s, base, "GET", "/live/ws?t=x", headers={"Connection": "Upgrade"}) == (401, "Refused")  # not asking for a WebSocket
            assert await look(s, base, "GET", "/live/ws?t=x", headers={"Upgrade": "websocket"}) == (401, "Refused")
            assert not reached, reached  # all of those were refused at the door
            assert await refused(s, base, "/live/ws?t=guess") == 401  # a ticket nobody issued, refused by live.py
            assert reached == ["GET /live/ws?t=guess"], reached
            r = await s.post(base + "/live/ticket", headers=OK)
            assert r.status == 200 and r.content_type == "application/json"
            t = (await r.json())["t"]
            ws = await s.ws_connect(base + "/live/ws?t=" + t)
            assert (await ws.receive_json())["type"] == "hello"
            await ws.send_bytes(b"\x00" + b"\x01\x02" * 1600)
            assert (await ws.receive_bytes()) == b"\x00" + b"\x01\x02" * 1600
            await ws.send_json({"type": "ping", "id": 1})
            assert (await ws.receive_json())["id"] == 1
            await ws.close()
            got = await refused(s, base, "/live/ws?t=" + t)
            assert got == 401, got  # reuse
            for method, path, headers in [("GET", "/live/anything", {}), ("POST", "/live/anything", OK), ("GET", "/live/ticket", OK), ("POST", "/live/ws", OK),
                                          ("GET", "/live/", {}), ("GET", "/live", {}), ("HEAD", "/live/ws", {}), ("GET", "/live/ws?t=x", {})]:  # no upgrade headers: not a socket
                got = await look(s, base, method, path, headers=headers)
                assert got[0] == 401 or (path == "/live" and got[0] == 200), (method, path, got)
            assert not any("/live" in line for line in seen if line != "GET /live"), seen  # nothing for /live/* reached Hono
            assert not [r for r in reached if "/live/anything" in r or r.startswith("HEAD")], reached

            # The PC off: the door says so with a 200 that isn't JSON, which the page reads as offline.
            await pc.cleanup()
            r = await s.post(base + "/live/ticket", headers=OK)
            assert (r.status, r.content_type, await r.text()) == (200, "text/plain", "PC offline, not sent")
            assert await refused(s, base, "/live/ws?t=x") == 200
    finally:
        for p in (door, stock_door):
            p.terminate()
            p.wait()
        await hono.cleanup()
        await stock_hono.cleanup()
    print("ok")


asyncio.run(asyncio.wait_for(main(), 60))
