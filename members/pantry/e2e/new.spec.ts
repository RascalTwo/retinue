// A barcode Grocy doesn't know: the card fills itself in, the person checks it, and one tap makes it and adds one.
import { expect, test } from "@playwright/test";
import { fakeReader, fakeServer, show, signIn } from "./fakes.ts";

test.beforeEach(async ({ page }) => {
  page.on("console", (m) => {
    if (m.type() === "error" && !/\b(?:404|502)\b/u.test(m.text()))
      throw new Error(`console error: ${m.text()}`);
  });
  await signIn(page);
  await fakeReader(page);
});

test("scan a new thing: it fills itself in, the place it suggests is first, and one tap makes it and adds it, with Undo", async ({
  page,
}) => {
  const { posts } = await fakeServer(page);
  await page.goto("/#scan");
  await show(page, "041196010923");
  await expect(page.getByLabel("Name")).toHaveValue("Progresso Chicken Noodle Soup");
  await expect(page.getByLabel("Size")).toHaveValue("19 oz");
  await expect(page.getByText("From OpenFoodFacts. Change anything that's off.")).toBeVisible();
  await expect(page.getByText("Looks like a cupboard thing")).toBeVisible();
  await expect(page.locator(".new .photo img")).toBeVisible(); // the picture it will get
  await expect(page.locator(".choices button").first()).toHaveText("Kitchen Cupboard");

  // A box of 4 cans: count them.
  await page.getByLabel("Size").fill("4 ct");
  for (let i = 0; i < 3; i++) await page.getByRole("button", { name: "One more" }).click();
  await expect(page.getByText("Counted: adding a pack adds 4")).toBeVisible();
  await page.getByRole("button", { name: "Kitchen Cupboard" }).click();

  await expect(page.getByRole("heading", { name: "Progresso Chicken Noodle Soup" })).toBeVisible();
  await expect(page.getByRole("status")).toContainText("✓ New, and added to Kitchen Cupboard");
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByRole("alert")).toHaveText("Undone.");
  expect(posts).toEqual([
    {
      path: "/api/new",
      body: {
        code: "041196010923",
        name: "Progresso Chicken Noodle Soup",
        size: "4 ct",
        perPack: 4,
        placeId: 11,
      },
    },
    { path: "/api/undo", body: { undo: ["t1"] } },
  ]);
});

test("nobody knows it: the name is typed, and the places wait for it", async ({ page }) => {
  await fakeServer(page);
  await page.route("**/api/lookup/850069209605", (route) =>
    route.fulfill({
      json: {
        code: "850069209605",
        name: "",
        size: "",
        perPack: null,
        kind: "cupboard",
        placeId: 11,
        picture: null,
        sources: [],
        complete: false,
      },
    }),
  );
  await page.goto("/#scan");
  await show(page, "850069209605");
  await expect(page.getByText("Nobody knows this one yet: type its name.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Kitchen Cupboard" })).toBeDisabled();
  await page.getByLabel("Name").fill("Spellbound Cotton Candy");
  await expect(page.getByRole("button", { name: "Kitchen Cupboard" })).toBeEnabled();
});

test("nobody knows it: a photo of the label fills it in, read on the PC, and the photo is its picture", async ({
  page,
}) => {
  await fakeServer(page);
  const nobody = {
    code: "850069209605",
    name: "",
    size: "",
    perPack: null,
    kind: "cupboard",
    placeId: 11,
    picture: null,
    sources: [],
    complete: false,
  };
  const sent: { type: string | null; jpeg: boolean }[] = [];
  await page.route("**/api/lookup/850069209605", (route) => route.fulfill({ json: nobody }));
  await page.route("**/api/lookup/850069209605/label", async (route) => {
    const body = route.request().postDataBuffer();
    sent.push({
      type: route.request().headers()["content-type"] ?? null,
      jpeg: body?.[0] === 0xff,
    });
    await new Promise((r) => {
      setTimeout(r, 300);
    }); // the PC takes a few seconds
    await route.fulfill({
      json: {
        ...nobody,
        name: "Spellbound Fairy Tale Cotton Candy",
        size: "3 oz",
        perPack: 1,
        picture: "/api/lookup/850069209605/picture?photo=1",
        sources: ["the label"],
        complete: true,
      },
    });
  });
  await page.goto("/#scan");
  await show(page, "850069209605");
  await page.getByRole("button", { name: "📷 Read the label" }).click();
  const taker = page.getByRole("dialog", { name: "Take a picture" });
  await expect(page.getByLabel("Camera")).toHaveCount(1); // the scanner's camera closed for it
  await expect
    .poll(() => taker.getByLabel("Camera").evaluate((v: HTMLVideoElement) => v.readyState))
    .toBeGreaterThanOrEqual(2);
  await taker.getByRole("button", { name: "Take picture" }).click();
  await expect(page.getByText("Reading the label on the PC…")).toBeVisible();
  await expect(page.getByLabel("Name")).toHaveValue("Spellbound Fairy Tale Cotton Candy");
  await expect(page.getByLabel("Size")).toHaveValue("3 oz");
  await expect(page.getByText("From the label. Change anything that's off.")).toBeVisible();
  await expect(page.locator(".new .photo img")).toBeVisible();
  await expect(page.getByRole("button", { name: "📷 Read the label" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Kitchen Cupboard" })).toBeEnabled();
  expect(sent).toEqual([{ type: "image/jpeg", jpeg: true }]);
});

test("the label can't be read: it says why, and the name can still be typed", async ({ page }) => {
  await fakeServer(page);
  await page.route("**/api/lookup/850069209605", (route) =>
    route.fulfill({
      json: {
        code: "850069209605",
        name: "",
        size: "",
        perPack: null,
        kind: "cupboard",
        placeId: 11,
        picture: null,
        sources: [],
        complete: false,
      },
    }),
  );
  await page.route("**/api/lookup/850069209605/label", (route) =>
    route.fulfill({
      status: 502,
      body: "The PC couldn't read the label. Is it on? Or type the name.",
    }),
  );
  await page.goto("/#scan");
  await show(page, "850069209605");
  await page.getByRole("button", { name: "📷 Read the label" }).click();
  const taker = page.getByRole("dialog", { name: "Take a picture" });
  await expect
    .poll(() => taker.getByLabel("Camera").evaluate((v: HTMLVideoElement) => v.readyState))
    .toBeGreaterThanOrEqual(2);
  await taker.getByRole("button", { name: "Take picture" }).click();
  await expect(page.getByRole("alert")).toHaveText(
    "The PC couldn't read the label. Is it on? Or type the name.",
  );
  await page.getByLabel("Name").fill("Spellbound Cotton Candy");
  await expect(page.getByRole("button", { name: "Kitchen Cupboard" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "📷 Read the label" })).toBeEnabled(); // try again
});
