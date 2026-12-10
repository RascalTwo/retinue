import { describe, expect, it } from "vitest";
import { OFFLINE, makeApp } from "./app.ts";

type Call = {
  url: string;
  auth: string | null;
  type: string | null;
  body: string;
  media: (string | null)[];
};

function upstream(reply: (url: string) => Response | Error) {
  const calls: Call[] = [];
  const send: typeof fetch = async (input, init) => {
    const url = input instanceof Request ? input.url : input.toString();
    const headers = new Headers(init?.headers);
    calls.push({
      url,
      auth: headers.get("authorization"),
      type: headers.get("content-type"),
      body: await new Response(init?.body).text(),
      media: ["x-media-id", "x-media-offset", "x-media-size"].map((h) => headers.get(h)),
    });
    const r = reply(url);
    if (r instanceof Error) throw r;
    return r;
  };
  return { calls, app: makeApp("http://pc:8791", send) };
}

const post = (path: string, body = "", type = "application/json") =>
  new Request(`http://concierge${path}`, {
    method: "POST",
    body,
    headers: { authorization: "Bearer s", "content-type": type },
  });

describe("concierge's door to switchboard", () => {
  it("passes a message through with its secret and body, and returns switchboard's answer as is", async () => {
    const { calls, app } = upstream(() => new Response("Sent to Usher", { status: 200 }));
    const r = await app.request(post("/voice", '{"text":"hi"}'));
    expect([r.status, await r.text()]).toEqual([200, "Sent to Usher"]);
    expect(calls).toEqual([
      {
        url: "http://pc:8791/voice",
        auth: "Bearer s",
        type: "application/json",
        body: '{"text":"hi"}',
        media: [null, null, null],
      },
    ]);
  });

  it("passes a piece of a photo or video through with what it is and where it goes", async () => {
    // GIVEN switchboard taking pieces
    const { calls, app } = upstream(() => Response.json({ have: 3 }));
    // WHEN the page sends one
    const piece = post("/media", "abc", "application/octet-stream");
    piece.headers.set("x-media-id", "a1");
    piece.headers.set("x-media-offset", "0");
    piece.headers.set("x-media-size", "3");
    const r = await app.request(piece);
    // THEN switchboard gets it unchanged, and its answer comes back
    expect([r.status, await r.json()]).toEqual([200, { have: 3 }]);
    expect(calls[0]).toMatchObject({
      url: "http://pc:8791/media",
      body: "abc",
      media: ["a1", "0", "3"],
    });
    expect((await app.request(post("/media/remove"))).status).toBe(200);
  });

  it("keeps switchboard's refusals", async () => {
    const { app } = upstream(() => new Response("Refused", { status: 401 }));
    expect((await app.request(post("/sessions"))).status).toBe(401);
  });

  it("says the PC is offline, with a 200 the watch will show, when switchboard can't be reached", async () => {
    const { app } = upstream(() => new TypeError("fetch failed"));
    const r = await app.request(post("/audio", "pcm", "application/octet-stream"));
    expect([r.status, await r.text()]).toEqual([200, OFFLINE]);
  });

  it("forwards only the routes it knows", async () => {
    const { calls, app } = upstream(() => new Response("x"));
    expect((await app.request(post("/anything"))).status).toBe(404);
    expect(calls).toEqual([]);
  });

  it("reports which machine is down", async () => {
    const up = upstream(() => Response.json({ here: "PC", mac: "asleep" }));
    expect(await (await up.app.request(post("/status"))).json()).toEqual({
      pc: "up",
      mac: "asleep",
    });
    const down = upstream(() => new TypeError("fetch failed"));
    expect(await (await down.app.request(post("/status"))).json()).toEqual({
      pc: "down",
      mac: "unknown",
    });
    const odd = upstream(() => Response.json({ nonsense: true }));
    expect(await (await odd.app.request(post("/status"))).json()).toEqual({
      pc: "up",
      mac: "unknown",
    });
  });
});
