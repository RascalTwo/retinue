import { expect, test, type Page } from "@playwright/test";
import { fakeLivePc, SECRET } from "./livePc.ts";
import type { Pc } from "./livePc.ts";

declare global {
  // What the tests' init scripts leave on the page to be read back.
  interface Window {
    spoken: string[];
    played: number;
    blocked: boolean;
    locks: string[];
    streams: MediaStream[];
  }
}

const said = (n: number, text: string, route = "chat", extra: Record<string, unknown> = {}) => ({
  type: "said",
  n,
  at: "0:01",
  text,
  route,
  seen: "",
  thumbs: [],
  times: {},
  ...extra,
});
// A 1x1 JPEG, so a thumbnail and a whole picture are real images.
const PIXEL =
  "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=";
const thumb = (id: string) => ({ id, small: `data:image/jpeg;base64,${PIXEL}` });
const waitFor = (pc: Pc, ready: () => boolean) =>
  expect.poll(ready, { timeout: 10_000 }).toBe(true);

async function spy(page: Page) {
  // What the page says aloud, and which audio it plays: neither can be heard here.
  await page.addInitScript(() => {
    const w = window;
    w.spoken = [];
    w.played = 0;
    speechSynthesis.speak = (u: SpeechSynthesisUtterance) => {
      w.spoken.push(u.text);
      queueMicrotask(() => {
        u.dispatchEvent(new Event("end"));
      });
    };
    HTMLMediaElement.prototype.play = function play() {
      if (this.src.startsWith("blob:")) w.played++;
      setTimeout(() => {
        this.dispatchEvent(new Event("ended")); // after the browser has begun loading it
      }, 100);
      return Promise.resolve();
    };
  });
}
const spoken = (page: Page) => page.evaluate(() => window.spoken);
const played = (page: Page) => page.evaluate(() => window.played);

async function goLive(page: Page, pc?: Pc) {
  await page.goto("/");
  await page.getByRole("button", { name: "Go live" }).click();
  await expect(page.locator(".live")).toBeVisible();
  if (pc) await expect.poll(() => pc.sockets.length).toBeGreaterThan(0); // messages to a phone with no socket yet are lost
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

test("Go live opens the full-screen Live view, and End comes back to the page", async ({
  page,
}) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  expect(pc.tickets).toEqual(["ticket-1"]);
  await expect(page.getByRole("button", { name: "Talk", exact: true })).toBeHidden(); // today's page is behind it
  // The POC's screen: an icon bar, and no status line and no hint; the type box waits for the keyboard.
  for (const name of ["Microphone is on", "Camera is on", "Type", "More", "End"])
    await expect(page.getByRole("button", { name, exact: true })).toBeVisible();
  await expect(page.getByLabel("Type instead")).toBeHidden();
  await expect(page.getByRole("alert")).toHaveCount(0); // nothing is wrong, so nothing is said
  await expect(page.getByText(/listening|talk, or show/iu)).toHaveCount(0);
  await page.getByRole("button", { name: "End" }).click();
  await expect(page.getByRole("button", { name: "Talk", exact: true })).toBeVisible();
  await expect.poll(() => pc.sockets.length).toBe(1);
});

test("it sends the microphone and the camera while open, and stops the pictures at once when the camera goes off", async ({
  page,
}) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await waitFor(pc, () => pc.ofType(1).length >= 3 && pc.ofType(2).length >= 2);
  expect(pc.ofType(1)[0]?.bytes.length).toBe(3200); // 100 ms of 16 kHz 16-bit mono
  const jpeg = pc.ofType(2)[0]?.bytes ?? Buffer.alloc(0);
  expect([jpeg[0], jpeg[1]]).toEqual([0xff, 0xd8]); // a JPEG
  expect(pc.commandsOf("camera")[0]).toEqual({ type: "camera", on: true });

  await page.getByRole("button", { name: "Camera is on" }).click();
  await expect(page.getByRole("button", { name: "Camera is off" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
  await expect.poll(() => pc.commandsOf("camera").at(-1)).toEqual({ type: "camera", on: false });
  const before = pc.ofType(2).length;
  await page.waitForTimeout(1200);
  expect(pc.ofType(2).length).toBe(before); // nothing after "off"
  await expect(page.getByLabel("Camera", { exact: true })).toBeHidden();

  // The mic can be muted: its audio stops, and the page says so.
  await page.getByRole("button", { name: "Microphone is on" }).click();
  await expect(page.getByRole("button", { name: "Microphone is off" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
  const audio = pc.ofType(1).length;
  await page.waitForTimeout(600);
  expect(pc.ofType(1).length).toBe(audio);
});

test("when the PC is busy the camera goes off by itself and says why, a calm line says voice only, a card says it was sent as said, and when the PC is free the camera comes back as it was", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const ask = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    window.streams = [];
    navigator.mediaDevices.getUserMedia = async (c) => {
      const s = await ask(c);
      window.streams.push(s);
      return s;
    };
  });
  const live = (n: number) =>
    page.evaluate(
      (k) =>
        window.streams
          .filter((s) => s.getVideoTracks().length > 0)
          .map((s) => s.getVideoTracks().every((t) => t.readyState === "live"))
          .slice(k),
      n,
    );
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await waitFor(pc, () => pc.ofType(2).length >= 2);
  expect(await live(0)).toEqual([true]);
  pc.say({ type: "status", ear: true, voice: true, busy: true });
  await expect.poll(() => live(0)).toEqual([false]); // the camera itself is released, not only hidden
  await expect(page.getByText("PC busy: voice only")).toBeVisible();
  await expect(page.getByRole("button", { name: "Camera is off: the PC is busy" })).toBeDisabled();
  await expect(page.getByLabel("Camera", { exact: true })).toBeHidden(); // the camera-off look
  await expect(page.getByRole("alert")).toHaveCount(0); // not an error
  const before = pc.ofType(2).length;
  await page.waitForTimeout(1200);
  expect(pc.ofType(2).length).toBe(before); // no more pictures
  pc.say({ type: "req", id: "b1" });
  pc.say({
    type: "requests",
    items: [
      request("b1", "add milk to the list", { kind: "change", state: "waiting", plain: true }),
    ],
  });
  await expect(page.getByRole("article", { name: "Request: add milk to the list" })).toContainText(
    "Sent as you said it: the PC was busy.",
  );
  if (process.env["SHOTS"]) await page.screenshot({ path: `${process.env["SHOTS"]}/busy.png` });

  pc.say({ type: "status", ear: true, voice: true, busy: false });
  await expect(page.getByText("PC busy: voice only")).toBeHidden();
  await expect(page.getByRole("button", { name: "Camera is on" })).toBeEnabled();
  await expect.poll(() => pc.commandsOf("camera").at(-1)).toEqual({ type: "camera", on: true }); // the PC is told, as it ignored the camera while busy
  await waitFor(pc, () => pc.ofType(2).length > before);
  expect(await live(1)).toEqual([true]); // a new camera stream
});

test("a camera the user had turned off stays off when the PC is busy and free again", async ({
  page,
}) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await page.getByRole("button", { name: "Camera is on" }).click();
  await expect.poll(() => pc.commandsOf("camera").at(-1)).toEqual({ type: "camera", on: false });
  pc.say({ type: "status", ear: true, voice: true, busy: true });
  await expect(page.getByRole("button", { name: "Camera is off: the PC is busy" })).toBeDisabled();
  pc.say({ type: "status", ear: true, voice: true, busy: false });
  await expect(page.getByRole("button", { name: "Camera is off", exact: true })).toBeEnabled();
  await expect.poll(() => pc.commandsOf("camera").at(-1)).toEqual({ type: "camera", on: false });
  await expect(page.getByLabel("Camera", { exact: true })).toBeHidden();
});

test("what the PC hears and answers appears as it goes, is spoken by Harper or by the phone, and looking closer is shown", async ({
  page,
}) => {
  await spy(page);
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  pc.say({ type: "partial", text: "what am I hold" });
  await expect(page.getByText("what am I hold")).toBeVisible();
  pc.say(
    said(1, "what am I holding?", "look", { thumbs: [thumb("p1")], seen: "a box of Cheez-It" }),
  );
  await expect(page.getByText("what am I hold", { exact: true })).toBeHidden(); // the partial words become the sentence
  await expect(page.getByText("Looks like: a box of Cheez-It")).toBeVisible();
  pc.say({ type: "deeper", n: 1, count: 8, thumbs: [thumb("p2")] });
  await expect(page.getByText("Looking closer, at 8 pictures…")).toBeVisible();
  pc.say({ type: "answer", n: 1, text: "A box of Cheez-It.", say: 1, times: {} });
  await expect(page.getByText("Looking closer, at 8 pictures…")).toBeHidden();
  await expect(page.getByText("A box of Cheez-It.")).toBeVisible();
  await expect(page.getByText("Looked closer, at 8 pictures")).toBeVisible();

  // Harper's WAV for answer 1 arrives: it is played, and the phone's voice isn't used.
  const wav = Buffer.concat([Buffer.from([1, 0, 0, 0]), Buffer.from("RIFF....WAVE")]);
  pc.sendFrame(3, wav);
  await expect.poll(() => played(page)).toBe(1);
  expect(await spoken(page)).toEqual([]);
  expect(pc.commandsOf("speaking").map((c) => c["on"])).toEqual([true, false]); // the PC is told while it speaks

  // Answer 2 has no PC voice: the phone's own says it.
  pc.say({ type: "answer", n: 2, text: "Four.", say: 2, times: {} });
  pc.say({ type: "voice", id: 2, phone: true });
  await expect.poll(() => spoken(page)).toEqual(["Four."]);

  // The PC is slow to speak answer 3, so the phone does.
  pc.say({ type: "answer", n: 3, text: "Sure.", say: 3, times: {} });
  await expect.poll(() => spoken(page), { timeout: 9000 }).toEqual(["Four.", "Sure."]);

  // They start talking: nothing waiting is said.
  pc.say({ type: "answer", n: 4, text: "Never said.", say: 4, times: {} });
  pc.say({ type: "hush" });
  pc.say({ type: "voice", id: 4, phone: true });
  await page.waitForTimeout(500);
  expect(await spoken(page)).toEqual(["Four.", "Sure."]);
});

const request = (id: string, want: string, extra: Record<string, unknown> = {}) => ({
  id,
  want,
  kind: "question",
  facts: [],
  unsure: "",
  thumbs: [],
  sent: false,
  state: "",
  answer: "",
  ...extra,
});

test("a change counts down and goes, a hard-to-undo one waits for the Send tap, and a sent one can't be taken back", async ({
  page,
}) => {
  await spy(page);
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  const shot = async (name: string) => {
    if (process.env["SHOTS"])
      await page.screenshot({ path: `${process.env["SHOTS"]}/${name}.png` });
  };
  pc.say(said(1, "add this to my bedroom cupboard", "do"));
  pc.say({ type: "req", id: "c1" });
  const add = request("c1", "Add 038000175916 to the bedroom cupboard.", {
    kind: "change",
    facts: ["038000175916"],
    looks: "a yellow and pink box with HOT CHOCO text",
    state: "waiting",
  });
  pc.say({ type: "requests", items: [add] });
  const card = page.getByRole("article", {
    name: "Request: Add 038000175916 to the bedroom cupboard.",
  });
  // An earlier message is still with the Operator: the change is held, and says so, until that answer lands. There is no countdown.
  await expect(card).toContainText("Waiting for the Operator's answer to the last one");
  await expect(card).not.toContainText("Sending in");
  // The exact code and what the camera made of the item sit on the card while it waits, so a code that belongs to another item can be caught.
  await expect(card).toContainText("038000175916");
  await expect(card).toContainText("Looks like: a yellow and pink box with HOT CHOCO text");
  await expect(card.getByRole("button", { name: /Send/u })).toHaveCount(0); // it goes by itself
  await shot("1-waiting");
  // Sent: it can't be taken back, so there is no ✕.
  pc.say({
    type: "requests",
    items: [{ ...add, sent: true, state: "sent", sent_pictures: { count: 2, private: true } }],
  });
  await expect(card).toContainText("Sent to the Operator. It can't be taken back.");
  await expect(card).toContainText("2 pictures went with it, as private files");
  await expect(card.getByRole("button", { name: /^Remove/u })).toHaveCount(0);
  await shot("2-sent-with-pictures");
  expect(await spoken(page)).toEqual([]); // nothing says it was done yet
  pc.say({
    type: "answer",
    n: 0,
    text: "Added to the bedroom cupboard.",
    say: 3,
    quiet: true,
    times: {},
  });
  pc.say({
    type: "requests",
    items: [{ ...add, sent: true, state: "done", answer: "Added to the bedroom cupboard." }],
  });
  pc.say({ type: "voice", id: 3, phone: true });
  await expect(card).toContainText("✓ Done");
  await expect(card.getByText("Added to the bedroom cupboard.")).toHaveCount(1);
  await expect.poll(() => spoken(page)).toEqual(["Added to the bedroom cupboard."]);
  await shot("3-done");

  // A hard-to-undo change waits for a tap, however long.
  pc.say({ type: "req", id: "c2" });
  pc.say({
    type: "requests",
    items: [request("c2", "Email Sam the invoice.", { kind: "change", state: "confirm" })],
  });
  const hard = page.getByRole("article", { name: "Request: Email Sam the invoice." });
  await expect(hard).toContainText("Hard to undo, so it waits for you. Nothing was sent.");
  await shot("4-confirm");
  await hard.getByRole("button", { name: "Send", exact: true }).click();
  await expect.poll(() => pc.commandsOf("send")).toEqual([{ type: "send", id: "c2" }]);
  // Held for being unsure, too old, handed over with no answer, and not delivered.
  pc.say({ type: "req", id: "c3" });
  pc.say({ type: "req", id: "c4" });
  pc.say({ type: "req", id: "c5" });
  pc.say({ type: "req", id: "c6" });
  pc.say({
    type: "requests",
    items: [
      request("c3", "Remind me to call the dentist.", { kind: "change", unsure: "Which dentist?" }),
      request("c4", "Turn the heater on.", { kind: "change", state: "stale" }),
      request("c5", "Move the paint to the garage.", {
        kind: "change",
        sent: true,
        state: "lost",
        answer:
          "The Operator didn't answer, so I can't say whether it was done. It was not sent again.",
      }),
      request("c6", "Turn off the lights.", {
        kind: "change",
        sent: true,
        state: "failed",
        answer: "The Operator couldn't be reached.",
      }),
    ],
  });
  const unsure = page.getByRole("article", { name: "Request: Remind me to call the dentist." });
  await expect(unsure).toContainText("Which dentist?");
  await unsure.getByRole("button", { name: "Send anyway" }).click();
  const stale = page.getByRole("article", { name: "Request: Turn the heater on." });
  await expect(stale).toContainText("Said more than 10 minutes ago, so it wasn't sent.");
  await stale.getByRole("button", { name: "Send anyway" }).click();
  const lost = page.getByRole("article", { name: "Request: Move the paint to the garage." });
  await expect(lost).toContainText("can't say whether it was done");
  await expect(lost.getByRole("button", { name: /Send|Try again/u })).toHaveCount(0); // it may have been done: no second go from here
  const failed = page.getByRole("article", { name: "Request: Turn off the lights." });
  await failed.getByRole("button", { name: "Try again" }).click();
  await shot("5-held-lost-failed");
  await expect
    .poll(() => pc.commandsOf("send").map((c) => c["id"]))
    .toEqual(["c2", "c3", "c4", "c6"]);
  // A waiting card can be cancelled with its ✕.
  pc.say({ type: "req", id: "c7" });
  pc.say({
    type: "requests",
    items: [request("c7", "Remind me to buy milk.", { kind: "change", state: "waiting" })],
  });
  await page
    .getByRole("article", { name: "Request: Remind me to buy milk." })
    .getByRole("button", { name: /^Remove/u })
    .click();
  await expect.poll(() => pc.commandsOf("remove")).toEqual([{ type: "remove", id: "c7" }]);
});

test("Keep pictures is off until switched on, is told to the PC on every connect, and is remembered on the phone", async ({
  page,
}) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await expect.poll(() => pc.commandsOf("keeppics")).toEqual([{ type: "keeppics", on: false }]);
  await page.getByRole("button", { name: "More" }).click();
  const keep = page.getByRole("switch", { name: "Keep pictures" });
  await expect(keep).not.toBeChecked();
  await expect(page.getByText("private files, deleted when the Operator is done")).toBeVisible();
  if (process.env["SHOTS"])
    await page.screenshot({ path: `${process.env["SHOTS"]}/6-menu-keep-off.png` });
  await keep.check();
  await expect.poll(() => pc.commandsOf("keeppics").at(-1)).toEqual({ type: "keeppics", on: true });
  if (process.env["SHOTS"])
    await page.screenshot({ path: `${process.env["SHOTS"]}/7-menu-keep-on.png` });
  // The phone remembers it: a new visit tells the PC before anything else.
  await page.reload(); // the address still says #live
  await expect.poll(() => pc.sockets.length).toBeGreaterThan(1);
  await expect.poll(() => pc.commandsOf("keeppics").at(-1)).toEqual({ type: "keeppics", on: true });
  await page.getByRole("button", { name: "More" }).click();
  await expect(page.getByRole("switch", { name: "Keep pictures" })).toBeChecked();
  await page.getByRole("switch", { name: "Keep pictures" }).uncheck();
  await expect
    .poll(() => pc.commandsOf("keeppics").at(-1))
    .toEqual({ type: "keeppics", on: false });
});

test("a question goes to the Operator: the card says it was asked, then holds the answer, which Harper says", async ({
  page,
}) => {
  await spy(page);
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  const want = "How many Cheez-It Extra Toasty do I have left?";
  pc.say(said(1, "how many of these do I have left?", "do", { thumbs: [thumb("p1")] }));
  pc.say({ type: "req", id: "q1" });
  pc.say({
    type: "requests",
    items: [
      request("q1", want, {
        facts: ["884912379276"],
        thumbs: [thumb("p1")],
        sent: true,
        state: "sent",
      }),
    ],
  });
  const card = page.getByRole("article", { name: `Request: ${want}` });
  await expect(card).toContainText("Asked the Operator…");
  await expect(card).toContainText("884912379276");
  await expect(card.getByRole("button", { name: /^Remove/u })).toHaveCount(0); // it can't be taken back
  // The answer: spoken (no bubble) and on the card.
  pc.say({ type: "answer", n: 0, text: "You have two boxes.", say: 7, quiet: true, times: {} });
  pc.say({
    type: "requests",
    items: [
      request("q1", want, {
        facts: ["884912379276"],
        thumbs: [thumb("p1")],
        sent: true,
        state: "done",
        answer: "You have two boxes.",
      }),
    ],
  });
  pc.say({ type: "voice", id: 7, phone: true });
  await expect.poll(() => spoken(page)).toEqual(["You have two boxes."]);
  await expect(card).toContainText("✓ Answered");
  await expect(card.getByText("You have two boxes.")).toHaveCount(1); // on the card, not also in a bubble
  await expect(page.locator(".live-it")).toHaveCount(0);

  // One that couldn't be sent says so and can be tried again; one the list-maker wasn't sure of waits for Send anyway.
  pc.say({ type: "req", id: "q2" });
  pc.say({ type: "req", id: "q3" });
  pc.say({ type: "req", id: "q4" });
  pc.say({
    type: "requests",
    items: [
      request("q2", "Is it ready?", {
        sent: true,
        state: "failed",
        answer: "The Operator couldn't be reached.",
      }),
      request("q3", "Is the other one ready?", { unsure: "Which one?" }),
      request("q4", "What is in the cupboard?", { state: "stale" }),
    ],
  });
  const failed = page.getByRole("article", { name: "Request: Is it ready?" });
  await expect(failed).toContainText("The Operator couldn't be reached.");
  await failed.getByRole("button", { name: "Try again" }).click();
  const unsure = page.getByRole("article", { name: "Request: Is the other one ready?" });
  await expect(unsure).toContainText("Which one?");
  await unsure.getByRole("button", { name: "Send anyway" }).click();
  const stale = page.getByRole("article", { name: "Request: What is in the cupboard?" });
  await expect(stale).toContainText("Asked more than 10 minutes ago, so it wasn't sent.");
  await expect(stale).not.toContainText("Sending");
  await stale.getByRole("button", { name: "Send anyway" }).click();
  await expect
    .poll(() => pc.commandsOf("send"))
    .toEqual([
      { type: "send", id: "q2" },
      { type: "send", id: "q3" },
      { type: "send", id: "q4" },
    ]);
});

test("a sentence's pictures open full screen, and the whole picture is asked for over the socket", async ({
  page,
}) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  pc.say(said(1, "what is this?", "look", { thumbs: [thumb("p1"), thumb("p2")] }));
  await page.getByRole("button", { name: /View picture 2 of 2/u }).click();
  const viewer = page.getByRole("dialog", { name: "Picture" });
  await expect(viewer.getByRole("img")).toHaveAttribute("src", /^data:image\/jpeg/u); // the small one at once
  await expect(viewer).not.toContainText("small copy");
  await expect.poll(() => pc.commandsOf("pic")).toEqual([{ type: "pic", id: "p2" }]);
  pc.sendFrame(
    4,
    Buffer.concat([Buffer.from([2]), Buffer.from("p2"), Buffer.from(PIXEL, "base64")]),
  );
  await expect(viewer.getByRole("img")).toHaveAttribute("src", /^blob:/u); // swapped for the whole one
  await viewer.getByRole("button", { name: "Close" }).click();
  await expect(viewer).toBeHidden();
});

test("a dropped socket is dialled again with a new ticket, and the conversation comes back", async ({
  page,
}) => {
  await spy(page);
  const pc = await fakeLivePc(page, {
    history: {
      type: "history",
      log: [
        said(1, "remind me to call the dentist"),
        { type: "answer", n: 1, text: "Noted.", say: 1 },
      ],
      items: [],
    },
  });
  await goLive(page, pc);
  await expect(page.getByText("remind me to call the dentist")).toBeVisible();
  await pc.sockets[0]?.close({ code: 1006, reason: "" });
  await expect(page.getByText("Reconnecting…")).toBeVisible();
  await expect.poll(() => pc.tickets.length, { timeout: 10_000 }).toBe(2);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByText("remind me to call the dentist")).toHaveCount(1); // replayed, not doubled
  expect(await spoken(page)).toEqual([]); // history isn't read out again
});

test("a session pushed out by a newer one stays closed, and says why", async ({ page }) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await pc.sockets[0]?.close({ code: 4001, reason: "replaced by a newer session" });
  await expect(page.getByText("Closed: replaced by a newer live session.")).toBeVisible();
  await page.waitForTimeout(1500);
  expect(pc.tickets).toHaveLength(1);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(pc.tickets).toHaveLength(2);
});

test("a refused secret and a PC that is off are said plainly", async ({ page }) => {
  await fakeLivePc(page, { ticket: "wrong secret" });
  await goLive(page);
  await expect(page.getByText("The secret was refused.")).toBeVisible();
});

test("typing sends words as a sentence, and Start over, in the More menu, asks first", async ({
  page,
}) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await page.getByRole("button", { name: "Type", exact: true }).click();
  await page.getByLabel("Type instead").fill("what's two plus two");
  await page.getByRole("button", { name: "Send" }).click();
  await expect
    .poll(() => pc.commandsOf("typed"))
    .toEqual([{ type: "typed", text: "what's two plus two" }]);

  await expect(page.getByRole("button", { name: "Start over", exact: true })).toBeHidden(); // behind the menu
  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "Start over", exact: true }).click();
  const sheet = page.getByRole("dialog", { name: "Start over?" });
  await expect(sheet.getByRole("button", { name: "Keep talking" })).toBeFocused(); // the safe choice
  await sheet.getByRole("button", { name: "Keep talking" }).click();
  expect(pc.commandsOf("fresh")).toEqual([]);
  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "Start over", exact: true }).click();
  await sheet.getByRole("button", { name: "Start over" }).click();
  await expect.poll(() => pc.commandsOf("fresh")).toEqual([{ type: "fresh" }]);
  pc.say({ type: "history", log: [], items: [] });
  await expect(page.locator(".live-me")).toHaveCount(0);
});

test("a blocked microphone stops Live with a clear reason, and Try again asks again", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const ask = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    window.blocked = true;
    navigator.mediaDevices.getUserMedia = (c) =>
      c?.audio && window.blocked
        ? Promise.reject(new DOMException("denied", "NotAllowedError"))
        : ask(c);
  });
  await fakeLivePc(page);
  await goLive(page);
  await expect(page.getByRole("alert")).toContainText(
    "The microphone is blocked. Allow it for this site",
  );
  await page.evaluate(() => {
    window.blocked = false;
  });
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("button", { name: "Microphone is on" })).toBeVisible();
});

test("a blocked camera leaves voice only, says so, and the PC is told the camera is off", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const ask = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = (c) =>
      c?.video ? Promise.reject(new DOMException("denied", "NotAllowedError")) : ask(c);
  });
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await expect(page.getByText("The camera is blocked.")).toContainText("Voice only.");
  await expect(page.getByRole("button", { name: "Camera is off" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
  await expect.poll(() => pc.commandsOf("camera").at(-1)).toEqual({ type: "camera", on: false });
  expect(pc.ofType(2)).toHaveLength(0);
  await waitFor(pc, () => pc.ofType(1).length >= 2); // the microphone still goes
});

test("the screen is kept awake while Live is open", async ({ page }) => {
  await page.addInitScript(() => {
    const w = window;
    w.locks = [];
    Object.defineProperty(navigator, "wakeLock", {
      value: {
        request: (kind: string) => {
          w.locks.push(`request ${kind}`);
          return Promise.resolve({
            release: () => {
              w.locks.push("release");
              return Promise.resolve();
            },
          });
        },
      },
    });
  });
  await fakeLivePc(page);
  await goLive(page);
  await expect.poll(() => page.evaluate(() => window.locks)).toEqual(["request screen"]);
  await page.getByRole("button", { name: "End" }).click();
  await expect.poll(() => page.evaluate(() => window.locks)).toEqual(["request screen", "release"]);
});

test("tapping the camera opens it full screen, and Close comes back", async ({ page }) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  await page.getByRole("button", { name: "View the camera full screen" }).click();
  const viewer = page.getByRole("dialog", { name: "Picture" });
  await expect(viewer.getByLabel("Camera, full screen")).toBeVisible();
  await viewer.getByRole("button", { name: "Close" }).click();
  await expect(viewer).toBeHidden();
});

test("nothing is said about the ear unless it isn't ready", async ({ page }) => {
  const pc = await fakeLivePc(page);
  await goLive(page, pc);
  pc.say({ type: "status", ear: false, voice: true });
  await expect(page.getByRole("alert")).toHaveText("The PC's ear isn't ready yet.");
  pc.say({ type: "status", ear: true, voice: true });
  await expect(page.getByRole("alert")).toHaveCount(0);
});

// A talk long enough to scroll: 30 sentences, each answered.
const longTalk = () => ({
  type: "history",
  log: Array.from({ length: 30 }, (_, i) => [
    said(2 * i + 1, `line number ${i} of the talk, long enough to wrap onto a second line`),
    { type: "answer", n: 2 * i + 1, text: `Answer number ${i}.` },
  ]).flat(),
  items: [],
});
// The camera's size decides where lines wrap, so a talk is measured once it is showing.
const cameraShowing = (page: Page) =>
  page.waitForFunction(() => {
    const v = document.querySelector("video");
    return !!v && v.videoWidth > 0 && v.clientWidth > 0;
  });
const place = (page: Page) =>
  page.getByRole("region", { name: "Conversation" }).evaluate((e) => ({
    top: e.scrollTop,
    left: e.scrollHeight - e.clientHeight - e.scrollTop,
  }));

test("scrolled up, the reader stays put while words and lines keep arriving, and the newest line is followed again at the bottom", async ({
  page,
}) => {
  const pc = await fakeLivePc(page, { history: longTalk() });
  await goLive(page, pc);
  await cameraShowing(page);
  await expect.poll(async () => (await place(page)).left).toBeLessThan(2); // at the newest line
  pc.say(said(100, "a new line while at the bottom"));
  await expect(page.getByText("a new line while at the bottom")).toBeInViewport(); // followed

  const chat = page.getByRole("region", { name: "Conversation" });
  await chat.evaluate((e) => {
    e.scrollTop -= 60; // a short way up: the old rule pulled this back down
  });
  await page.waitForTimeout(100);
  const held = (await place(page)).top;
  for (let i = 0; i < 12; i++) {
    pc.say({ type: "partial", text: `still talking, ${"word ".repeat(i + 1)}` });
    if (i % 3 === 0) pc.say(said(101 + i, `new line ${i} while reading`));
    await page.waitForTimeout(60);
  }
  await page.waitForTimeout(300);
  const after = await place(page);
  expect(Math.abs(after.top - held)).toBeLessThan(1.5); // not moved, not even slightly
  expect(after.left).toBeGreaterThan(50); // and still reading above the newest

  await chat.evaluate((e) => {
    e.scrollTop = e.scrollHeight;
  }); // back at the bottom: following starts again
  pc.say(said(200, "the line after coming back"));
  await expect(page.getByText("the line after coming back")).toBeInViewport();
});

test("a slow touch drag up is not pulled back, whatever arrives under the finger", async ({
  page,
}) => {
  const pc = await fakeLivePc(page, { history: longTalk() });
  await goLive(page, pc);
  await cameraShowing(page);
  await expect.poll(async () => (await place(page)).left).toBeLessThan(2);
  const touch = await page.context().newCDPSession(page);
  const at = (type: "touchStart" | "touchMove" | "touchEnd", y: number) =>
    touch.send("Input.dispatchTouchEvent", {
      type,
      touchPoints: type === "touchEnd" ? [] : [{ x: 150, y }],
    });
  await page.waitForTimeout(400); // the lines have settled
  const start = (await place(page)).top;
  await at("touchStart", 300);
  let last = start;
  let peak = start;
  let scrolling = false; // a finger moves a few pixels before the page does, and a new line then is rightly followed
  for (let step = 1; step <= 70; step++) {
    await at("touchMove", 300 + step * 2); // two pixels at a time: a finger moving slowly
    pc.say({ type: "partial", text: `words ${"x ".repeat(step % 9)}` });
    if (step % 14 === 0) pc.say(said(300 + step, `arriving while dragging ${step}`));
    await page.waitForTimeout(25);
    const { top } = await place(page);
    peak = Math.max(peak, top);
    scrolling ||= top < peak - 1;
    if (scrolling) expect(top, `step ${step}`).toBeLessThanOrEqual(last + 0.5); // never pulled back down
    last = top;
  }
  await at("touchEnd", 440);
  await page.waitForTimeout(500);
  expect(scrolling).toBe(true);
  expect((await place(page)).top).toBeLessThan(peak - 60); // it did scroll up, by the finger
});
