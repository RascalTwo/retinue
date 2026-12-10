// The outside world as it answered on 2026-11-26: OpenFoodFacts v3 and UPCitemdb replies recorded in ./recorded,
// and a picture host. Anything else is an error, so a test can't reach the internet by accident.
import { readFileSync } from "node:fs";

export const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3]);
const file = (name: string) =>
  JSON.parse(readFileSync(new URL(`recorded/${name}`, import.meta.url), "utf8")) as unknown;

/** Answers OFF and UPCitemdb from the recordings (unknown codes: OFF's 404, UPCitemdb's empty list). */
export function web(asked: string[] = []): typeof fetch {
  return (input) => {
    const url = new URL(input instanceof Request ? input.url : input.toString());
    asked.push(url.host + url.pathname + url.search);
    const off = /^\/api\/v3\/product\/(?<c>\d+)$/u.exec(url.pathname)?.groups?.["c"];
    if (url.host === "world.openfoodfacts.org" && off) {
      try {
        const body = file(`off-${off}.json`);
        return Promise.resolve(
          Response.json(body, { status: off === "0850069209605" ? 404 : 200 }),
        );
      } catch {
        return Promise.resolve(Response.json(file("off-0850069209605.json"), { status: 404 }));
      }
    }
    if (url.host === "api.upcitemdb.com") {
      const upc = url.searchParams.get("upc") ?? "";
      try {
        return Promise.resolve(Response.json(file(`upcitemdb-${upc}.json`)));
      } catch {
        return Promise.resolve(Response.json(file("upcitemdb-850069209605.json")));
      }
    }
    if (url.host === "images.openfoodfacts.org" || url.host === "target.scene7.com")
      return Promise.resolve(new Response(JPEG, { headers: { "content-type": "image/jpeg" } }));
    return Promise.reject(new TypeError(`no network in tests: ${url.href}`));
  };
}
