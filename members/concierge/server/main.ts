// Starts concierge: checks its settings, then serves the page from ./dist and the API on PORT.
import { serve } from "@hono/node-server";
import { serveStatic } from "@hono/node-server/serve-static";
import { z } from "zod";
import { makeApp } from "./app.ts";

const env = z
  .object({
    SWITCHBOARD_URL: z.url(), // switchboard on the PC, over Tailscale
    PORT: z.coerce.number().int().default(3000),
    PAGE_DIR: z.string().default("dist"),
  })
  .safeParse(process.env);
if (!env.success) {
  console.error(`concierge: bad settings: ${z.prettifyError(env.error)}`);
  process.exit(1);
}

const app = makeApp(env.data.SWITCHBOARD_URL);
app.get("/health", (c) => c.text("ok"));
app.use("/*", serveStatic({ root: env.data.PAGE_DIR }));
serve({ fetch: app.fetch, port: env.data.PORT });
console.log(`concierge on :${env.data.PORT} -> ${env.data.SWITCHBOARD_URL}`);
