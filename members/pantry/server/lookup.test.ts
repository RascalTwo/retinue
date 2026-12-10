import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { afterAll, describe, expect, it } from "vitest";
import { liveOff, localCopy, lookUp, safePicture, sizeIn, sources, upcItemDb } from "./lookup.ts";
import { web } from "./recorded.ts";

const chain = (asked: string[] = []) => [liveOff(web(asked)), upcItemDb(web(asked))];

describe("the lookup chain, on recorded answers", () => {
  it("asks OFF for the UPC-E and the UPC-A of the syrup, and keeps the better record", async () => {
    const asked: string[] = [];
    const f = await lookUp("03431801", chain(asked));
    expect(f).toMatchObject({
      name: "Hershey's Syrup Delicious Strawberry Flavor",
      brand: "Hershey's",
      size: "22 oz",
      sources: ["OpenFoodFacts"], // complete, so UPCitemdb is never asked
    });
    expect(f.pictures[0]).toMatch(
      /^https:\/\/images\.openfoodfacts\.org\/.*front_en\.45\.400\.jpg$/u,
    );
    expect(asked.toSorted()).toEqual([
      "world.openfoodfacts.org/api/v3/product/0034000003181?" + asked[0]?.split("?")[1],
      "world.openfoodfacts.org/api/v3/product/03431801?" + asked[0]?.split("?")[1],
    ]);
  });

  it("keeps going past a bare OFF stub, and merges without a blank overwriting a value", async () => {
    const asked: string[] = [];
    const puffs = await lookUp("075450556407", chain(asked));
    expect(puffs).toMatchObject({ name: "Corn Puffs", brand: "Hy-Vee", size: "", pictures: [] });
    expect(puffs.sources).toEqual(["OpenFoodFacts"]); // UPCitemdb was asked, but has nothing
    expect(asked.at(-1)).toBe("api.upcitemdb.com/prod/trial/lookup?upc=075450556407");
    const danish = await lookUp("888109113742", chain());
    expect(danish).toMatchObject({ name: "Danish snack cakes 4.79", brand: "Hostess" });
    expect(danish.sources).toEqual(["OpenFoodFacts", "UPCitemdb"]);
  });

  it("finds nothing for the cotton candy, and a failing source is skipped", async () => {
    const f = await lookUp("850069209605", chain());
    expect(f).toMatchObject({ name: "", brand: "", size: "", pictures: [] });
    const down = { name: "down", ask: () => Promise.reject(new Error("503")) };
    const r = await lookUp("024100104437", [down, ...chain()]);
    expect(r).toMatchObject({
      name: "Cheez-It Extra Toasty Original Baked Snack Crackers",
      size: "12.4 Oz",
      sources: ["OpenFoodFacts"],
    });
  });
});

describe("the local copy", () => {
  const dir = mkdtempSync(path.join(tmpdir(), "pantry-"));
  afterAll(() => rmSync(dir, { recursive: true }));
  const file = path.join(dir, "products.sqlite");
  const db = new DatabaseSync(file);
  db.exec(
    "create table off(key text primary key, product text); create table usda(key text primary key, food text)",
  );
  db.prepare("insert into off values (?, ?)").run(
    "75450071771",
    JSON.stringify({
      code: "0075450071771",
      product_name: "Honey graham crunch",
      categories_tags: ["en:breakfast-cereals"],
      lang: "fr",
      images: { selected: { front: { en: { rev: "7" } }, ingredients: { fr: { rev: "8" } } } },
    }),
  );
  db.prepare("insert into usda values (?, ?)").run(
    "75450071771",
    JSON.stringify({
      description: "HONEY GRAHAM CRUNCH CEREAL",
      brand_owner: "Hy-Vee, Inc.",
      package_weight: "12 ONZ/340 GRM",
      branded_food_category: "Cereal",
    }),
  );
  db.close();

  it("meets every barcode form, and USDA fills the brand and size OFF lacks", async () => {
    const f = await lookUp("075450071771", [localCopy(file)]);
    expect(f).toMatchObject({ name: "Honey graham crunch", brand: "Hy-Vee", size: "12 oz" });
    expect(f.pictures).toEqual([
      "https://images.openfoodfacts.org/images/products/007/545/007/1771/front_en.7.400.jpg",
    ]);
  });

  it("is used once its file exists, with live OFF standing in until then", () => {
    expect(sources(path.join(dir, "not-yet.sqlite"))[0]?.name).toBe("OpenFoodFacts");
    expect(sources()[0]?.name).toBe("OpenFoodFacts");
    expect(sources(file).map((s) => s.name)).toEqual(["local copy", "UPCitemdb"]);
  });
});

describe("small rules", () => {
  it("fetches only https pictures on public hosts", () => {
    expect(safePicture("https://images.openfoodfacts.org/a.jpg")).toBe(true);
    for (const bad of [
      "http://images.openfoodfacts.org/a.jpg",
      "https://192.168.1.10/a.jpg",
      "https://localhost/a.jpg",
      "https://my-nas.my-tailnet.ts.net/a.jpg",
      "https://cdn.example.com:8443/a.jpg",
      "https://[::1]/a.jpg",
      "file:///etc/passwd",
    ])
      expect(safePicture(bad), bad).toBe(false);
  });
  it("reads a size out of a title", () => {
    expect(sizeIn("Sunshine Cheez-It Crackers Extra Toasty 12.4oz")).toBe("12.4 oz");
    expect(sizeIn("Hawaiian Punch 1 Gallon")).toBe("1 gal");
    expect(sizeIn("CHERRY CHEESE DANISH")).toBe("");
  });
});
