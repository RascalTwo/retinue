// Browsing on a Pixel-sized screen: the built page against faked server answers (the door and Grocy are faked away).
import { expect, test } from "@playwright/test";
import { fakeServer, HOME, SECRET, signIn } from "./fakes.ts";

test.beforeEach(({ page }) => {
  page.on("console", (m) => {
    if (m.type() === "error") throw new Error(`console error: ${m.text()}`);
  });
});

test("the first visit asks for the secret once, refuses a wrong one, and keeps the right one", async ({
  page,
}) => {
  await fakeServer(page);
  page.removeAllListeners("console"); // the refused try logs the door's 401
  await page.goto("/");
  await page.getByLabel("Secret").fill("wrong");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("alert")).toHaveText("That secret was refused.");
  await page.getByLabel("Secret").fill(SECRET);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("link", { name: /Bedroom Cupboard/u })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("link", { name: /Bedroom Cupboard/u })).toBeVisible();
  await page.getByRole("button", { name: "Forget secret" }).click();
  await expect(page.getByLabel("Secret")).toBeVisible();
});

test("home shows each place with its count, empty ones too, then Everything", async ({ page }) => {
  await signIn(page);
  const { pictureAuth } = await fakeServer(page);
  await page.goto("/");
  await expect(page.getByRole("searchbox", { name: "Search" })).toHaveAttribute(
    "placeholder",
    "Search 4 things…",
  );
  await expect(page.getByRole("link", { name: "Bedroom Cupboard 3 things" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Kitchen Cupboard 1 thing" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Bedroom Freezer empty" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Everything · 4 things ›" })).toBeVisible();
  await expect(page.locator(".mosaic img")).toHaveCount(3); // the pictures came, fetched with the secret
  expect(pictureAuth.every((a) => a === `Bearer ${SECRET}`)).toBe(true);
});

test("a place shows its things big, with how much is left, and the phone's back goes home", async ({
  page,
}) => {
  await signIn(page);
  await fakeServer(page);
  await page.goto("/");
  await page.getByRole("link", { name: /Bedroom Cupboard/u }).click();
  await expect(page.getByRole("heading", { name: "Bedroom Cupboard" })).toBeVisible();
  const things = page.getByRole("listitem");
  await expect(things).toHaveCount(3);
  await expect(things.filter({ hasText: "Hawaiian Punch" })).toContainText("¾ left");
  await expect(things.filter({ hasText: "Danish" })).toContainText("5 left");
  await expect(things.filter({ hasText: "Fruity Pebbles" })).not.toContainText("left");
  const box = await page.locator(".thing img").first().boundingBox();
  expect(box?.width).toBeGreaterThan(150); // half the screen, not a thumbnail
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Places" })).toBeVisible();
  await page.getByRole("link", { name: /Kitchen Cupboard/u }).click();
  await expect(page.getByText("no picture yet")).toBeVisible();
  await page.getByRole("button", { name: "‹ Places" }).click();
  await expect(page.getByRole("heading", { name: "Places" })).toBeVisible();
});

test("Everything lists every thing with its place, and search finds across places", async ({
  page,
}) => {
  await signIn(page);
  await fakeServer(page);
  await page.goto("/#all");
  await expect(page.getByRole("listitem")).toHaveCount(4);
  await expect(page.getByRole("listitem").filter({ hasText: "Cotton Candy" })).toContainText(
    "tub · Kitchen Cupboard",
  );
  await page.getByRole("searchbox", { name: "Search" }).fill("PEBBLES");
  await expect(page.getByRole("heading", { name: "1 found" })).toBeVisible();
  await expect(page.getByRole("listitem")).toHaveText(/Post Fruity Pebbles/u);
  await page.getByRole("searchbox", { name: "Search" }).fill("kale");
  await expect(page.getByRole("heading", { name: "Nothing called “kale”" })).toBeVisible();
});

test("when Grocy is down it says so, and Try again loads it once it is back", async ({ page }) => {
  await signIn(page);
  let down = true;
  await fakeServer(page, () =>
    down
      ? { status: 502, body: "Grocy didn't answer." }
      : { status: 200, body: JSON.stringify(HOME) },
  );
  page.removeAllListeners("console"); // the 502 is logged
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText("Grocy didn't answer.");
  down = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("link", { name: /Bedroom Cupboard/u })).toBeVisible();
});
