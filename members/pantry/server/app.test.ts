import { describe, expect, it } from "vitest";
import { z } from "zod";
import {
  GROCY_DOWN,
  HomeSchema,
  NOT_KNOWN,
  NewThingSchema,
  ProductSchema,
  makeApp,
} from "./app.ts";
import { JPEG, web } from "./recorded.ts";

// Rows as Grocy 4.7.1 sends them (trimmed to what pantry reads, plus a field it ignores), from the real stock.
const product = (id: number, name: string, qu: number, picture: string | null, active = 1) => ({
  id,
  name,
  active,
  qu_id_stock: qu,
  picture_file_name: picture,
  default_best_before_days: -1,
  default_best_before_days_after_freezing: -1,
  tare_weight: 0,
});
const PIECE = 2;
const PACK = 3;
const PRODUCTS = [
  product(4, "Post Honeycomb (23.5 oz)", PACK, "884912484963.jpg"),
  product(7, "Hy-Vee Corn Puffs", PACK, null),
  product(10, "Hostess Cherry Cheese Danish (6 ct box, 16.5 oz)", PIECE, "888109113742.jpg"),
  product(19, "Hawaiian Punch Polar Blast (1 gal)", PACK, "014800646948.jpg"),
  product(28, "Hershey's strawberry syrup", PACK, "03431801.jpg"),
  product(99, "Retired thing", PACK, null, 0),
];
const entry = (
  product_id: number,
  location_id: number,
  amount: number,
  open = 0,
  stock_id = `s${product_id}-${location_id}`,
) => ({
  id: 1,
  product_id,
  location_id,
  amount,
  open,
  stock_id,
  best_before_date: "2999-12-31",
});
const ENTRIES = [
  entry(4, 10, 1),
  entry(7, 11, 1),
  entry(10, 10, 5),
  entry(19, 10, 0.67),
  entry(19, 11, 2),
  entry(28, 10, 0.33, 1),
  entry(99, 10, 1),
];
const GET: Record<string, unknown> = {
  "/objects/products": PRODUCTS,
  "/objects/locations": [
    { id: 5, name: "Bedroom Freezer", is_freezer: 1 },
    { id: 10, name: "Bedroom Cupboard", is_freezer: 0 },
    { id: 11, name: "Kitchen Cupboard", is_freezer: 0 },
  ],
  "/objects/quantity_unit_conversions": [
    { id: 1, product_id: 28, from_qu_id: PIECE, to_qu_id: PACK, factor: 1 },
    { id: 3, product_id: 10, from_qu_id: PACK, to_qu_id: PIECE, factor: 6 },
    { id: 4, product_id: 10, from_qu_id: PIECE, to_qu_id: PACK, factor: 0.1667 },
  ],
  "/objects/stock_current_locations": [
    ...new Map(ENTRIES.map((e) => [`${e.product_id}-${e.location_id}`, e])).values(),
  ].map((e) => ({ id: 1, product_id: e.product_id, location_id: e.location_id, amount: e.amount })),
  "/objects/quantity_units": [
    { id: 2, name: "Piece", name_plural: "Pieces" },
    { id: 3, name: "Pack", name_plural: "Packs" },
  ],
  "/objects/product_barcodes": [
    { id: 1, product_id: 4, barcode: "884912484963", amount: 1 },
    { id: 2, product_id: 28, barcode: "03431801", amount: 1 },
  ],
};

type Call = { method: string; path: string; key: string | null; body: unknown };

/** `pc`: switchboard's label reader on the PC, faked; without it labels aren't set up. */
function grocy(
  reply?: (call: Call) => Response | Error | undefined,
  pc?: (init: RequestInit | undefined) => Response | Error,
) {
  const calls: Call[] = [];
  const made: ReturnType<typeof product>[] = []; // products created through pantry
  let t = 0;
  const fake = (call: Call): Response => {
    if (call.method === "PUT") return new Response(null, { status: 204 });
    if (call.method === "POST" && call.path.startsWith("/objects/")) {
      const id = 40 + calls.length;
      const body = z.object({ name: z.string(), qu_id_stock: z.number() }).safeParse(call.body);
      if (call.path === "/objects/products" && body.success)
        made.push(product(id, body.data.name, body.data.qu_id_stock, null));
      return Response.json({ created_object_id: id });
    }
    if (call.method === "POST")
      return call.path.endsWith("/undo")
        ? new Response(null, { status: 204 })
        : Response.json([{ id: 1, transaction_id: `t${++t}` }]);
    const one = /^\/objects\/products\/(?<id>\d+)$/u.exec(call.path)?.groups?.["id"];
    if (one) {
      const p = [...PRODUCTS, ...made].find((x) => x.id === Number(one));
      return p ? Response.json(p) : Response.json({ error_message: "nope" }, { status: 400 });
    }
    const of = /^\/stock\/products\/(?<id>\d+)\/entries$/u.exec(call.path)?.groups?.["id"];
    if (of) return Response.json(ENTRIES.filter((e) => e.product_id === Number(of)));
    return call.path in GET ? Response.json(GET[call.path]) : new Response("", { status: 404 });
  };
  const outside = web();
  const send: typeof fetch = async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input.toString());
    if (url.host === "pc:8791" && pc) {
      const r = pc(init);
      return r instanceof Error ? Promise.reject(r) : r;
    }
    if (url.host !== "grocy:8093") return outside(input, init);
    const call = {
      method: init?.method ?? "GET",
      path: url.pathname.replace(/^\/api/u, "") + url.search,
      key: new Headers(init?.headers).get("grocy-api-key"),
      body:
        init?.body instanceof ArrayBuffer
          ? { bytes: Array.from(new Uint8Array(init.body, 0, 3)), length: init.body.byteLength }
          : init?.body
            ? (JSON.parse(await new Response(init.body).text()) as unknown)
            : undefined,
    };
    calls.push(call);
    const r = reply?.(call) ?? fake(call);
    return r instanceof Error ? Promise.reject(r) : r;
  };
  const labels = pc ? { url: "http://pc:8791/label", secret: "l4bel" } : undefined;
  const app = makeApp("http://grocy:8093", "k3y", send, undefined, labels);
  const post = (path: string, body: unknown) =>
    app.request(path, {
      method: "POST",
      body: JSON.stringify(body),
      headers: { "content-type": "application/json" },
    });
  return {
    calls,
    app,
    post,
    changes: () =>
      calls.filter((c) => c.method === "POST").map(({ path, body }) => ({ path, body })),
  };
}

describe("the home screen's data", () => {
  it("reads Grocy with pantry's key and lists what is where, places with things first", async () => {
    const { calls, app } = grocy();
    const r = await app.request("/api/home");
    expect(r.status).toBe(200);
    const home = HomeSchema.parse(await r.json());
    expect(home.places.map((p) => p.name)).toEqual([
      "Bedroom Cupboard",
      "Kitchen Cupboard",
      "Bedroom Freezer",
    ]);
    expect(home.things.map((t) => [t.id, t.name, t.size, t.left, t.picture])).toEqual([
      ["19-10", "Hawaiian Punch Polar Blast", "1 gal", "¾ left", "/api/pictures/014800646948.jpg"],
      ["19-11", "Hawaiian Punch Polar Blast", "1 gal", "×2", "/api/pictures/014800646948.jpg"],
      ["28-10", "Hershey's strawberry syrup", "", "¼ left", "/api/pictures/03431801.jpg"],
      [
        "10-10",
        "Hostess Cherry Cheese Danish",
        "6 ct box, 16.5 oz",
        "5 left",
        "/api/pictures/888109113742.jpg",
      ],
      ["7-11", "Hy-Vee Corn Puffs", "", "", null],
      ["4-10", "Post Honeycomb", "23.5 oz", "", "/api/pictures/884912484963.jpg"],
    ]);
    expect(calls.every((c) => c.key === "k3y" && c.path.startsWith("/objects/"))).toBe(true);
  });

  it("says Grocy didn't answer when it is down, refuses the key, or answers nonsense", async () => {
    for (const down of [
      () => new TypeError("fetch failed"),
      () => Response.json({ nonsense: true }),
      () => new Response("", { status: 401 }),
    ]) {
      const r = await grocy(down).app.request("/api/home");
      expect([r.status, await r.text()]).toEqual([502, GROCY_DOWN]);
    }
  });
});

describe("one product", () => {
  it("says where it is, how much is left, what's in hand, and how many pieces make a pack", async () => {
    const { app } = grocy();
    const punch = ProductSchema.parse(await (await app.request("/api/products/19")).json());
    expect(punch).toEqual({
      id: 19,
      name: "Hawaiian Punch Polar Blast",
      size: "1 gal",
      picture: "/api/pictures/014800646948.jpg",
      perPack: null,
      places: [
        { placeId: 10, amount: 0.67, left: "¾ left", inHand: 0.67 },
        { placeId: 11, amount: 2, left: "×2", inHand: 1 },
      ],
    });
    const danish = ProductSchema.parse(await (await app.request("/api/products/10")).json());
    expect([danish.perPack, danish.places[0]?.left]).toEqual([6, "5 left"]);
    expect((await app.request("/api/products/99")).status).toBe(404); // inactive
    expect((await app.request("/api/products/12345")).status).toBe(404);
  });

  it("is found by any form of its barcode, and an unknown one is not known yet", async () => {
    const { app } = grocy();
    const byEan = await app.request("/api/barcodes/0884912484963");
    expect(ProductSchema.parse(await byEan.json()).id).toBe(4);
    const syrup = await app.request("/api/barcodes/034000003181"); // the UPC-A the syrup's UPC-E stands for
    expect(ProductSchema.parse(await syrup.json()).id).toBe(28);
    const unknown = await app.request("/api/barcodes/041196010923");
    expect([unknown.status, await unknown.text()]).toEqual([404, NOT_KNOWN]);
    expect((await app.request("/api/barcodes/https%3A%2F%2Fqr.link")).status).toBe(400);
  });
});

describe("changes", () => {
  it("adds a package to a place, never due, and answers with what undoes it", async () => {
    const { post, changes } = grocy();
    const r = await post("/api/products/4/add", { placeId: 11 });
    expect(r.status).toBe(200);
    expect(await r.json()).toMatchObject({ undo: ["t1"] });
    expect(changes()).toEqual([
      {
        path: "/stock/products/4/add",
        body: { amount: 1, transaction_type: "purchase", location_id: 11 },
      },
    ]);
  });

  it("adds a pack's worth of pieces for a counted product", async () => {
    const { post, changes } = grocy();
    await post("/api/products/10/add", { placeId: 10 });
    expect(changes()[0]?.body).toMatchObject({ amount: 6 });
  });

  it("¾ left on a sealed package uses a quarter of that package, then opens the rest, in that order", async () => {
    const { post, changes } = grocy();
    const r = await post("/api/products/19/use", { placeId: 11, left: "0.75" });
    expect(await r.json()).toMatchObject({ undo: ["t1", "t2"] });
    expect(changes()).toEqual([
      {
        path: "/stock/products/19/consume",
        body: {
          amount: 0.25,
          transaction_type: "consume",
          location_id: 11,
          stock_entry_id: "s19-11",
        },
      },
      { path: "/stock/products/19/open", body: { amount: 0.75, stock_entry_id: "s19-11" } },
    ]);
  });

  it("Gone on an opened package uses what's left of it, without opening anything", async () => {
    const { post, changes } = grocy();
    await post("/api/products/28/use", { placeId: 10, left: "0" });
    expect(changes()).toEqual([
      {
        path: "/stock/products/28/consume",
        body: {
          amount: 0.33,
          transaction_type: "consume",
          location_id: 10,
          stock_entry_id: "s28-10",
        },
      },
    ]);
  });

  it("pieces eaten are consumed as they are, and Gone takes all of them there", async () => {
    const { post, changes } = grocy();
    await post("/api/products/10/use", { placeId: 10, pieces: 2 });
    await post("/api/products/10/use", { placeId: 10, left: "0" });
    expect(changes().map((c) => c.body)).toEqual([
      { amount: 2, transaction_type: "consume", location_id: 10 },
      { amount: 5, transaction_type: "consume", location_id: 10 },
    ]);
  });

  it("refuses what can't be done, without asking Grocy to change anything", async () => {
    const { post, changes } = grocy();
    const more = await post("/api/products/28/use", { placeId: 10, left: "0.5" }); // only ¼ is left
    expect([more.status, await more.text()]).toEqual([409, "There's already less than that left."]);
    expect((await post("/api/products/28/use", { placeId: 11, left: "0" })).status).toBe(409); // none there
    expect((await post("/api/products/19/move", { from: 10, to: 10 })).status).toBe(409);
    expect((await post("/api/products/4/add", { placeId: 77 })).status).toBe(409);
    expect((await post("/api/products/4/use", { placeId: 10, left: "0.3" })).status).toBe(400);
    expect(changes()).toEqual([]);
  });

  it("moves all of it at one place to another", async () => {
    const { post, changes } = grocy();
    await post("/api/products/19/move", { from: 11, to: 5 });
    expect(changes()).toEqual([
      {
        path: "/stock/products/19/transfer",
        body: { amount: 2, location_id_from: 11, location_id_to: 5 },
      },
    ]);
  });

  it("passes on what Grocy says when it refuses", async () => {
    const { post } = grocy((c) =>
      c.method === "POST"
        ? Response.json({ error_message: "Product can't be opened" }, { status: 400 })
        : undefined,
    );
    const r = await post("/api/products/19/use", { placeId: 11, left: "0.5" });
    expect([r.status, await r.text()]).toEqual([409, "Product can't be opened"]);
  });

  it("undoes newest first", async () => {
    const { post, changes } = grocy();
    expect((await post("/api/undo", { undo: ["t1", "t2"] })).status).toBe(204);
    expect(changes().map((c) => c.path)).toEqual([
      "/stock/transactions/t2/undo",
      "/stock/transactions/t1/undo",
    ]);
    expect((await post("/api/undo", { undo: ["../x"] })).status).toBe(400);
  });
});

describe("pictures", () => {
  it("fetches a product picture from Grocy, resized, and lets the phone keep it", async () => {
    const { calls, app } = grocy(
      () => new Response("jpeg bytes", { headers: { "content-type": "image/jpeg" } }),
    );
    const r = await app.request("/api/pictures/884912484963.jpg");
    expect([r.status, r.headers.get("content-type"), await r.text()]).toEqual([
      200,
      "image/jpeg",
      "jpeg bytes",
    ]);
    expect(r.headers.get("cache-control")).toBe("private, max-age=86400");
    expect(calls[0]?.path).toBe(
      `/files/productpictures/${btoa("884912484963.jpg")}?force_serve_as=picture&best_fit_width=600&best_fit_height=600`,
    );
    expect(calls[0]?.key).toBe("k3y");
  });

  it("refuses a name that isn't a plain file name, without asking Grocy", async () => {
    const { calls, app } = grocy();
    expect((await app.request("/api/pictures/..%2F..%2Fdb.sqlite")).status).toBe(400);
    expect((await app.request("/api/pictures/a%20b.jpg")).status).toBe(400);
    expect(calls).toEqual([]);
  });

  it("answers 404 when Grocy has no such picture or is down", async () => {
    expect(
      (await grocy(() => new Response("", { status: 404 })).app.request("/api/pictures/x.jpg"))
        .status,
    ).toBe(404);
    expect(
      (await grocy(() => new TypeError("down")).app.request("/api/pictures/x.jpg")).status,
    ).toBe(404);
  });

  it("keeps a new picture under a fresh name, points the product at it, and answers with the product", async () => {
    const { calls, app } = grocy();
    const photo = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2]);
    const put = (id: number, body: Uint8Array) =>
      app.request(`/api/products/${id}/picture`, {
        method: "PUT",
        body,
        headers: { "content-type": "image/jpeg" },
      });
    const r = await put(4, photo);
    expect(r.status).toBe(200);
    expect(ProductSchema.parse(await r.json()).id).toBe(4);
    const [file, point] = calls.filter((c) => c.method === "PUT");
    const name = atob(file?.path.replace("/files/productpictures/", "") ?? "");
    expect(name).toMatch(/^pantry-4-\d+\.jpg$/u);
    expect(file?.body).toEqual({ bytes: [0xff, 0xd8, 0xff], length: 6 });
    expect(point).toMatchObject({ path: "/objects/products/4", body: { picture_file_name: name } });
  });

  it("refuses something that isn't a JPEG, and a product that doesn't exist, without changing Grocy", async () => {
    const { calls, app } = grocy();
    const put = (id: number, body: Uint8Array) =>
      app.request(`/api/products/${id}/picture`, { method: "PUT", body });
    expect((await put(4, new TextEncoder().encode("<svg>"))).status).toBe(400);
    expect((await put(77, new Uint8Array([0xff, 0xd8, 0xff]))).status).toBe(404);
    expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
  });
});

describe("a new thing", () => {
  it("is looked up and filled in: brand first, pieces in a pack, the kind and where that kind already is", async () => {
    const { app } = grocy();
    const syrup = NewThingSchema.parse(
      await (await app.request("/api/lookup/034000003181")).json(),
    );
    expect(syrup).toEqual({
      code: "034000003181",
      name: "Hershey's Syrup Delicious Strawberry Flavor",
      size: "22 oz",
      perPack: null,
      kind: "cupboard",
      placeId: 10, // the cupboard holding the most things
      picture: "/api/lookup/034000003181/picture",
      sources: ["OpenFoodFacts"],
      complete: true,
    });
    const pic = await app.request("/api/lookup/034000003181/picture");
    expect([pic.status, pic.headers.get("content-type")]).toEqual([200, "image/jpeg"]);
    const danish = NewThingSchema.parse(
      await (await app.request("/api/lookup/888109113742")).json(),
    );
    expect([danish.name, danish.complete]).toEqual(["Hostess Danish snack cakes 4.79", false]);
    const nobody = NewThingSchema.parse(
      await (await app.request("/api/lookup/850069209605")).json(),
    );
    expect([nobody.name, nobody.picture, nobody.sources]).toEqual(["", null, []]);
    expect((await app.request("/api/lookup/850069209605/picture")).status).toBe(404);
  });

  it("is made in Grocy: product (never due), pack conversion, barcode and picture, then one is added", async () => {
    const { post, calls } = grocy();
    const r = await post("/api/new", {
      code: "888109113742",
      name: "Hostess Cherry Cheese Danish",
      size: "6 ct box",
      perPack: 6,
      placeId: 10,
    });
    expect(r.status).toBe(200);
    const writes = calls
      .filter((c) => c.method !== "GET")
      .map(({ method, path, body }) => ({ method, path, body }));
    expect(writes[0]).toEqual({
      method: "POST",
      path: "/objects/products",
      body: {
        name: "Hostess Cherry Cheese Danish (6 ct box)",
        location_id: 10,
        qu_id_purchase: 2,
        qu_id_stock: 2,
        qu_id_consume: 2,
        qu_id_price: 2,
        default_best_before_days: -1,
        default_best_before_days_after_freezing: -1,
      },
    });
    const id = z.object({ product_id: z.number() }).parse(writes[1]?.body).product_id;
    expect(
      writes
        .slice(1)
        .map((w) => [w.method, w.path.replace(/(?<=productpictures\/)[^/?]+/u, "<name>")]),
    ).toEqual([
      ["POST", "/objects/quantity_unit_conversions"],
      ["POST", "/objects/product_barcodes"],
      ["PUT", "/files/productpictures/<name>"],
      ["PUT", `/objects/products/${id}`],
      ["POST", `/stock/products/${id}/add`],
    ]);
    expect(writes[1]?.body).toEqual({ product_id: id, from_qu_id: 3, to_qu_id: 2, factor: 6 });
    expect(writes[2]?.body).toEqual({ product_id: id, barcode: "888109113742" });
    expect(writes[3]?.body).toEqual({ bytes: Array.from(JPEG.slice(0, 3)), length: JPEG.length });
  });

  it("is one package when it isn't counted, and a barcode Grocy knows is refused", async () => {
    const { post, calls } = grocy();
    await post("/api/new", {
      code: "850069209605",
      name: "Spellbound Cotton Candy",
      size: "",
      perPack: 1,
      placeId: 11,
    });
    const made = calls.find((c) => c.path === "/objects/products" && c.method === "POST");
    expect(made?.body).toMatchObject({ name: "Spellbound Cotton Candy", qu_id_stock: 3 });
    expect(
      calls.some((c) => c.path === "/objects/quantity_unit_conversions" && c.method === "POST"),
    ).toBe(false);
    expect(calls.some((c) => c.path.startsWith("/files/"))).toBe(false); // nobody had a picture
    const again = await post("/api/new", {
      code: "0884912484963",
      name: "Honeycomb",
      size: "",
      perPack: 1,
      placeId: 10,
    });
    expect([again.status, await again.text()]).toEqual([409, "Grocy already knows that barcode."]);
  });

  it("is read from a photo of its label on the PC, and the photo becomes its picture", async () => {
    const asked: unknown[] = [];
    const { app, post, calls } = grocy(undefined, (init) => {
      const h = new Headers(init?.headers);
      const body = init?.body instanceof ArrayBuffer ? init.body.byteLength : null;
      asked.push([h.get("authorization"), h.get("x-barcode"), body]);
      return Response.json({
        name: "Fairy Tale Cotton Candy",
        brand: "Spellbound",
        size: "3 oz",
        piecesPerPack: 1,
        kind: "cupboard",
      });
    });
    const photo = (body: Uint8Array) =>
      app.request("/api/lookup/850069209605/label", {
        method: "POST",
        body,
        headers: { "content-type": "image/jpeg" },
      });
    expect((await photo(new Uint8Array([1, 2, 3]))).status).toBe(400);
    expect(asked).toEqual([]);
    const thing = NewThingSchema.parse(await (await photo(JPEG)).json());
    expect(thing).toMatchObject({
      name: "Spellbound Fairy Tale Cotton Candy",
      size: "3 oz",
      perPack: 1,
      kind: "cupboard",
      placeId: 10,
      sources: ["the label"],
      complete: true,
    });
    expect(asked).toEqual([["Bearer l4bel", "850069209605", JPEG.length]]);
    const pic = await app.request(thing.picture ?? "");
    expect(new Uint8Array(await pic.arrayBuffer())).toEqual(JPEG);
    await post("/api/new", {
      code: thing.code,
      name: thing.name,
      size: "3 oz",
      perPack: 1,
      placeId: 11,
    });
    const kept = calls.find((c) => c.path.startsWith("/files/productpictures/"));
    expect(kept?.body).toEqual({ bytes: Array.from(JPEG.slice(0, 3)), length: JPEG.length });
  });

  it("says why when the label can't be read, and asks nothing when labels aren't set up", async () => {
    const said = async (pc?: () => Response | Error) => {
      const { app } = grocy(undefined, pc);
      const r = await app.request("/api/lookup/850069209605/label", { method: "POST", body: JPEG });
      return [r.status, await r.text()];
    };
    const off = "The PC couldn't read the label. Is it on? Or type the name.";
    expect(await said(() => new Response("Couldn't read the label", { status: 502 }))).toEqual([
      502,
      off,
    ]);
    expect(await said(() => new TypeError("fetch failed"))).toEqual([502, off]);
    expect(await said(() => Response.json({ name: "half an answer" }))).toEqual([502, off]);
    expect(await said(() => new Response("", { status: 429 }))).toEqual([
      502,
      "Too many labels this minute. Try again in a moment.",
    ]);
    expect(await said()).toEqual([502, "Reading labels isn't set up."]);
  });
});
