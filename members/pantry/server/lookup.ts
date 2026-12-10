// What a barcode Grocy doesn't know yet is: a chain of sources, each filling only what the ones before left blank,
// stopping once a thing has a name, brand, size and picture ("found" without a picture or size isn't enough).
// Order (Pantry map, ticket 13): the local copies of OpenFoodFacts and USDA on the NAS, then UPCitemdb's free API.
// The local copy is off until its file exists ("Local product copies" builds it); until then live OpenFoodFacts
// stands in for it. The Hy-Vee/Aldi sites and a photo come later (the photo fallback).
import { existsSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { z } from "zod";
import { barcodeForms } from "./rules.ts";

export type Found = {
  name: string;
  brand: string;
  size: string; // as printed: "22 oz"
  pictures: string[]; // https URLs, best first
  about: string[]; // what kind of thing it is: OFF category tags, or a source's category text
  sources: string[]; // who answered
};
export type Source = { name: string; ask: (forms: string[]) => Promise<Partial<Found> | null> };

const EMPTY: Found = { name: "", brand: "", size: "", pictures: [], about: [], sources: [] };
/** The first that says something: a blank or missing value says nothing. */
const either = (...said: (string | undefined)[]): string =>
  said.map((s) => s?.trim() ?? "").find((s) => s !== "") ?? "";

export const complete = (f: Found): boolean =>
  f.name !== "" && f.brand !== "" && f.size !== "" && f.pictures.length > 0;

/** Runs the sources in order, merging; a blank never overwrites a value, and a source that fails is skipped. */
export async function lookUp(code: string, chain: Source[]): Promise<Found> {
  const forms = [...barcodeForms(code)];
  let f = EMPTY;
  for (const s of chain) {
    if (complete(f)) break;
    const got = await s.ask(forms).catch((error: unknown) => {
      console.error(`pantry: ${s.name} ${code}: ${String(error)}`);
      return null;
    });
    if (!got) continue;
    f = {
      name: either(f.name, got.name),
      brand: either(f.brand, got.brand),
      size: either(f.size, got.size),
      pictures: [
        ...new Set([...f.pictures, ...(got.pictures ?? []).filter((u) => safePicture(u))]),
      ],
      about: [...f.about, ...(got.about ?? [])],
      sources: [...f.sources, s.name],
    };
  }
  return f;
}

/** Picture URLs come from other people's data, so only plain https on a public-looking host is fetched. */
export function safePicture(url: string): boolean {
  const u = URL.parse(url);
  if (u?.protocol !== "https:" || u.port !== "") return false;
  const host = u.hostname;
  return (
    host.includes(".") && !/^[\d.]+$|^\[|\.(?:local|lan|internal|ts\.net)$|localhost/u.test(host)
  );
}

// OpenFoodFacts records, whether from the API or a line of the JSONL download (same field names).
const OffProduct = z.object({
  product_name: z.string().optional(),
  product_name_en: z.string().optional(),
  brands: z.string().optional(),
  quantity: z.string().optional(),
  categories_tags: z.array(z.string()).optional(),
  conservation_conditions: z.string().optional(),
  image_front_url: z.string().optional(),
  code: z.string().optional(),
  lang: z.string().optional(),
  images: z.unknown().optional(), // the download has no image URLs: see offFrontPicture
});
const OFF_FIELDS =
  "product_name,product_name_en,brands,quantity,categories_tags,conservation_conditions,image_front_url,code";

/** OFF's picture folder: the code padded to 13, cut 3/3/3/rest ("000/000/343/1801" for 03431801). */
function offFrontPicture(p: z.infer<typeof OffProduct>): string | null {
  if (p.image_front_url) return p.image_front_url;
  // Only the chosen front picture's revision, per language; an odd block loses only the picture.
  const images = z
    .object({
      selected: z.object({ front: z.record(z.string(), z.object({ rev: z.coerce.string() })) }),
    })
    .safeParse(p.images);
  const fronts = images.success ? images.data.selected.front : {};
  const lang = [p.lang ?? "", "en", ...Object.keys(fronts)].find((l) => fronts[l]);
  const rev = lang === undefined ? undefined : fronts[lang]?.rev;
  if (lang === undefined || rev === undefined || !p.code) return null;
  const c = p.code.padStart(13, "0");
  const folder =
    c.length === 13 ? `${c.slice(0, 3)}/${c.slice(3, 6)}/${c.slice(6, 9)}/${c.slice(9)}` : c;
  return `https://images.openfoodfacts.org/images/products/${folder}/front_${lang}.${rev}.400.jpg`;
}

function fromOff(raw: unknown): Partial<Found> | null {
  const p = OffProduct.safeParse(raw);
  if (!p.success) return null;
  const pic = offFrontPicture(p.data);
  return {
    name: either(p.data.product_name, p.data.product_name_en),
    brand: p.data.brands?.split(",")[0] ?? "",
    size: p.data.quantity?.split(",")[0] ?? "", // "22 oz, 623 g": the first is how the label says it
    pictures: pic ? [pic] : [],
    about: [...(p.data.categories_tags ?? []), p.data.conservation_conditions ?? ""],
  };
}

/** The richest of several records (the UPC-E and UPC-A forms are separate records on OFF, of different quality). */
function richest(records: (Partial<Found> | null)[]): Partial<Found> | null {
  const filled = (r: Partial<Found>) =>
    [r.name, r.brand, r.size].filter(Boolean).length + (r.pictures?.length ? 2 : 0);
  let best: Partial<Found> | null = null;
  for (const r of records) {
    if (!r) continue;
    // A tie goes to the fuller name: "Hershey's Syrup Delicious Strawberry Flavor" over "Strawberry syrup".
    const better =
      !best ||
      filled(r) > filled(best) ||
      (filled(r) === filled(best) && (r.name?.length ?? 0) > (best.name?.length ?? 0));
    if (better) best = r;
  }
  return best;
}

/** OFF keeps one record per code padded to 13 (an 8-digit UPC-E is its own record), so ask each once. */
const offCodes = (forms: string[]) => [
  ...new Set(forms.map((f) => (f.length > 8 ? f.padStart(13, "0").slice(-13) : f))),
];

const AGENT = "pantry/1.0 (private household app)"; // OFF asks every client to name itself
const get = (url: string, send: typeof fetch) =>
  send(url, {
    headers: { "user-agent": AGENT, accept: "application/json" },
    signal: AbortSignal.timeout(8000),
  });

/** Live OpenFoodFacts (v3), standing in for the local copy until it exists. 15 reads a minute per IP. */
export const liveOff = (send: typeof fetch = fetch): Source => ({
  name: "OpenFoodFacts",
  async ask(forms) {
    const records = await Promise.all(
      offCodes(forms).map(async (c) => {
        const r = await get(
          `https://world.openfoodfacts.org/api/v3/product/${c}?fields=${OFF_FIELDS}`,
          send,
        );
        if (r.status === 404) return null;
        if (!r.ok) throw new Error(`OFF ${c}: ${r.status}`);
        const body = z
          .object({ result: z.object({ id: z.string() }), product: z.unknown() })
          .parse(await r.json());
        return body.result.id === "product_found" ? fromOff(body.product) : null;
      }),
    );
    return richest(records);
  },
});

/** UPCitemdb's free trial API: 100 lookups a day, titles carry the size; its weight is shipping weight, so unused. */
export const upcItemDb = (send: typeof fetch = fetch): Source => ({
  name: "UPCitemdb",
  async ask(forms) {
    const upc = forms.find((f) => f.length === 12) ?? forms[0];
    const r = await get(`https://api.upcitemdb.com/prod/trial/lookup?upc=${upc}`, send);
    if (r.status === 404) return null;
    if (!r.ok) throw new Error(`UPCitemdb ${upc}: ${r.status}`);
    const body = z
      .object({
        items: z.array(
          z.object({
            title: z.string(),
            brand: z.string().default(""),
            size: z.string().default(""),
            category: z.string().default(""),
            images: z.array(z.string()).default([]),
          }),
        ),
      })
      .parse(await r.json());
    const item = body.items[0];
    if (!item) return null;
    return {
      name: item.title,
      brand: item.brand,
      size: either(item.size, sizeIn(item.title)),
      pictures: item.images,
      about: [item.category],
    };
  },
});

/** "12.4oz" or "22 fl oz" out of a title, said the way a label says it. */
export function sizeIn(text: string): string {
  const m =
    /(\d+(?:\.\d+)?)\s*(fl\.?\s*oz|oz|ounces?|lbs?|g|kg|ml|l|gal(?:lon)?|ct|count)\b/iu.exec(text);
  if (!m?.[1] || !m[2]) return "";
  const unit = m[2]
    .toLowerCase()
    .replace(/^ounces?$/u, "oz")
    .replace(/^gallon$/u, "gal");
  return `${m[1]} ${unit}`;
}

/**
 * The local copies, one SQLite file on the NAS (ticket 17 builds and swaps it). Its contract:
 * table `off(key TEXT PRIMARY KEY, product TEXT)`, a line of OFF's JSONL download per row;
 * table `usda(key TEXT PRIMARY KEY, food TEXT)`, a USDA branded food as JSON (branded_food.csv's columns plus
 * food.csv's `description`). `key` is the barcode's digits without leading zeros, so every form meets.
 * Opened per lookup, read-only: a copy swapped in by renaming is picked up by the next scan, with nothing to reload.
 */
export const localCopy = (file: string): Source => ({
  name: "local copy",
  ask(forms) {
    const keys = [...new Set(forms.map((f) => f.replace(/^0+/u, "")))];
    const db = new DatabaseSync(file, { readOnly: true });
    try {
      const marks = keys.map(() => "?").join(",");
      const off = db
        .prepare(`select product from off where key in (${marks})`)
        .all(...keys)
        .map((r) => fromOff(JSON.parse(String(r["product"]))));
      const usda = db
        .prepare(`select food from usda where key in (${marks})`)
        .all(...keys)
        .map((r) => fromUsda(JSON.parse(String(r["food"]))));
      const best = richest(off);
      const food = usda.find((u) => u !== null);
      if (!best) return Promise.resolve(food ?? null);
      return Promise.resolve({
        ...best,
        brand: either(best.brand, food?.brand),
        size: either(best.size, food?.size),
        about: [...(best.about ?? []), ...(food?.about ?? [])],
      });
    } finally {
      db.close();
    }
  },
});

function fromUsda(raw: unknown): Partial<Found> | null {
  const f = z
    .object({
      description: z.string().default(""),
      brand_name: z.string().default(""),
      brand_owner: z.string().default(""),
      package_weight: z.string().default(""), // "12 oz/340 g"
      branded_food_category: z.string().default(""),
    })
    .safeParse(raw);
  if (!f.success) return null;
  return {
    name: f.data.description, // in capitals; withBrand tames them
    brand: either(f.data.brand_name, f.data.brand_owner.replace(/,?\s*Inc\.?$/u, "")),
    size: gdsnUnits(f.data.package_weight.split("/")[0] ?? ""), // "16.5 ONZ" is how GDSN spells 16.5 oz
    about: [f.data.branded_food_category],
  };
}

const GDSN: Record<string, string> = {
  ONZ: "oz",
  FOZ: "fl oz",
  LBR: "lb",
  GRM: "g",
  MLT: "ml",
  LTR: "l",
};
const gdsnUnits = (size: string) =>
  size.replaceAll(/\b(ONZ|FOZ|LBR|GRM|MLT|LTR)\b/gu, (code: string) => GDSN[code] ?? code);

/** The chain as deployed: the local copy once its file is there, else live OFF; then UPCitemdb. */
export function sources(localFile?: string, send: typeof fetch = fetch): Source[] {
  const local = localFile && existsSync(localFile) ? localCopy(localFile) : liveOff(send);
  return [local, upcItemDb(send)];
}
