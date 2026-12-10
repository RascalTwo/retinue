// Starts pantry: checks its settings, then serves the page from ./dist and the API on PORT.
import { serve } from "@hono/node-server";
import { serveStatic } from "@hono/node-server/serve-static";
import { z } from "zod";
import { makeApp } from "./app.ts";

const env = z
  .object({
    GROCY_URL: z.url(), // Grocy on the NAS, by its LAN address
    GROCY_API_KEY: z.string().min(1), // pantry's own key; Grocy keys have full rights, so only app.ts's calls use it
    PORT: z.coerce.number().int().default(3000),
    PAGE_DIR: z.string().default("dist"),
    PRODUCTS_DB: z.string().optional(), // the local product copies (lookup.ts); used once the file exists
    LABEL_URL: z.url().optional(), // switchboard's /label on the PC, by its Tailscale address; required with LABEL_SECRET
    LABEL_SECRET: z.string().optional(), // opens only switchboard's /label; without it, labels aren't read
  })
  .refine((e) => !e.LABEL_SECRET || e.LABEL_URL, {
    path: ["LABEL_URL"],
    message: "set LABEL_URL (switchboard's /label address) in app.env, or drop LABEL_SECRET",
  })
  .safeParse(process.env);
if (!env.success) {
  console.error(`pantry: bad settings: ${z.prettifyError(env.error)}`);
  process.exit(1);
}

const { LABEL_URL: url, LABEL_SECRET: secret } = env.data;
const labels = secret && url ? { url, secret } : undefined;
const app = makeApp(
  env.data.GROCY_URL,
  env.data.GROCY_API_KEY,
  fetch,
  env.data.PRODUCTS_DB,
  labels,
);
app.get("/health", (c) => c.text("ok"));
app.use("/*", serveStatic({ root: env.data.PAGE_DIR }));
serve({ fetch: app.fetch, port: env.data.PORT });
console.log(`pantry on :${env.data.PORT} -> ${env.data.GROCY_URL}`);
