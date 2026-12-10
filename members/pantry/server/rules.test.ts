import { describe, expect, it } from "vitest";
import {
  barcodeForms,
  kindOf,
  left,
  piecesIn,
  suggestPlace,
  usePlan,
  withBrand,
  type Entry,
} from "./rules.ts";

describe("how much is left", () => {
  it("counts pieces, and says packages in quarters", () => {
    expect(left(5, true)).toBe("5 left");
    expect(left(1, false)).toBe("");
    expect(left(3, false)).toBe("×3");
    expect(left(0.67, false)).toBe("¾ left");
    expect(left(0.5, false)).toBe("½ left");
    expect(left(0.33, false)).toBe("¼ left");
    expect(left(0.05, false)).toBe("¼ left"); // a little is still some
    expect(left(0.9, false)).toBe("");
    expect(left(1.5, false)).toBe("1½ left");
  });
});

describe("barcode forms", () => {
  const same = (a: string, b: string) => [...barcodeForms(a)].some((f) => barcodeForms(b).has(f));
  it("matches a UPC-A read as EAN-13, and the other way round", () => {
    expect(same("0884912484963", "884912484963")).toBe(true);
    expect(same("884912484963", "0884912484963")).toBe(true);
  });
  it("matches a UPC-E with the UPC-A it stands for (the syrup: 03431801 is 034000003181)", () => {
    expect(barcodeForms("03431801")).toContain("034000003181");
    expect(same("0034000003181", "03431801")).toBe(true);
    expect(barcodeForms("01234565")).toContain("012345000065"); // last digit 5-9: GS1's own example
    expect(barcodeForms("01234135")).toContain("012300000415"); // 3
    expect(barcodeForms("01234544")).toContain("012340000054"); // 4
    for (const e of ["03431801", "01234565", "01234135", "01234544"])
      expect(barcodeForms([...barcodeForms(e)].find((f) => f.length === 12) ?? "")).toContain(e);
    expect([...barcodeForms("884912484963")].some((f) => f.length === 8)).toBe(false); // no UPC-E form
  });
  it("keeps an EAN-13 from elsewhere as it is, and tells different products apart", () => {
    expect(same("4061461038618", "4061461038618")).toBe(true);
    expect(same("4061461038618", "061461038618")).toBe(false);
    expect(same("884912484963", "884912379276")).toBe(false);
  });
});

describe("using some of a package", () => {
  const sealed: Entry = { amount: 1, open: 0, stock_id: "s1", location_id: 10 };
  const opened: Entry = { amount: 0.33, open: 1, stock_id: "o1", location_id: 10 };
  it("uses the difference from a sealed package, then opens what's left of it", () => {
    expect(usePlan([sealed], 0.75)).toEqual({ stockId: "s1", consume: 0.25, open: 0.75 });
    expect(usePlan([{ ...sealed, amount: 2 }], 0.5)).toEqual({
      stockId: "s1",
      consume: 0.5,
      open: 0.5,
    }); // one of two
  });
  it("uses the opened one first and doesn't open it again", () => {
    expect(usePlan([sealed, opened], 0.25)).toEqual({ stockId: "o1", consume: 0.08, open: 0 });
  });
  it("treats a package Grocy keeps in two rows (after an undo) as one", () => {
    const split = [
      { ...sealed, amount: 0.75 },
      { ...sealed, amount: 0.25 },
    ];
    expect(usePlan(split, 0.5)).toEqual({ stockId: "s1", consume: 0.5, open: 0.5 });
  });
  it("Gone uses up the package in hand without opening it", () => {
    expect(usePlan([sealed], 0)).toEqual({ stockId: "s1", consume: 1, open: 0 });
    expect(usePlan([opened, sealed], 0)).toEqual({ stockId: "o1", consume: 0.33, open: 0 });
  });
  it("refuses a target that isn't below what is left", () => {
    expect(usePlan([opened], 0.5)).toBeNull();
    expect(usePlan([], 0)).toBeNull();
  });
});

describe("filling in a new thing", () => {
  it("reads pieces in a pack only when the name or size says so", () => {
    expect(piecesIn("Hostess Cherry Cheese Danish 6 ct box")).toBe(6);
    expect(piecesIn("Mandarin oranges 4 x 4 oz cups")).toBe(4);
    expect(piecesIn("Diet Coke 12 Pack")).toBe(12);
    expect(piecesIn("Cheez-It 12.4 oz")).toBeNull();
    expect(piecesIn("1 ct")).toBeNull();
    expect(piecesIn("DeWitt 20 x 20 45 Mil EPDM Pond Liner")).toBeNull(); // a size, not a pack (UPCitemdb, live)
  });
  it("puts frozen things in a freezer, dairy in a fridge, and the rest in a cupboard", () => {
    expect(kindOf(["en:frozen-foods", "en:pizzas"])).toBe("freezer");
    expect(kindOf(["en:dairies", "en:cheeses"])).toBe("fridge");
    expect(kindOf(["Keep refrigerated after opening"])).toBe("fridge");
    expect(kindOf(["Food Items > Dairy > Milk"])).toBe("fridge");
    // The syrup's real tags, and cheese crackers: cupboard.
    expect(kindOf(["en:condiments", "en:sauces", "en:strawberry-coulis"])).toBe("cupboard");
    expect(kindOf(["Snack Foods > Cheese crackers"])).toBe("cupboard");
    expect(kindOf([])).toBe("cupboard");
  });
  it("suggests the place of that kind that already holds the most things", () => {
    const places = [
      { id: 5, name: "Bedroom Freezer", is_freezer: 1 },
      { id: 9, name: "Kitchen Fridge", is_freezer: 0 },
      { id: 10, name: "Bedroom Cupboard", is_freezer: 0 },
      { id: 11, name: "Kitchen Cupboard", is_freezer: 0 },
    ];
    const stock = [
      { product_id: 1, location_id: 11, amount: 1 },
      { product_id: 2, location_id: 10, amount: 1 },
      { product_id: 3, location_id: 10, amount: 2 },
      { product_id: 4, location_id: 11, amount: 0 },
    ];
    expect(suggestPlace("cupboard", places, stock)).toBe(10);
    expect(suggestPlace("fridge", places, stock)).toBe(9);
    expect(suggestPlace("freezer", places, [])).toBe(5);
    expect(suggestPlace("fridge", places.slice(2), stock)).toBeNull();
  });
  it("puts the brand in front unless the name has it, and tames ALL CAPS", () => {
    expect(withBrand("Danish snack cakes", "Hostess")).toBe("Hostess Danish snack cakes");
    expect(withBrand("Hershey's Syrup", "Hershey's")).toBe("Hershey's Syrup");
    expect(withBrand("Sun maid yogurt raisins", "Sun-Maid")).toBe("Sun maid yogurt raisins");
    expect(withBrand("CHERRY CHEESE DANISH", "")).toBe("Cherry Cheese Danish");
  });
});
