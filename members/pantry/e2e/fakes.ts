// The page's server, faked for journeys: the home data, two products, their barcodes, and every change recorded.
import type { Page, Route } from "@playwright/test";

declare global {
  interface Window {
    torch?: unknown[]; // what fakeTorch's flashlight was asked to do
  }
}
import type { Home, NewThing, Product } from "../server/app.ts";

export const SECRET = "s3cret";
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);
export const HOME: Home = {
  places: [
    { id: 10, name: "Bedroom Cupboard" },
    { id: 11, name: "Kitchen Cupboard" },
    { id: 5, name: "Bedroom Freezer" },
  ],
  things: [
    {
      productId: 19,
      id: "19-10",
      name: "Hawaiian Punch Polar Blast",
      size: "1 gal",
      placeId: 10,
      left: "¾ left",
      picture: "/api/pictures/punch.jpg",
    },
    {
      productId: 10,
      id: "10-10",
      name: "Hostess Cherry Cheese Danish",
      size: "6 ct box",
      placeId: 10,
      left: "5 left",
      picture: "/api/pictures/danish.jpg",
    },
    {
      productId: 5,
      id: "5-10",
      name: "Post Fruity Pebbles",
      size: "19.5 oz",
      placeId: 10,
      left: "",
      picture: "/api/pictures/pebbles.jpg",
    },
    {
      productId: 22,
      id: "22-11",
      name: "Spellbound Cotton Candy",
      size: "tub",
      placeId: 11,
      left: "",
      picture: null,
    },
  ],
};

export async function fakeServer(
  page: Page,
  home: () => { status: number; body: string } = () => ({
    status: 200,
    body: JSON.stringify(HOME),
  }),
): Promise<{
  pictureAuth: (string | null)[];
  posts: { path: string; body: unknown }[];
  pictures: { path: string; type: string; jpeg: boolean }[];
}> {
  const pictureAuth: (string | null)[] = [];
  const posts: { path: string; body: unknown }[] = [];
  const pictures: { path: string; type: string; jpeg: boolean }[] = [];
  await page.route("**/api/**", (route) => {
    const request = route.request();
    const auth = request.headers()["authorization"] ?? null;
    if (auth !== `Bearer ${SECRET}`) return route.fulfill({ status: 401, body: "Refused" });
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/pictures/")) {
      pictureAuth.push(auth);
      return route.fulfill({ status: 200, contentType: "image/png", body: PNG });
    }
    if (request.method() === "PUT") return newPicture(route, path, pictures);
    if (request.method() === "POST") {
      posts.push({ path, body: request.postDataJSON() as unknown });
      if (path === "/api/undo") return route.fulfill({ status: 204 });
      const id = Number(/\/api\/products\/(?<id>\d+)\//u.exec(path)?.groups?.["id"]);
      return route.fulfill({ json: { undo: [`t${posts.length}`], product: PRODUCTS[id] } });
    }
    const id = /^\/api\/products\/(?<id>\d+)$/u.exec(path)?.groups?.["id"];
    const code = /^\/api\/barcodes\/(?<code>\d+)$/u.exec(path)?.groups?.["code"];
    const found = id ? PRODUCTS[Number(id)] : code ? PRODUCTS[BARCODES[code] ?? 0] : undefined;
    if (id || code)
      return found
        ? route.fulfill({ json: found })
        : route.fulfill({ status: 404, body: "Not known yet." });
    const r = home();
    return route.fulfill({
      status: r.status,
      contentType: r.status === 200 ? "application/json" : "text/plain",
      body: r.body,
    });
  });
  // New things: what pantry's lookups fill in, the picture it would get, and making it.
  await page.route(/\/api\/(?:lookup\/|new$)/u, (route) => {
    if (route.request().headers()["authorization"] !== `Bearer ${SECRET}`)
      return route.fulfill({ status: 401, body: "Refused" });
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/new") {
      posts.push({ path, body: route.request().postDataJSON() as unknown });
      return route.fulfill({ json: { undo: ["t1"], product: SOUP } });
    }
    if (path.endsWith("/picture")) return route.fulfill({ contentType: "image/png", body: PNG });
    return route.fulfill({ json: { ...LOOKED_UP, code: path.split("/").at(-1) } });
  });
  return { pictureAuth, posts, pictures };
}

/** A new picture: recorded, and the product answered with it. */
function newPicture(
  route: Route,
  path: string,
  pictures: { path: string; type: string; jpeg: boolean }[],
) {
  const request = route.request();
  pictures.push({
    path,
    type: request.headers()["content-type"] ?? "",
    jpeg:
      request
        .postDataBuffer()
        ?.subarray(0, 3)
        .equals(Buffer.from([0xff, 0xd8, 0xff])) ?? false,
  });
  const id = Number(/\/api\/products\/(?<id>\d+)\//u.exec(path)?.groups?.["id"]);
  return route.fulfill({ json: { ...PRODUCTS[id], picture: `/api/pictures/new-${id}.jpg` } });
}

export const signIn = (page: Page): Promise<unknown> =>
  page.addInitScript((s) => localStorage.setItem("pantry-secret", s), SECRET);

export const PRODUCTS: Record<number, Product> = {
  19: {
    id: 19,
    name: "Hawaiian Punch Polar Blast",
    size: "1 gal",
    picture: "/api/pictures/punch.jpg",
    perPack: null,
    places: [
      { placeId: 10, amount: 0.67, left: "¾ left", inHand: 0.67 },
      { placeId: 11, amount: 2, left: "×2", inHand: 1 },
    ],
  },
  10: {
    id: 10,
    name: "Hostess Cherry Cheese Danish",
    size: "6 ct box",
    picture: "/api/pictures/danish.jpg",
    perPack: 6,
    places: [{ placeId: 10, amount: 5, left: "5 left", inHand: 1 }],
  },
};
/** An unknown barcode, as pantry's lookups fill it in (the prototype's soup). */
export const LOOKED_UP: NewThing = {
  code: "",
  name: "Progresso Chicken Noodle Soup",
  size: "19 oz",
  perPack: null,
  kind: "cupboard",
  placeId: 11,
  picture: "/api/lookup/041196010923/picture",
  sources: ["OpenFoodFacts"],
  complete: true,
};
const SOUP: Product = {
  id: 50,
  name: "Progresso Chicken Noodle Soup",
  size: "4 ct",
  picture: "/api/pictures/soup.jpg",
  perPack: 4,
  places: [{ placeId: 11, amount: 4, left: "4 left", inHand: 1 }],
};
export const BARCODES: Record<string, number> = { "014800646948": 19, "888109113742": 10 };

/** A stand-in for the phone's BarcodeDetector: it "sees" whatever code the page's data-code holds. */
export const fakeReader = (page: Page): Promise<unknown> =>
  page.addInitScript(() => {
    Object.defineProperty(window, "BarcodeDetector", {
      value: class {
        public static getSupportedFormats() {
          return Promise.resolve(["ean_13", "upc_a", "upc_e", "ean_8", "qr_code"]);
        }
        // oxlint-disable-next-line class-methods-use-this -- the real one's method, so it must be one here
        public detect() {
          const code = document.documentElement.dataset["code"] ?? "";
          return Promise.resolve(code ? [{ rawValue: code, format: "upc_a" }] : []);
        }
      },
    });
  });
export const show = (page: Page, code: string): Promise<void> =>
  page.evaluate((c) => {
    document.documentElement.dataset["code"] = c;
  }, code);

/** A camera with a flashlight (Chromium's fake camera has none); what it was asked to do is in window.torch. */
export const fakeTorch = (page: Page): Promise<unknown> =>
  page.addInitScript(() => {
    const asked: unknown[] = [];
    window.torch = asked;
    MediaStreamTrack.prototype.getSettings = () => ({ torch: asked.at(-1) === true });
    MediaStreamTrack.prototype.applyConstraints = (c) => {
      asked.push(c?.advanced?.[0]?.torch);
      return Promise.resolve();
    };
  });
