import { readFileSync } from "node:fs";
import { expect, test, type Page, type Route } from "@playwright/test";

const SECRET = "right-secret";

type Trouble = "lost" | "stuck" | "full";

// Takes a piece of a file the way switchboard does, or fails it the way the world does.
async function takePiece(route: Route, uploads: Map<string, Buffer>, trouble?: Trouble) {
  if (trouble === "stuck") return;
  if (trouble === "lost") {
    await route.abort("internetdisconnected");
    return;
  }
  if (trouble === "full") {
    await route.fulfill({ status: 507, body: "The PC's drive is nearly full, not sent" });
    return;
  }
  const req = route.request();
  const id = req.headers()["x-media-id"] ?? "";
  const has = uploads.get(id) ?? Buffer.alloc(0);
  if (Number(req.headers()["x-media-offset"]) === has.length)
    uploads.set(id, Buffer.concat([has, req.postDataBuffer() ?? Buffer.alloc(0)]));
  await route.fulfill({ json: { have: uploads.get(id)?.length ?? 0 } });
}

// A fake switchboard behind the door: the routes concierge forwards, answering like the real one.
async function fakeSwitchboard(
  page: Page,
  opts: {
    mac?: "awake" | "asleep";
    slowAudio?: boolean;
    media?: (piece: number) => Trouble | undefined;
    voice?: string;
  } = {},
) {
  const sent: unknown[] = [];
  const uploads = new Map<string, Buffer>(); // what switchboard has of each file
  let pieces = 0;
  let polls = 0;
  await page.route("**/*", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    if (req.headers()["authorization"] !== `Bearer ${SECRET}`)
      return route.fulfill({ status: 401, body: "Refused" });
    const path = new URL(req.url()).pathname;
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    switch (path) {
      case "/status":
        return json({ pc: "up", mac: opts.mac ?? "awake" });
      case "/audio":
        if (opts.slowAudio)
          await new Promise((r) => {
            setTimeout(r, 2500);
          });
        return route.fulfill({ status: 200, body: "what's the weather tomorrow" });
      case "/media":
        return takePiece(route, uploads, opts.media?.(++pieces));
      case "/media/remove":
        uploads.delete(req.headers()["x-media-id"] ?? "");
        return route.fulfill({ status: 200, body: "Removed" });
      case "/voice":
        sent.push(req.postDataJSON());
        polls = 0;
        return route.fulfill({ status: 200, body: opts.voice ?? "Sent to Operator" });
      case "/latest":
        // The answer turns up on the second poll while the page waits.
        return json(
          req.postData() === "waiting" && ++polls >= 2
            ? { from: "Operator", text: "Sunny, 12 degrees.", pane: "w:3" }
            : {},
        );
      case "/sessions":
        return json([
          {
            pane: "w:1",
            name: "Steno speakers",
            info: "idle · 80k",
            machine: "PC",
            asleep: false,
            status: "idle",
          },
          {
            pane: "mac:w1Y:pQ",
            name: "Timeline legend",
            info: "Mac asleep",
            machine: "Mac",
            asleep: true,
            status: "asleep",
          },
        ]);
      case "/chat":
        return json({
          from: "Steno speakers",
          text: "You: run the bakeoff\n\nClaude: Done.",
          pane: "w:1",
        });
      case "/history":
        return json([
          {
            at: "2026-11-15T09:00:00-0600",
            text: "what's the weather tomorrow",
            sent: true,
            to: "operator",
          },
          { at: "2026-11-15T08:59:00-0600", text: "never mind", sent: false },
          { at: "2026-11-15T08:58:00-0600", text: "read this", sent: true, private: 2 },
          {
            at: "2026-11-15T08:57:00-0600",
            text: "my passport",
            sent: true,
            private: 1,
            deleted: "2026-11-15T10:52:00-0600",
          },
        ]);
      default:
        return route.fulfill({ status: 404 });
    }
  });
  return { sent, uploads };
}

const PHOTO = {
  name: "peas.png",
  mimeType: "image/png",
  buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
    "base64",
  ),
};
const CLIP = {
  name: "clip.webm",
  mimeType: "video/webm",
  buffer: readFileSync(new URL("clip.webm", import.meta.url)),
};
const BIG = { name: "freezer.png", mimeType: "image/png", buffer: Buffer.alloc(9_000_000, 7) };

async function attach(page: Page, choice: string, files: (typeof PHOTO)[]) {
  await page.getByRole("button", { name: "Attach" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByText(choice).click();
  const c = await chooser;
  await c.setFiles(files);
  return c;
}

test.beforeEach(({ page }, info) => {
  // The wrong-secret step's 401 is the one error the browser is meant to log.
  // So are a lost signal and a full drive.
  const expected = info.title.includes("wrong")
    ? /status of 401/u
    : info.title.includes("signal")
      ? /ERR_INTERNET_DISCONNECTED/u
      : info.title.includes("full")
        ? /status of 507/u
        : null;
  page.on("console", (m) => {
    if (m.type() === "error" && !expected?.test(m.text()))
      throw new Error(`console error: ${m.text()}`);
  });
  page.on("pageerror", (e) => {
    throw e;
  });
});

test("asks for the secret once, refusing a wrong one", async ({ page }) => {
  await fakeSwitchboard(page);
  await page.goto("/");
  await page.getByLabel("Secret").fill("wrong");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("alert")).toHaveText("That secret was refused.");
  await page.getByLabel("Secret").fill(SECRET);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("PC and Mac up")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("button", { name: "Talk" })).toBeVisible(); // kept, not asked again
});

test.describe("signed in", () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript((s) => localStorage.setItem("concierge-secret", s), SECRET);
  });

  test("talk, review, send, and read the answer", async ({ page }) => {
    const { sent } = await fakeSwitchboard(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Operator" }).click();
    await page.getByRole("button", { name: "Talk" }).click();
    await expect(page.getByText("Listening… tap Stop when done.")).toBeVisible();
    await page.waitForTimeout(600); // some fake-microphone audio
    await page.getByRole("button", { name: "Stop" }).click();
    await expect(page.getByText("what's the weather tomorrow")).toBeVisible();
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByRole("region", { name: "Answer" })).toContainText("Sunny, 12 degrees.", {
      timeout: 10_000,
    });
    expect(sent).toEqual([{ text: "what's the weather tomorrow", to: "operator" }]);
    await expect(page.getByText("To: Operator")).toBeVisible(); // the next message replies to the answer's session
  });

  test("the transcribing countdown counts down", async ({ page }) => {
    await fakeSwitchboard(page, { slowAudio: true });
    await page.goto("/");
    await page.getByRole("button", { name: "Talk" }).click();
    await page.waitForTimeout(600);
    await page.getByRole("button", { name: "Stop" }).click();
    await expect(page.getByText("Transcribing, about 5 s…")).toBeVisible();
    await expect(page.getByText("Transcribing, about 4 s…")).toBeVisible({ timeout: 1500 });
  });

  test("fast mode sends what it heard without asking", async ({ page }) => {
    const { sent } = await fakeSwitchboard(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Fast" }).click();
    await page.waitForTimeout(600);
    await page.getByRole("button", { name: "Send now" }).click();
    await expect(page.getByRole("region", { name: "Answer" })).toContainText("Sunny", {
      timeout: 10_000,
    });
    expect(sent).toEqual([{ text: "what's the weather tomorrow" }]);
  });

  test("sessions from both machines, a sleeping Mac's greyed out, and history marks what wasn't sent", async ({
    page,
  }) => {
    await fakeSwitchboard(page, { mac: "asleep" });
    await page.goto("/");
    await expect(page.getByText("Mac asleep: its sessions can't be reached")).toBeVisible();
    await page.getByText("Sessions", { exact: true }).click();
    await expect(page.getByRole("button", { name: /Timeline legend/u })).toBeDisabled();
    await page.getByRole("button", { name: /Steno speakers/u }).click();
    await expect(page.getByRole("region", { name: "Answer" })).toContainText("Claude: Done.");
    await expect(page.getByText("To: Steno speakers")).toBeVisible();
    await page.getByText("History", { exact: true }).click();
    await expect(page.getByRole("listitem").filter({ hasText: "never mind" })).toContainText(
      "not sent",
    );
    await expect(page.getByRole("listitem").filter({ hasText: "weather" })).toContainText(
      "sent to operator",
    );
  });
});

test.describe("typing, photos and videos", () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript((s) => localStorage.setItem("concierge-secret", s), SECRET);
  });

  test("type instead of talking, with nothing attached", async ({ page }) => {
    // GIVEN a page with nothing typed
    const { sent } = await fakeSwitchboard(page);
    await page.goto("/");
    await expect(page.getByRole("button", { name: "Send", exact: true })).toBeDisabled();
    // WHEN you type and send
    await page.getByLabel("Message").fill("how many peas are left");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    // THEN it's sent as typed, the box empties, and the answer comes back
    await expect(page.getByRole("region", { name: "Answer" })).toContainText("Sunny", {
      timeout: 10_000,
    });
    expect(sent).toEqual([{ text: "how many peas are left", typed: true }]);
    await expect(page.getByLabel("Message")).toHaveValue("");
  });

  test("a message that isn't sent stays in the box, spoken or typed, with its files", async ({
    page,
  }) => {
    // GIVEN a Mac that's asleep, AND a photo
    await fakeSwitchboard(page, { voice: "Mac asleep, not sent" });
    await page.goto("/");
    await attach(page, "Choose from gallery", [PHOTO]);
    // WHEN you say something and send
    await page.getByRole("button", { name: "Talk" }).click();
    await page.waitForTimeout(600);
    await page.getByRole("button", { name: "Stop" }).click();
    await page.getByRole("button", { name: "Send" }).click();
    // THEN you're told, AND the words and the photo are still there
    await expect(page.getByText("Mac asleep, not sent")).toBeVisible();
    await expect(page.getByLabel("Message")).toHaveValue("what's the weather tomorrow");
    await expect(page.getByRole("img", { name: "peas.png" })).toBeVisible();
  });

  test("several files in one message, one removed first, sent with what you said", async ({
    page,
  }) => {
    // GIVEN three files attached, from the gallery and the camera
    const { sent, uploads } = await fakeSwitchboard(page);
    await page.goto("/");
    const gallery = await attach(page, "Choose from gallery", [PHOTO, BIG]);
    expect(gallery.isMultiple()).toBe(true);
    await attach(page, "Take a photo", [{ ...PHOTO, name: "oops.png" }]);
    await expect(page.getByRole("listitem").filter({ hasText: "Ready" })).toHaveCount(3);
    // WHEN you remove one
    await page.getByRole("button", { name: "Remove oops.png" }).click();
    // THEN it's gone from the page and from switchboard
    await expect(page.getByRole("button", { name: "Remove oops.png" })).toBeHidden();
    await expect.poll(() => uploads.size).toBe(2);
    // WHEN you talk and send
    await page.getByRole("button", { name: "Talk" }).click();
    await page.waitForTimeout(600);
    await page.getByRole("button", { name: "Stop" }).click();
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByRole("region", { name: "Answer" })).toContainText("Sunny", {
      timeout: 10_000,
    });
    // THEN the words go with both files, whole, AND nothing is left attached
    const [first, second] = uploads;
    expect(sent).toEqual([
      {
        text: "what's the weather tomorrow",
        media: [
          { id: first?.[0], size: PHOTO.buffer.length, name: "peas.png" },
          { id: second?.[0], size: BIG.buffer.length, name: "freezer.png" },
        ],
      },
    ]);
    expect(second?.[1].equals(BIG.buffer)).toBe(true);
    await expect(page.getByRole("list", { name: "Attached" })).toBeHidden();
  });

  test("files alone are a message", async ({ page }) => {
    const { sent } = await fakeSwitchboard(page);
    await page.goto("/");
    await attach(page, "Record a video", [PHOTO]);
    await page.getByRole("button", { name: "Send with 1 file" }).click();
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0]).toMatchObject({ text: "", typed: true, media: [{ name: "peas.png" }] });
  });

  test("a lost signal: it carries on by itself from where it was, then sends", async ({ page }) => {
    // GIVEN a signal that drops on the second piece, twice
    const { sent, uploads } = await fakeSwitchboard(page, {
      media: (piece) => (piece === 2 || piece === 3 ? "lost" : undefined),
    });
    await page.goto("/");
    await attach(page, "Choose from gallery", [BIG]);
    // WHEN you press Send while it's still going up
    await page.getByRole("button", { name: "Send with 1 file" }).click();
    await expect(page.getByText("No signal…")).toBeVisible();
    expect(sent).toHaveLength(0);
    // THEN it finishes and sends, whole
    await expect.poll(() => sent.length, { timeout: 15_000 }).toBe(1);
    expect([...uploads.values()][0]?.equals(BIG.buffer)).toBe(true);
  });

  test("changing your mind while it uploads", async ({ page }) => {
    // GIVEN an upload that's stuck, AND Send pressed
    const { sent } = await fakeSwitchboard(page, { media: () => "stuck" });
    await page.goto("/");
    await attach(page, "Choose from gallery", [PHOTO]);
    await page.getByLabel("Message").fill("not yet");
    await page.getByRole("button", { name: "Send with 1 file" }).click();
    // WHEN you stop it, AND remove the file
    await page.getByRole("button", { name: "Wait, don't send" }).click();
    await page.getByRole("button", { name: "Remove peas.png" }).click();
    // THEN nothing was sent, AND your words are still there to send
    await expect(page.getByLabel("Message")).toHaveValue("not yet");
    await page.waitForTimeout(500);
    expect(sent).toHaveLength(0);
    await expect(page.getByRole("button", { name: "Send", exact: true })).toBeEnabled();
  });

  test("a full drive is said on the file, and holds the message back", async ({ page }) => {
    const { sent } = await fakeSwitchboard(page, { media: () => "full" });
    await page.goto("/");
    await attach(page, "Choose from gallery", [PHOTO]);
    await expect(page.getByText("The PC's drive is nearly full")).toBeVisible();
    await page.getByRole("button", { name: "Send with 1 file" }).click();
    await expect(page.getByText("A file didn't upload. Remove it, then send.")).toBeVisible();
    expect(sent).toHaveLength(0);
  });

  test("the attach sheet closes without picking anything", async ({ page }) => {
    await fakeSwitchboard(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Attach" }).click();
    await expect(page.getByRole("dialog", { name: "Attach" })).toBeVisible();
    await page.getByRole("button", { name: "Close" }).click();
    await expect(page.getByRole("dialog", { name: "Attach" })).toBeHidden();
  });
  test("tap a thumbnail to see it full screen", async ({ page }) => {
    // GIVEN a photo attached
    const { sent } = await fakeSwitchboard(page);
    await page.goto("/");
    await attach(page, "Choose from gallery", [PHOTO]);
    // WHEN you tap it
    await page.getByRole("button", { name: "View peas.png" }).click();
    // THEN it fills the screen
    const viewer = page.getByRole("dialog", { name: "peas.png" });
    await expect(viewer.getByRole("img", { name: "peas.png" })).toBeVisible();
    const box = await viewer.boundingBox();
    expect([box?.width, box?.height]).toEqual([
      page.viewportSize()?.width,
      page.viewportSize()?.height,
    ]);
    // WHEN you close it, THEN it's still attached, AND nothing was sent
    await viewer.getByRole("button", { name: "Close" }).click();
    await expect(viewer).toBeHidden();
    await expect(page.getByRole("button", { name: "Remove peas.png" })).toBeVisible();
    expect(sent).toHaveLength(0);
  });

  test("a video plays full screen with its sound and controls", async ({ page }) => {
    await fakeSwitchboard(page);
    await page.goto("/");
    await attach(page, "Choose from gallery", [CLIP]);
    await page.getByRole("button", { name: "View clip.webm" }).click();
    const video = page.getByRole("dialog", { name: "clip.webm" }).getByLabel("clip.webm");
    await expect(video).toHaveJSProperty("controls", true);
    await expect(video).toHaveJSProperty("muted", false);
    await expect(video).toHaveJSProperty("paused", false);
    // WHEN it's closed, THEN it stops
    await page.getByRole("button", { name: "Close" }).click();
    await expect(page.getByRole("dialog", { name: "clip.webm" })).toBeHidden();
    await expect(video).toHaveCount(0);
  });
});

test.describe("private files", () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript((s) => localStorage.setItem("concierge-secret", s), SECRET);
  });

  test("a private file is marked, and can be unmarked, on its thumbnail or full screen", async ({
    page,
  }) => {
    // GIVEN three files attached
    const { sent } = await fakeSwitchboard(page);
    await page.goto("/");
    await attach(page, "Choose from gallery", [
      PHOTO,
      { ...PHOTO, name: "card.png" },
      { ...PHOTO, name: "cat.png" },
    ]);
    // WHEN you lock one on its thumbnail, AND another full screen, AND change your mind about the first
    await page.getByRole("button", { name: "Private: peas.png" }).click();
    await expect(page.getByRole("button", { name: "Private: peas.png" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(page.getByRole("listitem").filter({ hasText: "Private · Ready" })).toHaveCount(1);
    await page.getByRole("button", { name: "View card.png" }).click();
    await page.getByRole("button", { name: "Make private" }).click();
    await expect(page.getByRole("button", { name: "Private: deleted after use" })).toBeVisible();
    await page.getByRole("button", { name: "Close" }).click();
    await page.getByRole("button", { name: "Private: peas.png" }).click();
    await page.getByRole("button", { name: "Send with 3 files" }).click();
    // THEN only the one still locked goes as private
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0]).toMatchObject({
      media: [{ name: "peas.png" }, { name: "card.png", private: true }, { name: "cat.png" }],
    });
    expect(JSON.stringify(sent[0]).match(/private/gu)).toHaveLength(1);
  });

  test("a private file for a session that may not have it stays, with why", async ({ page }) => {
    await fakeSwitchboard(page, { voice: "Private: Operator or New chat only, not sent" });
    await page.goto("/");
    await attach(page, "Choose from gallery", [PHOTO]);
    await page.getByRole("button", { name: "Private: peas.png" }).click();
    await page.getByRole("button", { name: "Send with 1 file" }).click();
    await expect(page.getByText("Private: Operator or New chat only, not sent")).toBeVisible();
    await expect(page.getByRole("button", { name: "Private: peas.png" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  test("History says what was private and when it was deleted", async ({ page }) => {
    await fakeSwitchboard(page);
    await page.goto("/");
    await page.getByText("History", { exact: true }).click();
    await expect(page.getByRole("listitem").filter({ hasText: "read this" })).toContainText(
      "2 private files not deleted yet",
    );
    await expect(page.getByRole("listitem").filter({ hasText: "my passport" })).toContainText(
      "private file deleted 11-15 10:52",
    );
    await expect(page.getByRole("listitem").filter({ hasText: "never mind" })).not.toContainText(
      "private",
    );
  });
});
