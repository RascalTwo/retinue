// The PC's live service as the Live screen sees it: the door's ticket POST, then a socket that takes each ticket once, keeps what the phone sends, and says what a test tells it to.
import type { Page, WebSocketRoute } from "@playwright/test";

export const SECRET = "right-secret";

export type Frame = { type: number; bytes: Buffer };

export type Pc = {
  tickets: string[];
  opened: string[];
  frames: Frame[]; // binary, from the phone
  commands: Record<string, unknown>[]; // JSON, from the phone
  sockets: WebSocketRoute[];
  /** A JSON message to the phone, on the newest socket. */
  say(message: Record<string, unknown>): void;
  /** A binary frame to the phone: the type byte, then the bytes. */
  sendFrame(type: number, bytes: Buffer): void;
  /** What the PC says when a new socket opens, after hello. */
  history: Record<string, unknown>;
  ofType(type: number): Frame[];
  commandsOf(type: string): Record<string, unknown>[];
};

export async function fakeLivePc(
  page: Page,
  opts: { ticket?: "offline" | "wrong secret"; history?: Record<string, unknown> } = {},
): Promise<Pc> {
  const pc: Pc = {
    tickets: [],
    opened: [],
    frames: [],
    commands: [],
    sockets: [],
    history: opts.history ?? { type: "history", log: [], items: [] },
    say: (m) => pc.sockets.at(-1)?.send(JSON.stringify(m)),
    sendFrame: (type, bytes) =>
      pc.sockets.at(-1)?.send(Buffer.concat([Buffer.from([type]), bytes])),
    ofType: (type) => pc.frames.filter((f) => f.type === type),
    commandsOf: (type) => pc.commands.filter((c) => c["type"] === type),
  };
  await page.route("**/*", (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const path = new URL(req.url()).pathname;
    if (path === "/live/ticket") {
      if (opts.ticket === "offline")
        return route.fulfill({ status: 200, body: "PC offline, not sent" });
      if (req.headers()["authorization"] !== `Bearer ${SECRET}` || opts.ticket === "wrong secret")
        return route.fulfill({ status: 401, body: "Refused" });
      const t = `ticket-${pc.tickets.length + 1}`;
      pc.tickets.push(t);
      return route.fulfill({ json: { t } });
    }
    return route.fulfill({ json: path === "/status" ? { pc: "up", mac: "awake" } : {} });
  });
  await page.routeWebSocket(/\/live\/ws/u, (ws: WebSocketRoute) => {
    const t = new URL(ws.url()).searchParams.get("t") ?? "";
    if (!pc.tickets.includes(t) || pc.opened.includes(t)) {
      void ws.close({ code: 3000, reason: "refused" });
      return;
    }
    pc.opened.push(t);
    pc.sockets.push(ws);
    ws.send(JSON.stringify({ type: "hello", now: Date.now(), max: 2_000_000, heartbeat: 20 }));
    ws.send(JSON.stringify(pc.history));
    ws.send(JSON.stringify({ type: "status", ear: true, voice: true }));
    ws.onMessage((m) => {
      if (typeof m !== "string") {
        pc.frames.push({ type: m[0] ?? -1, bytes: m.subarray(1) });
        return;
      }
      const message: unknown = JSON.parse(m);
      if (typeof message === "object" && message !== null)
        pc.commands.push(Object.fromEntries(Object.entries(message)));
    });
  });
  return pc;
}
