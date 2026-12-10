import { expect, test, type Page, type WebSocketRoute } from "@playwright/test";

const SECRET = "right-secret";

type Pc = {
  tickets: string[]; // issued, in order
  opened: string[]; // the ticket each socket was opened with
  pings: number;
  audio: Buffer[]; // binary frames the PC received
  sockets: WebSocketRoute[];
};

// The door and live.py as the page sees them: POST /live/ticket, then a socket that takes each ticket once and echoes.
async function fakePc(
  page: Page,
  opts: { ticket?: "offline" | "wrong secret" | "no ticket"; socket?: "refuses" | "corrupts" } = {},
): Promise<Pc> {
  const pc: Pc = { tickets: [], opened: [], pings: 0, audio: [], sockets: [] };
  await page.route("**/*", (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const path = new URL(req.url()).pathname;
    if (path === "/live/ticket") {
      if (opts.ticket === "offline")
        return route.fulfill({ status: 200, body: "PC offline, not sent" });
      if (opts.ticket === "no ticket") return route.fulfill({ json: { nope: 1 } });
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
    if (opts.socket === "refuses" || !pc.tickets.includes(t) || pc.opened.includes(t)) {
      void ws.close({ code: 3000, reason: "refused" });
      return;
    }
    pc.opened.push(t);
    pc.sockets.push(ws);
    ws.send(JSON.stringify({ type: "hello", now: Date.now(), max: 1_000_000, heartbeat: 20 }));
    ws.onMessage((m) => {
      if (typeof m !== "string") {
        pc.audio.push(m);
        ws.send(opts.socket === "corrupts" ? Buffer.from(m.map((b) => 255 - b)) : m);
        return;
      }
      pc.pings++;
      const ping: unknown = JSON.parse(m);
      const id = typeof ping === "object" && ping !== null && "id" in ping ? ping.id : null;
      ws.send(JSON.stringify({ type: "pong", id, now: Date.now() }));
    });
  });
  return pc;
}

// The page's clock stands still from the moment it's connected, and only moves when the test says so.
async function pausedOnceConnected(page: Page) {
  const start = new Date("2026-11-25T12:00:00Z");
  await page.clock.install({ time: start });
  await page.goto("/#live-test");
  await expect(page.getByRole("status").first()).toContainText("Connected to the PC.");
  await page.clock.pauseAt(new Date(start.getTime() + 30_000));
}

test.beforeEach(async ({ page }, info) => {
  await page.addInitScript((s) => localStorage.setItem("concierge-secret", s), SECRET);
  const expected = info.title.includes("refused") ? /status of 401/u : null;
  page.on("console", (m) => {
    if (m.type() === "error" && !expected?.test(m.text()))
      throw new Error(`console error: ${m.text()}`);
  });
  page.on("pageerror", (e) => {
    throw e;
  });
});

test("nothing on the front page leads to the test screen", async ({ page }) => {
  await fakePc(page);
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Talk" })).toBeVisible();
  await expect(page.getByText(/test/iu)).toHaveCount(0); // Go live is there; the test screen is not
  await page.goto("/#live-test");
  await expect(page.getByRole("heading", { name: "Live connection test" })).toBeVisible();
  await page.getByRole("button", { name: "Back to Concierge" }).click();
  await expect(page.getByRole("button", { name: "Talk" })).toBeVisible();
});

test("connects with a ticket, times 20 pings, and plays a tone that came back", async ({
  page,
}) => {
  const pc = await fakePc(page);
  await page.goto("/#live-test");
  await expect(page.getByRole("status").first()).toContainText("Connected to the PC.");
  expect(pc.opened).toEqual(["ticket-1"]); // one ticket, spent once

  await page.getByRole("button", { name: "Time 20 pings" }).click();
  await expect(
    page.getByText(/Round trip over 20 pings: median [\d.]+ ms, worst [\d.]+ ms\./u),
  ).toBeVisible();
  expect(pc.pings).toBe(20);

  await page.getByRole("button", { name: "Send a tone and play what comes back" }).click();
  await expect(page.getByText("Tone came back identical: 5 chunks, 16000 bytes")).toBeVisible();
  await expect(page.getByText(/Played\./u)).toBeVisible();
  expect(pc.audio).toHaveLength(5);
  expect(pc.audio.every((b) => b.length === 3201 && b[0] === 0)).toBe(true); // the echo type, then 100 ms
  const samples = new Int16Array(
    Buffer.concat(pc.audio.map((b) => b.subarray(1))).buffer.slice(0, 16000),
  );
  expect(samples.some((x) => Math.abs(x) > 1000)).toBe(true); // a real tone, not silence
});

test("a socket that stays silent for 5 minutes counts down, then is asked if it is there", async ({
  page,
}) => {
  const pc = await fakePc(page);
  await pausedOnceConnected(page);
  await page.getByRole("button", { name: "Stay silent for 5 minutes" }).click();
  await expect(page.getByText("5:00 left")).toBeVisible();
  await page.clock.runFor(60_000);
  await expect(page.getByText("4:00 left")).toBeVisible();
  await expect(page.getByRole("progressbar", { name: "Time silent" })).toHaveAttribute(
    "value",
    "60",
  );
  expect(pc.pings).toBe(0); // it sent nothing meanwhile
  await page.clock.runFor(240_000);
  await expect(page.getByText(/Silent for 5:00 and still answering/u)).toBeVisible();
  expect(pc.pings).toBe(1);
});

test("a socket that drops during the silent test says when and why, and a new try gets a new ticket", async ({
  page,
}) => {
  const pc = await fakePc(page);
  await pausedOnceConnected(page);
  await page.getByRole("button", { name: "Stay silent for 5 minutes" }).click();
  await page.clock.runFor(90_000);
  await pc.sockets[0]?.close({ code: 4001, reason: "replaced by a newer session" });
  await expect(
    page.getByText("Dropped after 1:30: replaced by a newer live session."),
  ).toBeVisible();
  await expect(page.getByText("Closed: replaced by a newer live session.")).toBeVisible();
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Connected to the PC.")).toBeVisible();
  expect(pc.tickets).toEqual(["ticket-1", "ticket-2"]);
});

test("a wrong secret is refused and says so", async ({ page }) => {
  await fakePc(page, { ticket: "wrong secret" });
  await page.goto("/#live-test");
  await expect(page.getByText("The secret was refused.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Time 20 pings" })).toBeDisabled();
});

test("a ticket reply that isn't JSON means the PC is offline", async ({ page }) => {
  await fakePc(page, { ticket: "offline" });
  await page.goto("/#live-test");
  await expect(page.getByText("PC offline: the door answered, but the PC didn't.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});

test("a ticket reply with no ticket in it is a failure, not offline", async ({ page }) => {
  await fakePc(page, { ticket: "no ticket" });
  await page.goto("/#live-test");
  await expect(page.getByText("The ticket reply had no ticket in it.")).toBeVisible();
});

test("a socket the PC refuses to open says it didn't open", async ({ page }) => {
  await fakePc(page, { socket: "refuses" });
  await page.goto("/#live-test");
  await expect(
    page.getByText("The socket didn't open: the ticket was refused, or the PC went away."),
  ).toBeVisible();
});

test("a tone that comes back changed says so", async ({ page }) => {
  await fakePc(page, { socket: "corrupts" });
  await page.goto("/#live-test");
  await expect(page.getByRole("status").first()).toContainText("Connected to the PC.");
  await page.getByRole("button", { name: "Send a tone and play what comes back" }).click();
  await expect(page.getByText("Tone came back DIFFERENT: 5 chunks")).toBeVisible();
});
