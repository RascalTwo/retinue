// pantry's server: the only thing that holds the Grocy key. Caddy checks the door secret before anything reaches
// here (homelab nas-apps/pantry). Grocy keys have full rights, so this is a fixed list of actions, not a passthrough.
import { OpenAPIHono, createRoute, z } from "@hono/zod-openapi";
import { complete, lookUp, sources, type Found } from "./lookup.ts";
import {
  barcodeForms,
  inHand,
  kindOf,
  left,
  piecesIn,
  round4,
  suggestPlace,
  usePlan,
  withBrand,
  type Entry,
} from "./rules.ts";

const Place = z.object({ id: z.number(), name: z.string() });
const Thing = z.object({
  id: z.string(),
  productId: z.number(),
  name: z.string(),
  size: z.string(), // "23.5 oz", from the "(…)" ending Grocy names carry; "" if none
  placeId: z.number(),
  left: z.string(), // how much is left, said for a person; "" for one full package
  picture: z.string().nullable(),
});
export const HomeSchema = z.object({ places: z.array(Place), things: z.array(Thing) });
export type Home = z.infer<typeof HomeSchema>;

export const ProductSchema = z.object({
  id: z.number(),
  name: z.string(),
  size: z.string(),
  picture: z.string().nullable(),
  perPack: z.number().nullable(), // pieces in a pack when it's counted in pieces; null for packages
  places: z.array(
    z.object({
      placeId: z.number(),
      amount: z.number(), // in pieces when counted, else packages
      left: z.string(),
      inHand: z.number(), // how much of the package in hand is left (packages only), 0 to 1
    }),
  ),
});
export type Product = z.infer<typeof ProductSchema>;
const DoneSchema = z.object({ undo: z.array(z.string()), product: ProductSchema });
export type Done = z.infer<typeof DoneSchema>;

// The parts of Grocy's rows that pantry reads (Grocy 4.7.1).
const GrocyProduct = z.object({
  id: z.number(),
  name: z.string(),
  active: z.number(),
  qu_id_stock: z.number(),
  picture_file_name: z.string().nullable(),
  default_best_before_days: z.number(),
  default_best_before_days_after_freezing: z.number(),
});
type GrocyRow = z.infer<typeof GrocyProduct>;
const Location = z.object({ id: z.number(), name: z.string(), is_freezer: z.number() });
const Conversion = z.object({
  product_id: z.number().nullable(),
  from_qu_id: z.number(),
  to_qu_id: z.number(),
  factor: z.number(),
});
const InPlace = z.object({ product_id: z.number(), location_id: z.number(), amount: z.number() });
const StockEntry = z.object({
  amount: z.number(),
  open: z.number(),
  stock_id: z.string(),
  location_id: z.number(),
});
const Barcode = z.object({ product_id: z.number(), barcode: z.string() });
const Unit = z.object({ id: z.number(), name: z.string() });

// A barcode Grocy doesn't know yet, filled in from the lookup chain for the person to confirm.
export const NewThingSchema = z.object({
  code: z.string(),
  name: z.string(), // brand first, as Grocy's names read; "" when nobody knows it
  size: z.string(),
  perPack: z.number().nullable(), // pieces in a pack when the name or size says so
  kind: z.enum(["freezer", "fridge", "cupboard"]),
  placeId: z.number().nullable(), // where things of that kind already are
  picture: z.string().nullable(), // a preview of the picture it will get
  sources: z.array(z.string()),
  complete: z.boolean(), // name, brand, size and picture all found
});
export type NewThing = z.infer<typeof NewThingSchema>;
const Booking = z.object({ transaction_id: z.string() });

/** Pieces in a pack: the product's own conversion from a bigger unit into its stock unit, if it has one. */
function perPack(p: GrocyRow, conversions: z.infer<typeof Conversion>[]): number | null {
  const c = conversions.find(
    (r) => r.product_id === p.id && r.to_qu_id === p.qu_id_stock && r.factor > 1,
  );
  return c ? c.factor : null;
}

function splitName(name: string) {
  const m = /^(?<name>.*?)\s*\((?<size>[^()]+)\)$/u.exec(name);
  return { name: m?.groups?.["name"] ?? name, size: m?.groups?.["size"] ?? "" };
}

const pictureUrl = (p: GrocyRow) =>
  p.picture_file_name ? `/api/pictures/${encodeURIComponent(p.picture_file_name)}` : null;

const text = { content: { "text/plain": { schema: z.string() } } };
const json = <T extends z.ZodType>(schema: T) => ({ content: { "application/json": { schema } } });
const productId = z.object({ id: z.coerce.number().int().positive() });
const barcode = z.object({ code: z.string().regex(/^\d{6,14}$/u) });
const done = { 200: { ...json(DoneSchema), description: "Done, with what undoes it" } };
const refused = {
  409: { ...text, description: "Grocy refused it; nothing changed" },
  502: { ...text, description: "Grocy didn't answer; it may or may not have changed" },
};

const routes = {
  home: createRoute({
    method: "get",
    path: "/api/home",
    summary: "Every place and what is in it",
    responses: {
      200: { ...json(HomeSchema), description: "Places, then things per place" },
      502: { ...text, description: "Grocy didn't answer" },
    },
  }),
  picture: createRoute({
    method: "get",
    path: "/api/pictures/{file}",
    summary: "A product's picture, sized for a phone tile",
    // Only names Grocy itself gives pictures (pantry never builds a path from anything else).
    request: { params: z.object({ file: z.string().regex(/^[\w.-]{1,200}$/u) }) },
    responses: {
      200: { content: { "image/*": { schema: z.any() } }, description: "The picture" },
      404: { ...text, description: "No such picture" },
    },
  }),
  product: createRoute({
    method: "get",
    path: "/api/products/{id}",
    summary: "One product, where it is and how much is left",
    request: { params: productId },
    responses: {
      200: { ...json(ProductSchema), description: "The product" },
      404: { ...text, description: "No such product" },
      502: { ...text, description: "Grocy didn't answer" },
    },
  }),
  barcode: createRoute({
    method: "get",
    path: "/api/barcodes/{code}",
    summary: "The product a scanned barcode belongs to, whatever form either side wrote it in",
    request: { params: barcode },
    responses: {
      200: { ...json(ProductSchema), description: "The product" },
      404: { ...text, description: "Not known yet" },
      502: { ...text, description: "Grocy didn't answer" },
    },
  }),
  add: createRoute({
    method: "post",
    path: "/api/products/{id}/add",
    summary: "Add one: a package, or a pack's worth of pieces",
    request: { params: productId, body: json(z.object({ placeId: z.number().int() })) },
    responses: { ...done, ...refused },
  }),
  use: createRoute({
    method: "post",
    path: "/api/products/{id}/use",
    summary: "Use some: pieces eaten, or how much of the package in hand is left now",
    request: {
      params: productId,
      body: json(
        z.object({
          placeId: z.number().int(),
          pieces: z.number().int().positive().optional(), // counted products
          left: z.enum(["0.75", "0.5", "0.25", "0"]).optional(), // packages; "0" is Gone
        }),
      ),
    },
    responses: { ...done, ...refused },
  }),
  move: createRoute({
    method: "post",
    path: "/api/products/{id}/move",
    summary: "Move all of it from one place to another",
    request: {
      params: productId,
      body: json(z.object({ from: z.number().int(), to: z.number().int() })),
    },
    responses: { ...done, ...refused },
  }),
  newPicture: createRoute({
    method: "put",
    path: "/api/products/{id}/picture",
    summary: "A new picture for a product, taken on the phone (a JPEG the page has already shrunk)",
    request: {
      params: productId,
      body: { content: { "image/jpeg": { schema: z.any() } }, required: true },
    },
    responses: {
      200: { ...json(ProductSchema), description: "The product, with its new picture" },
      400: { ...text, description: "Not a JPEG, or too big" },
      404: { ...text, description: "No such product" },
      ...refused,
    },
  }),
  lookup: createRoute({
    method: "get",
    path: "/api/lookup/{code}",
    summary: "What a barcode Grocy doesn't know is, from the lookup chain, with where it would go",
    request: { params: barcode },
    responses: {
      200: {
        ...json(NewThingSchema),
        description: "What was found; blank fields when nobody knows it",
      },
      502: { ...text, description: "Grocy didn't answer" },
    },
  }),
  lookupPicture: createRoute({
    method: "get",
    path: "/api/lookup/{code}/picture",
    summary: "The picture a looked-up thing would get",
    request: { params: barcode },
    responses: {
      200: { content: { "image/*": { schema: z.any() } }, description: "The picture" },
      404: { ...text, description: "No picture found" },
    },
  }),
  label: createRoute({
    method: "post",
    path: "/api/lookup/{code}/label",
    summary:
      "A new thing's label read from a photo (on the PC, by switchboard); the photo becomes its picture",
    request: {
      params: barcode,
      body: { content: { "image/jpeg": { schema: z.any() } }, required: true },
    },
    responses: {
      200: { ...json(NewThingSchema), description: "What the label says, with where it would go" },
      400: { ...text, description: "Not a JPEG, or too big" },
      502: { ...text, description: "The PC couldn't read it" },
    },
  }),
  create: createRoute({
    method: "post",
    path: "/api/new",
    summary:
      "Make a new product from a confirmed lookup (product, pack size, barcode, picture), and add one",
    request: {
      body: json(
        z.object({
          code: z.string().regex(/^\d{6,14}$/u),
          name: z.string().trim().min(1).max(120),
          size: z.string().trim().max(40),
          perPack: z.number().int().min(1).max(200), // 1: one thing, said by how much is left
          placeId: z.number().int(),
        }),
      ),
    },
    responses: { ...done, ...refused },
  }),
  undo: createRoute({
    method: "post",
    path: "/api/undo",
    summary: "Undo an action's Grocy transactions, newest first",
    request: {
      body: json(
        z.object({
          undo: z
            .array(z.string().regex(/^[0-9a-zA-Z]{1,40}$/u))
            .min(1)
            .max(5),
        }),
      ),
    },
    responses: { 204: { description: "Undone" }, ...refused },
  }),
};

export const GROCY_DOWN = "Grocy didn't answer.";
export const NOT_KNOWN = "Not known yet.";
/** Grocy answered with an error: what it said, for the person. */
class Refused extends Error {}
const NO_DUE = "2999-12-31"; // Grocy's own "never due"
const MAX_PICTURE = 5_000_000; // the page sends about 200 kB; this only stops a mistake filling the NAS
const isPhoto = (bytes: ArrayBuffer) => {
  const b = new Uint8Array(bytes);
  return b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff && b.length <= MAX_PICTURE; // a JPEG
};
/** What switchboard's label reader answers (members/switchboard/label.py). */
const Label = z.object({
  name: z.string().max(200),
  brand: z.string().max(100),
  size: z.string().max(40),
  piecesPerPack: z.number().int().min(1).max(200),
  kind: z.enum(["freezer", "fridge", "cupboard"]),
});

/** A picture kept in Grocy under a fresh name, then the product points at it. */
async function keepPicture(
  change: (path: string, body: unknown, method?: string) => Promise<string[]>,
  id: number,
  bytes: ArrayBuffer,
  ext: string,
) {
  // Grocy never overwrites a file, so every picture gets a new name.
  // shortcut: the old picture file stays in Grocy's folder; clean them up if the folder ever matters.
  const name = `pantry-${id}-${Date.now()}.${ext}`;
  await change(`/files/productpictures/${btoa(name)}`, bytes, "PUT");
  await change(`/objects/products/${id}`, { picture_file_name: name }, "PUT");
}

/** The first of a lookup's pictures that downloads as a picture. Their URLs are other people's data. */
async function firstPicture(
  urls: string[],
  send: typeof fetch,
): Promise<{ bytes: ArrayBuffer; type: string } | null> {
  for (const url of urls) {
    const r = await send(url, {
      redirect: "error", // a redirect could lead anywhere, the LAN included
      signal: AbortSignal.timeout(15_000),
    }).catch(() => null);
    const type = r?.headers.get("content-type")?.split(";")[0] ?? "";
    if (!r?.ok || !PICTURE_TYPES[type]) continue;
    const bytes = await r.arrayBuffer().catch(() => null);
    if (bytes && bytes.byteLength > 0 && bytes.byteLength <= MAX_PICTURE) return { bytes, type };
  }
  return null;
}
const PICTURE_TYPES: Record<string, string> = {
  "image/jpeg": "jpg",
  "image/png": "png",
  "image/webp": "webp",
};
const LOOKUP_MS = 60 * 60_000; // a lookup is kept this long, so the card, its picture and the create agree

/** A new picture from the phone: kept in Grocy under a fresh name, then the product points at it. */
function pictureRoute(
  app: OpenAPIHono,
  change: (path: string, body: unknown, method?: string) => Promise<string[]>,
  product: (id: number) => Promise<Product | null>,
) {
  app.openapi(routes.newPicture, async (c) => {
    const { id } = c.req.valid("param");
    const bytes = await c.req.arrayBuffer();
    if (!isPhoto(bytes)) return c.text("That isn't a picture pantry can keep.", 400);
    if (!(await product(id))) return c.text("No such product.", 404);
    await keepPicture(change, id, bytes, "jpg");
    const now = await product(id);
    return now ? c.json(now, 200) : c.text("No such product.", 404);
  });
}

/** The ways pantry talks to Grocy, with its key: reads, changes (with what undoes them) and new rows. */
function grocyCalls(grocy: string, key: string, send: typeof fetch) {
  const call = (path: string, body?: unknown, method = body === undefined ? "GET" : "POST") =>
    send(`${grocy}/api${path}`, {
      method,
      headers: {
        "GROCY-API-KEY": key,
        accept: "application/json",
        "content-type":
          body instanceof ArrayBuffer ? "application/octet-stream" : "application/json",
      },
      ...(body === undefined
        ? {}
        : { body: body instanceof ArrayBuffer ? body : JSON.stringify(body) }),
      redirect: "manual", // a redirect could carry the key to another host
      signal: AbortSignal.timeout(15_000),
    });
  const read = async <T>(path: string, schema: z.ZodType<T>): Promise<T> => {
    const r = await call(path);
    if (!r.ok) throw new Error(`Grocy ${path}: ${r.status}`);
    return schema.parse(await r.json());
  };
  /** Grocy's answer to a change: what it said, or why it refused. */
  const write = async (path: string, body: unknown, method?: string): Promise<unknown> => {
    const r = await call(path, body, method);
    if (r.status === 400) {
      const said = z
        .object({ error_message: z.string() })
        .safeParse(await r.json().catch(() => null));
      throw new Refused(said.success ? said.data.error_message : `Grocy refused ${path}.`);
    }
    if (!r.ok) throw new Error(`Grocy ${path}: ${r.status}`);
    return r.json().catch(() => null);
  };
  /** A change; returns the transaction that undoes it. */
  const change = async (path: string, body: unknown, method?: string): Promise<string[]> => {
    const bookings = z.array(Booking).safeParse(await write(path, body, method));
    return bookings.success ? [...new Set(bookings.data.map((b) => b.transaction_id))] : [];
  };
  /** A new Grocy row; returns its id. */
  const create = async (path: string, body: unknown): Promise<number> =>
    z.object({ created_object_id: z.coerce.number() }).parse(await write(path, body))
      .created_object_id;
  return { call, read, change, create };
}

/** What pantry's routes for new things need from makeApp. */
type Grocy = {
  read: <T>(path: string, schema: z.ZodType<T>) => Promise<T>;
  create: (path: string, body: unknown) => Promise<number>;
  change: (path: string, body: unknown, method?: string) => Promise<string[]>;
  known: (code: string) => Promise<Product | null>;
  act: (id: number, steps: () => Promise<string[]>) => Promise<Done>;
  addOne: (id: number, placeId: number) => Promise<string[]>;
  send: typeof fetch;
  localCopy: string | undefined;
  labels: Labels | undefined;
};
/** switchboard's label reader on the PC, and the secret that opens only it. */
export type Labels = { url: string; secret: string };
const LABEL_MS = 150_000; // switchboard gives claude 120 s

/** A barcode Grocy doesn't know: look it up, preview its picture, and make it once confirmed. */
function newThingRoutes(app: OpenAPIHono, g: Grocy) {
  const { read, create, change, known, act, addOne, send, localCopy, labels } = g;
  // One lookup per barcode for an hour: the card, its picture preview and the create all use the same answer.
  const lookups = new Map<
    string,
    {
      at: number;
      found: Promise<Found>;
      picture: Promise<{ bytes: ArrayBuffer; type: string } | null>;
    }
  >();
  function lookup(code: string) {
    const key = [...barcodeForms(code)].toSorted()[0] ?? code;
    const old = lookups.get(key);
    if (old && Date.now() - old.at < LOOKUP_MS) return old;
    for (const [k, v] of lookups) if (Date.now() - v.at >= LOOKUP_MS) lookups.delete(k);
    const found = lookUp(code, sources(localCopy, send));
    const fresh = {
      at: Date.now(),
      found,
      picture: found.then((f) => firstPicture(f.pictures, send)).catch(() => null),
    };
    found.catch(() => lookups.delete(key)); // a failed lookup is tried again next scan
    lookups.set(key, fresh);
    return fresh;
  }

  async function placeFor(kind: NewThing["kind"]) {
    const [places, stock] = await Promise.all([
      read("/objects/locations", z.array(Location)),
      read("/objects/stock_current_locations", z.array(InPlace)),
    ]);
    return suggestPlace(kind, places, stock);
  }

  app.openapi(routes.lookup, async (c) => {
    const { code } = c.req.valid("param");
    const f = await lookup(code).found;
    const name = withBrand(f.name, f.brand);
    const kind = kindOf(f.about);
    const thing: NewThing = {
      code,
      name,
      size: f.size,
      perPack: piecesIn(`${name} ${f.size}`),
      kind,
      placeId: await placeFor(kind),
      picture: f.pictures.length > 0 ? `/api/lookup/${code}/picture` : null,
      sources: f.sources,
      complete: complete(f),
    };
    return c.json(thing, 200);
  });

  // Nothing (or not enough) was found: the PC reads the label, and the photo becomes the thing's picture.
  app.openapi(routes.label, async (c) => {
    const { code } = c.req.valid("param");
    const bytes = await c.req.arrayBuffer();
    if (!isPhoto(bytes)) return c.text("That isn't a picture pantry can keep.", 400);
    if (!labels) return c.text("Reading labels isn't set up.", 502);
    const r = await send(labels.url, {
      method: "POST",
      headers: { authorization: `Bearer ${labels.secret}`, "x-barcode": code },
      body: bytes,
      signal: AbortSignal.timeout(LABEL_MS),
    }).catch(() => null);
    const said = Label.safeParse(r?.ok ? await r.json().catch(() => null) : null);
    if (!said.success)
      return c.text(
        r?.status === 429
          ? "Too many labels this minute. Try again in a moment."
          : "The PC couldn't read the label. Is it on? Or type the name.",
        502,
      );
    const l = said.data;
    lookup(code).picture = Promise.resolve({ bytes, type: "image/jpeg" });
    const thing: NewThing = {
      code,
      name: withBrand(l.name, l.brand),
      size: l.size,
      perPack: l.piecesPerPack,
      kind: l.kind,
      placeId: await placeFor(l.kind),
      picture: `/api/lookup/${code}/picture?photo=${Date.now()}`, // a new path, so the page shows the new photo
      sources: ["the label"],
      complete: l.size !== "",
    };
    return c.json(thing, 200);
  });

  app.openapi(routes.lookupPicture, async (c) => {
    const got = await lookup(c.req.valid("param").code).picture;
    if (!got) return c.text("No picture found.", 404);
    return new Response(got.bytes, {
      headers: { "content-type": got.type, "cache-control": "private, max-age=3600" },
    });
  });

  app.openapi(routes.create, async (c) => {
    const { code, name, size, perPack: pieces, placeId } = c.req.valid("json");
    if (await known(code)) throw new Refused("Grocy already knows that barcode.");
    const units = await read("/objects/quantity_units", z.array(Unit));
    const unit = (n: string) => units.find((u) => u.name.toLowerCase() === n)?.id;
    const piece = unit("piece");
    const pack = unit("pack");
    if (piece === undefined || pack === undefined)
      throw new Refused("Grocy needs the units Piece and Pack.");
    const counted = pieces > 1;
    const stockUnit = counted ? piece : pack;
    const id = await create("/objects/products", {
      name: size ? `${name} (${size})` : name, // the "(size)" ending Browse reads back
      location_id: placeId,
      qu_id_purchase: stockUnit,
      qu_id_stock: stockUnit,
      qu_id_consume: stockUnit,
      qu_id_price: stockUnit,
      default_best_before_days: -1, // never expires, like everything else in this Grocy
      default_best_before_days_after_freezing: -1,
    });
    // Counted things know how many come in a pack: a Pack-to-Piece conversion of their own (see perPack).
    if (counted)
      await create("/objects/quantity_unit_conversions", {
        product_id: id,
        from_qu_id: pack,
        to_qu_id: piece,
        factor: pieces,
      });
    await create("/objects/product_barcodes", { product_id: id, barcode: code });
    const pic = await lookup(code).picture;
    // A picture that won't save leaves the product without one; New picture on its card fixes that.
    if (pic)
      await keepPicture(change, id, pic.bytes, PICTURE_TYPES[pic.type] ?? "jpg").catch(
        (error: unknown) => console.error(`pantry: picture for ${id}: ${String(error)}`),
      );
    return c.json(await act(id, () => addOne(id, placeId)), 200);
  });
}

/**
 * `localCopy` is where the local product copies' SQLite file will be (see lookup.ts); until it exists, live
 * OpenFoodFacts stands in. `send` makes every outside call, Grocy's and the lookups'.
 */
export function makeApp(
  grocy: string,
  key: string,
  send: typeof fetch = fetch,
  localCopy?: string,
  labels?: Labels,
): OpenAPIHono {
  const app = new OpenAPIHono();
  const { call, read, change, create } = grocyCalls(grocy, key, send);
  const entries = (id: number) => read(`/stock/products/${id}/entries`, z.array(StockEntry));
  const conversions = () => read("/objects/quantity_unit_conversions", z.array(Conversion));

  async function product(id: number): Promise<Product | null> {
    const r = await call(`/objects/products/${id}`);
    if (r.status === 404 || r.status === 400) return null;
    if (!r.ok) throw new Error(`Grocy product ${id}: ${r.status}`);
    const p = GrocyProduct.parse(await r.json());
    if (!p.active) return null;
    const [rows, conv] = await Promise.all([entries(id), conversions()]);
    const pack = perPack(p, conv);
    const at = new Map<number, Entry[]>();
    for (const e of rows) at.set(e.location_id, [...(at.get(e.location_id) ?? []), e]);
    return {
      id: p.id,
      ...splitName(p.name),
      picture: pictureUrl(p),
      perPack: pack,
      places: [...at].map(([placeId, here]) => {
        const amount = round4(here.reduce((sum, e) => sum + e.amount, 0));
        return { placeId, amount, left: left(amount, pack !== null), inHand: inHand(here) };
      }),
    };
  }

  /** Runs a change, then reads the product back so the page shows what Grocy now holds. */
  async function act(id: number, steps: () => Promise<string[]>) {
    const undo = await steps();
    const now = await product(id);
    if (!now) throw new Error(`product ${id} vanished`);
    return { undo, product: now } satisfies Done;
  }
  app.onError((error, c) => {
    if (error instanceof Refused) return c.text(error.message, 409);
    console.error(`pantry: ${String(error)}`);
    return c.text(GROCY_DOWN, 502);
  });

  app.openapi(routes.home, async (c) => {
    const [products, locations, conv, inPlaces] = await Promise.all([
      read("/objects/products", z.array(GrocyProduct)),
      read("/objects/locations", z.array(Location)),
      conversions(),
      read("/objects/stock_current_locations", z.array(InPlace)),
    ]);
    const byId = new Map(products.filter((p) => p.active).map((p) => [p.id, p]));
    const things = inPlaces.flatMap((s) => {
      const p = byId.get(s.product_id);
      if (!p || s.amount <= 0) return [];
      return [
        {
          id: `${p.id}-${s.location_id}`,
          productId: p.id,
          ...splitName(p.name),
          placeId: s.location_id,
          left: left(s.amount, perPack(p, conv) !== null),
          picture: pictureUrl(p),
        },
      ];
    });
    things.sort((a, b) => a.name.localeCompare(b.name));
    const count = (id: number) => things.filter((t) => t.placeId === id).length;
    // Places with things in them first, then the empty ones; each by name, so a place stays where it was.
    const places = locations
      .map(({ id, name }) => ({ id, name }))
      .toSorted(
        (a, b) => Number(count(b.id) > 0) - Number(count(a.id) > 0) || a.name.localeCompare(b.name),
      );
    return c.json({ places, things }, 200);
  });

  app.openapi(routes.picture, async (c) => {
    const file = btoa(c.req.valid("param").file);
    // Grocy resizes; 600 px fills a two-column tile on a Pixel's screen.
    const r = await call(
      `/files/productpictures/${file}?force_serve_as=picture&best_fit_width=600&best_fit_height=600`,
    ).catch(() => null);
    if (!r?.ok) return c.text("No such picture.", 404);
    return new Response(r.body, {
      headers: {
        "content-type": r.headers.get("content-type") ?? "image/jpeg",
        "cache-control": "private, max-age=86400",
      },
    });
  });

  app.openapi(routes.product, async (c) => {
    const p = await product(c.req.valid("param").id);
    return p ? c.json(p, 200) : c.text("No such product.", 404);
  });

  /** The product a barcode belongs to, in whatever form either side wrote it. */
  async function known(code: string): Promise<Product | null> {
    const scanned = barcodeForms(code);
    const rows = await read("/objects/product_barcodes", z.array(Barcode));
    const hit = rows.find((r) => [...barcodeForms(r.barcode)].some((f) => scanned.has(f)));
    return hit ? product(hit.product_id) : null;
  }

  app.openapi(routes.barcode, async (c) => {
    const p = await known(c.req.valid("param").code);
    return p ? c.json(p, 200) : c.text(NOT_KNOWN, 404);
  });

  /** Adds one package, or a pack's worth of pieces, to a place. */
  async function addOne(id: number, placeId: number): Promise<string[]> {
    const [p, places, conv] = await Promise.all([
      read(`/objects/products/${id}`, GrocyProduct),
      read("/objects/locations", z.array(Location)),
      conversions(),
    ]);
    const place = places.find((l) => l.id === placeId);
    if (!place) throw new Refused("No such place.");
    // As the caretaker's grocy.py does: Grocy's fallback for "no default" is today, which reads overdue tomorrow.
    const days = place.is_freezer
      ? p.default_best_before_days_after_freezing
      : p.default_best_before_days;
    const body = {
      amount: perPack(p, conv) ?? 1,
      transaction_type: "purchase",
      location_id: placeId,
      ...(days ? {} : { best_before_date: NO_DUE }),
    };
    return change(`/stock/products/${id}/add`, body);
  }

  app.openapi(routes.add, async (c) => {
    const { id } = c.req.valid("param");
    const { placeId } = c.req.valid("json");
    return c.json(await act(id, () => addOne(id, placeId)), 200);
  });

  app.openapi(routes.use, async (c) => {
    const { id } = c.req.valid("param");
    const { placeId, pieces, left: target } = c.req.valid("json");
    const consume = (amount: number, extra = {}) =>
      change(`/stock/products/${id}/consume`, {
        amount: round4(amount),
        transaction_type: "consume",
        location_id: placeId,
        ...extra,
      });
    const [p, conv, all] = await Promise.all([
      read(`/objects/products/${id}`, GrocyProduct),
      conversions(),
      entries(id),
    ]);
    const here = all.filter((e) => e.location_id === placeId);
    if (here.length === 0) throw new Refused("There's none of it there.");
    const total = here.reduce((sum, e) => sum + e.amount, 0);
    if (perPack(p, conv) !== null) {
      // Counted: pieces eaten, or Gone for all of them here. No opening: the count says it all.
      if (pieces === undefined && target !== "0") throw new Refused("Say how many were eaten.");
      return c.json(await act(id, () => consume(Math.min(pieces ?? total, total))), 200);
    }
    if (target === undefined) throw new Refused("Say how much is left.");
    const plan = usePlan(here, Number(target));
    if (!plan) throw new Refused("There's already less than that left.");
    const pinned = { stock_entry_id: plan.stockId }; // Grocy's stock_entry_id is the package's stock id
    return c.json(
      await act(id, async () => [
        ...(await consume(plan.consume, pinned)),
        ...(plan.open > 0
          ? await change(`/stock/products/${id}/open`, { amount: plan.open, ...pinned })
          : []),
      ]),
      200,
    );
  });

  app.openapi(routes.move, async (c) => {
    const { id } = c.req.valid("param");
    const { from, to } = c.req.valid("json");
    if (from === to) throw new Refused("It's already there.");
    const amount = round4(
      (await entries(id)).filter((e) => e.location_id === from).reduce((s, e) => s + e.amount, 0),
    );
    if (amount === 0) throw new Refused("There's none of it there.");
    // shortcut: moves all of it at that place; move part when two of a thing live in one place and one leaves.
    const body = { amount, location_id_from: from, location_id_to: to };
    return c.json(await act(id, () => change(`/stock/products/${id}/transfer`, body)), 200);
  });

  pictureRoute(app, change, product);

  newThingRoutes(app, { read, create, change, known, act, addOne, send, localCopy, labels });

  app.openapi(routes.undo, async (c) => {
    // Grocy won't undo a booking that later ones depend on, so the newest goes first.
    for (const t of c.req.valid("json").undo.toReversed())
      await change(`/stock/transactions/${t}/undo`, {});
    return c.body(null, 204);
  });

  app.doc31("/api/openapi.json", { openapi: "3.1.0", info: { title: "pantry", version: "1" } });
  return app;
}
