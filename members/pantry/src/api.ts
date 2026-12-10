// The page's calls to its server. Every /api call carries the secret; the door refuses it otherwise.
import type { Done, Home, NewThing, Product } from "../server/app.ts";

export type { Done, Home, NewThing, Product };
export type Thing = Home["things"][number];

/** localStorage: the place last added to or moved to, suggested first next time. */
export const LAST_PLACE = "pantry-last-place";

export class Refused extends Error {
  public constructor() {
    super("The secret was refused.");
  }
}

async function call(path: string, secret: string, body?: unknown): Promise<Response> {
  const r = await fetch(path, {
    headers: { authorization: `Bearer ${secret}`, "content-type": "application/json" },
    ...(body === undefined ? {} : { method: "POST", body: JSON.stringify(body) }),
  });
  if (r.status === 401) throw new Refused();
  if (!r.ok && r.status !== 404)
    throw new Error((await r.text()) || `Pantry answered ${r.status}.`);
  return r;
}

async function json<T>(path: string, secret: string, body?: unknown): Promise<T | null> {
  const r = await call(path, secret, body);
  if (r.status === 404) return null;
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- pantry's own server, typed by the same schema
  return (await r.json()) as T;
}

export async function getHome(secret: string): Promise<Home> {
  const home = await json<Home>("/api/home", secret);
  if (!home) throw new Error("Pantry answered 404.");
  return home;
}

export const getProduct = (id: number, secret: string): Promise<Product | null> =>
  json<Product>(`/api/products/${id}`, secret);
/** The product a barcode belongs to, or null when it isn't known yet. */
export const byBarcode = (code: string, secret: string): Promise<Product | null> =>
  json<Product>(`/api/barcodes/${code}`, secret);

/** What a barcode Grocy doesn't know is, filled in by pantry's lookups. */
export async function lookUp(code: string, secret: string): Promise<NewThing> {
  const thing = await json<NewThing>(`/api/lookup/${code}`, secret);
  if (!thing) throw new Error("Pantry answered 404.");
  return thing;
}

/** Makes the confirmed new thing in Grocy and adds one of it to a place. */
export async function makeNew(
  body: { code: string; name: string; size: string; perPack: number; placeId: number },
  secret: string,
): Promise<Done> {
  const done = await json<Done>("/api/new", secret, body);
  if (!done) throw new Error("Pantry answered 404.");
  return done;
}

export type Change =
  | { kind: "add"; placeId: number }
  | { kind: "use"; placeId: number; pieces?: number; left?: "0.75" | "0.5" | "0.25" | "0" }
  | { kind: "move"; from: number; to: number };

export async function change(
  productId: number,
  { kind, ...body }: Change,
  secret: string,
): Promise<Done> {
  const done = await json<Done>(`/api/products/${productId}/${kind}`, secret, body);
  if (!done) throw new Error("Pantry doesn't know that product.");
  return done;
}

/** A photo, shrunk to a phone-tile JPEG and sent, so it uploads in a moment. Answers pantry's JSON. */
async function sendPhoto(
  path: string,
  method: string,
  photo: Blob,
  secret: string,
): Promise<unknown> {
  const bitmap = await createImageBitmap(photo); // turned the way the photo was taken
  const scale = Math.min(1, 1200 / Math.max(bitmap.width, bitmap.height));
  const canvas = new OffscreenCanvas(
    Math.round(bitmap.width * scale),
    Math.round(bitmap.height * scale),
  );
  canvas.getContext("2d")?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const jpeg = await canvas.convertToBlob({ type: "image/jpeg", quality: 0.85 });
  const r = await fetch(path, {
    method,
    headers: { authorization: `Bearer ${secret}`, "content-type": "image/jpeg" },
    body: jpeg,
  });
  if (r.status === 401) throw new Refused();
  if (!r.ok) throw new Error((await r.text()) || `Pantry answered ${r.status}.`);
  const answer: unknown = await r.json();
  return answer;
}

/** Gives a product a new picture. */
export async function newPicture(productId: number, photo: Blob, secret: string): Promise<Product> {
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- pantry's own server, typed by the same schema
  return (await sendPhoto(`/api/products/${productId}/picture`, "PUT", photo, secret)) as Product;
}

/** A new thing filled in from a photo of its label; the photo becomes its picture. */
export async function readLabel(code: string, photo: Blob, secret: string): Promise<NewThing> {
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- pantry's own server, typed by the same schema
  return (await sendPhoto(`/api/lookup/${code}/label`, "POST", photo, secret)) as NewThing;
}

export async function undo(transactions: string[], secret: string): Promise<void> {
  await call("/api/undo", secret, { undo: transactions });
}

// <img> can't send the secret, so a picture is fetched with it and shown as a blob URL, once per page load.
const pictures = new Map<string, Promise<string>>();
export function picture(path: string, secret: string): Promise<string> {
  let p = pictures.get(path);
  if (!p) {
    p = call(path, secret).then(async (r) => {
      if (!r.ok) throw new Error("no picture");
      return URL.createObjectURL(await r.blob());
    });
    p.catch(() => pictures.delete(path)); // a failed one is tried again next time it's shown
    pictures.set(path, p);
  }
  return p;
}
