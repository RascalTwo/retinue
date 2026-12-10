// Doing things: tap a picture or scan a barcode, then Add, Use some or Move, and Undo. The barcode reader is a
// stand-in (desktop Chromium has none); the camera is Chromium's fake one.
import { expect, test } from "@playwright/test";
import { fakeReader, fakeServer, fakeTorch, show, signIn } from "./fakes.ts";

test.beforeEach(async ({ page }) => {
  page.on("console", (m) => {
    if (m.type() === "error" && !m.text().includes("404"))
      throw new Error(`console error: ${m.text()}`);
  });
  await signIn(page);
  await fakeReader(page);
});

test("tap a picture, Use some: it asks where from, offers only less than what's in hand, and Undo takes it back", async ({
  page,
}) => {
  const { posts } = await fakeServer(page);
  await page.goto("/#all");
  await page.getByRole("link", { name: /Hawaiian Punch/u }).click();
  await expect(page.getByRole("heading", { name: "Hawaiian Punch Polar Blast" })).toBeVisible();
  await page.getByRole("button", { name: "Use some" }).click();
  await expect(page.getByRole("heading", { name: "From where?" })).toBeVisible();
  await page.getByRole("button", { name: /Bedroom Cupboard/u }).click();
  // ¾ of a bottle is left there, so "¾ left" isn't a choice.
  const choices = page.locator(".choices button");
  await expect(choices).toHaveText(["½ left", "¼ left", "Gone"]);
  await page.getByRole("button", { name: "½ left" }).click();
  await expect(page.getByRole("status")).toContainText("✓ ½ left");
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByRole("alert")).toHaveText("Undone.");
  expect(posts).toEqual([
    { path: "/api/products/19/use", body: { placeId: 10, left: "0.5" } },
    { path: "/api/undo", body: { undo: ["t1"] } },
  ]);
});

test("pieces are counted: Ate 1, Ate 2 or All gone", async ({ page }) => {
  const { posts } = await fakeServer(page);
  await page.goto("/#product=10");
  await page.getByRole("button", { name: "Use some" }).click();
  await expect(page.locator(".choices button")).toHaveText(["Ate 1", "Ate 2", "All gone"]);
  await page.getByRole("button", { name: "Ate 1" }).click();
  await expect(page.getByRole("status")).toContainText("✓ Ate 1");
  expect(posts).toEqual([{ path: "/api/products/10/use", body: { placeId: 10, pieces: 1 } }]);
});

test("scan, Add: the place is a tap, then the next scan goes straight to the same choice, with the last place first", async ({
  page,
}) => {
  const { posts } = await fakeServer(page);
  await page.goto("/");
  await page.getByRole("link", { name: "Scan" }).click();
  await expect(page.getByText("Point the camera at a barcode.")).toBeVisible();
  await show(page, "014800646948");
  await expect(page.getByRole("heading", { name: "Hawaiian Punch Polar Blast" })).toBeVisible();
  await page.getByRole("button", { name: "Add" }).click();
  await page.getByRole("button", { name: "Kitchen Cupboard" }).click();
  await expect(page.getByRole("status")).toContainText("✓ Added to Kitchen Cupboard");

  await show(page, "888109113742");
  await expect(page.getByRole("heading", { name: "Hostess Cherry Cheese Danish" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Add a pack of 6 to" })).toBeVisible(); // Add stuck
  await expect(page.locator(".choices button").first()).toHaveText("Kitchen Cupboard"); // last place first
  await expect(page.locator(".choices button").first()).toHaveClass("suggested");
  await page.locator(".choices button").first().click();
  expect(posts).toEqual([
    { path: "/api/products/19/add", body: { placeId: 11 } },
    { path: "/api/products/10/add", body: { placeId: 11 } },
  ]);

  await page.getByRole("button", { name: "‹ Done scanning" }).click();
  await expect(page.getByRole("heading", { name: "Places" })).toBeVisible();
});

test("scan, Move: from the only place it's in, to another", async ({ page }) => {
  const { posts } = await fakeServer(page);
  await page.goto("/#scan");
  await show(page, "888109113742");
  await page.getByRole("button", { name: "Move" }).click();
  await expect(page.getByRole("heading", { name: "Move from Bedroom Cupboard to" })).toBeVisible();
  await page.getByRole("button", { name: "Bedroom Freezer" }).click();
  await expect(page.getByRole("status")).toContainText("✓ Moved to Bedroom Freezer");
  expect(posts).toEqual([{ path: "/api/products/10/move", body: { from: 10, to: 5 } }]);
});

test("the flashlight turns on and off from the scanner, and a camera without one says so", async ({
  page,
}) => {
  await fakeServer(page);
  await page.goto("/#scan");
  await page.getByRole("button", { name: "🔦 Light" }).click();
  await expect(page.getByRole("alert")).toContainText("The flashlight didn't come on. Camera:");
  await expect(page.getByRole("button", { name: "🔦 Light" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );

  await fakeTorch(page);
  await page.reload();
  const light = page.getByRole("button", { name: "🔦 Light" });
  await light.click();
  await expect(light).toHaveAttribute("aria-pressed", "true");
  await light.click();
  await expect(light).toHaveAttribute("aria-pressed", "false");
  expect(await page.evaluate(() => window.torch)).toEqual([true, false]);
});

test("scan, then take a new picture with pantry's camera: the scanner's camera closes meanwhile, and the picture is sent as a JPEG and shown", async ({
  page,
}) => {
  const { pictures, pictureAuth } = await fakeServer(page);
  await page.goto("/#scan");
  await show(page, "014800646948");
  await page.getByRole("button", { name: "📷 New picture" }).click();
  const taker = page.getByRole("dialog", { name: "Take a picture" });
  await expect(page.getByLabel("Camera")).toHaveCount(1); // only the picture's camera is open
  await expect(taker.getByRole("button", { name: "🔦 Light" })).toBeVisible();
  await expect
    .poll(() => taker.getByLabel("Camera").evaluate((v: HTMLVideoElement) => v.readyState))
    .toBeGreaterThanOrEqual(2);
  await taker.getByRole("button", { name: "Take picture" }).click();
  await expect(page.locator(".act [role=alert]")).toHaveText("Picture saved.");
  await expect(taker).toHaveCount(0);
  await expect(page.getByLabel("Camera")).toHaveCount(1); // the scanner's camera is back
  expect(pictures).toEqual([{ path: "/api/products/19/picture", type: "image/jpeg", jpeg: true }]);
  await expect.poll(() => pictureAuth.length).toBeGreaterThan(1); // the new one is fetched
});
