// concierge's server: the phone page, and the door to switchboard on the PC. Caddy checks the secret before
// anything reaches here (compose.yaml); switchboard checks it again. Nothing is stored: switchboard holds the truth.
import { OpenAPIHono, createRoute, z } from "@hono/zod-openapi";
import type { Context } from "hono";

// The watch app's routes, unchanged, plus what only the phone uses: history, photos and videos.
export const FORWARDED = [
  "/voice",
  "/audio",
  "/latest",
  "/sessions",
  "/chat",
  "/history",
  "/media",
  "/media/remove",
] as const;
const MEDIA_HEADERS = ["x-media-id", "x-media-offset", "x-media-size"] as const;
export const OFFLINE = "PC offline, not sent"; // with a 200: the watch shows only a 2xx body

const StatusSchema = z.object({
  pc: z.enum(["up", "down"]),
  mac: z.enum(["awake", "asleep", "unknown"]),
});
export type Status = z.infer<typeof StatusSchema>;

const statusRoute = createRoute({
  method: "post",
  path: "/status",
  summary: "Which machine is down",
  responses: {
    200: { content: { "application/json": { schema: StatusSchema } }, description: "PC and Mac" },
  },
});

export function makeApp(upstream: string, send: typeof fetch = fetch): OpenAPIHono {
  const app = new OpenAPIHono();

  async function forward(c: Context, path: string, timeoutMs: number): Promise<Response> {
    return send(upstream + path, {
      method: "POST",
      headers: {
        authorization: c.req.header("authorization") ?? "",
        "content-type": c.req.header("content-type") ?? "application/octet-stream",
        ...Object.fromEntries(
          MEDIA_HEADERS.flatMap((h) => {
            const value = c.req.header(h);
            return value === undefined ? [] : [[h, value]];
          }),
        ),
      },
      body: await c.req.arrayBuffer(),
      signal: AbortSignal.timeout(timeoutMs),
    });
  }

  for (const path of FORWARDED) {
    app.post(path, async (c) => {
      try {
        const r = await forward(c, path, 150_000);
        return new Response(r.body, {
          status: r.status,
          headers: { "content-type": r.headers.get("content-type") ?? "text/plain" },
        });
      } catch {
        return c.text(OFFLINE, 200);
      }
    });
  }

  app.openapi(statusRoute, async (c) => {
    try {
      const r = await forward(c, "/status", 8_000);
      const body: unknown = r.ok ? await r.json() : null;
      const mac = z.object({ mac: z.enum(["awake", "asleep"]) }).safeParse(body);
      return c.json(
        { pc: r.ok ? "up" : "down", mac: mac.success ? mac.data.mac : "unknown" } satisfies Status,
        200,
      );
    } catch {
      return c.json({ pc: "down", mac: "unknown" } satisfies Status, 200);
    }
  });

  app.doc31("/openapi.json", { openapi: "3.1.0", info: { title: "concierge", version: "1" } });
  return app;
}
