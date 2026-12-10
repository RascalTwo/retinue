import { describe, it, expect } from "vitest";

describe("the retinue tour", () => {
  it("should show a member's card when its box is clicked", async () => {
    const page = await viz.given("the map", async () => viz.open());

    await viz.when("I click the pantry box", async () => page.click('[data-pick="pantry"]'));

    await viz.then("the card names it and says where it runs", async () => {
      const text = await page.$eval("#detail", (e) => e.textContent ?? "");
      expect(text).toContain("pantry");
      expect(text).toContain("tailnet only");
    });
  });

  it("should draw a long edge in full only once one of its ends is picked", async () => {
    const page = await viz.given("the map", async () => viz.open());
    const opacity = async () =>
      page.$eval('[data-edge="workcal-calview"]', (e) =>
        e instanceof SVGElement ? e.style.opacity : "",
      );
    const before = await viz.given("the long edge's opacity at rest", opacity);

    await viz.when("I pick the calendar sync", async () => page.click('[data-pick="workcal"]'));

    await viz.then("the edge was hidden behind its stubs and now shows in full", async () => {
      expect(before).toBe("0");
      expect(await opacity()).toBe("1");
    });
  });
});
