/**
 * Mints a Gmail refresh token, by walking the OAuth consent screen once.
 *
 * Run it to add a mailbox, when the scope changes, or when a token dies:
 *
 *     node --env-file=.env deployment/oauth/consent.ts     # add a mailbox — next free slot
 *     node --env-file=.env deployment/oauth/consent.ts 2   # replace the token in slot 2
 *
 * It prints a URL, waits for the browser to come back to a loopback address, exchanges the code,
 * and writes `GOOGLE_REFRESH_TOKEN_<n>` straight into `.env`. The token is never printed — a
 * refresh token is a password for the mailbox, and the one place it belongs is the file that
 * already holds the others.
 *
 * **Sign in as the mailbox you want.** Nothing here asks which account you mean, and nothing in
 * `.env` records it: `steward` asks Gmail what the token opens. So the account you pick on Google's
 * screen *is* the configuration, and picking the wrong one adds the same mailbox twice rather than
 * failing.
 *
 * Why this exists at all: the first token was minted by hand and nobody wrote down how, so the
 * second time round it was archaeology. See `docs/CREDENTIALS.md`.
 *
 * Two facts about Google that make the shape what it is:
 *
 * - **The OAuth client must be of type "Desktop app".** Those accept any `http://127.0.0.1:<port>`
 *   redirect without it being registered anywhere, which is why this can pick its own port and why
 *   there is nothing to configure in the Cloud Console before running it. A "Web application"
 *   client would reject the same request with `redirect_uri_mismatch` until the exact URI was added
 *   by hand.
 * - **`prompt=consent` is not optional.** Google returns a refresh token only on the *first*
 *   authorisation for an app, so re-consenting an app you have already authorised hands back an
 *   access token and no refresh token — the script would appear to work and leave you with a
 *   credential that dies in an hour. Forcing the consent screen forces a new refresh token.
 *
 * It talks to the two OAuth endpoints with `fetch` rather than through `@googleapis/gmail`, which
 * lives in `services/steward/node_modules` and is therefore not resolvable from here. Two form
 * posts are not worth restructuring the workspace over, and it means this file runs from anywhere.
 */

import { readFile, writeFile } from "node:fs/promises";
import { serve } from "../../contracts/src/serve.ts";

/**
 * What the services need, and no more.
 *
 * `gmail.modify` covers reading as well, so it replaces `gmail.readonly` rather than joining it —
 * asking for both would be asking twice for the same access. It does *not* grant permanent
 * deletion, which is the one thing this system should never be able to do by accident.
 */
const SCOPES = ["https://www.googleapis.com/auth/gmail.modify"];

const PORT = Number(process.env.CONSENT_PORT ?? 8731);
const REDIRECT = `http://127.0.0.1:${String(PORT)}`;
const ENV_PATH = process.env.ENV_PATH ?? ".env";

const clientId = process.env.GOOGLE_CLIENT_ID;
const clientSecret = process.env.GOOGLE_CLIENT_SECRET;
if (
  clientId === undefined ||
  clientSecret === undefined ||
  clientId === "" ||
  clientSecret === ""
) {
  console.error(
    "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set — run with `node --env-file=.env`.",
  );
  process.exit(1);
}

const url = `https://accounts.google.com/o/oauth2/v2/auth?${new URLSearchParams({
  client_id: clientId,
  redirect_uri: REDIRECT,
  response_type: "code",
  scope: SCOPES.join(" "),
  access_type: "offline",
  prompt: "consent",
}).toString()}`;

console.log("\nOpen this and approve it:\n");
console.log(url);
console.log(`\nWaiting on ${REDIRECT} …`);

/** Resolves with the `code` Google sends back, or rejects if it sends an error instead. */
let stop = (): void => undefined;
const code = await new Promise<string>((resolve, reject) => {
  serve((request) => {
    const params = new URL(request.url).searchParams;
    const returned = params.get("code");
    const error = params.get("error");

    // Closing on the next tick rather than immediately: the response has to reach the browser
    // first, or the tab shows a connection error and the person running this cannot tell "it
    // worked" from "it broke".
    setTimeout(stop, 100);

    if (returned === null) {
      reject(new Error(`Google returned no code: ${error ?? "(no error given either)"}`));
      return new Response("Denied. Nothing was changed — you can close this tab.", {
        status: 400,
      });
    }
    resolve(returned);
    return new Response("Done. You can close this tab.");
  }, PORT).then((server) => {
    stop = server.stop;
  }, reject);
});

const exchange = await fetch("https://oauth2.googleapis.com/token", {
  method: "POST",
  headers: { "content-type": "application/x-www-form-urlencoded" },
  body: new URLSearchParams({
    code,
    client_id: clientId,
    client_secret: clientSecret,
    redirect_uri: REDIRECT,
    grant_type: "authorization_code",
  }).toString(),
});

if (!exchange.ok) {
  // The body names the actual problem — `redirect_uri_mismatch` means the client is a "Web
  // application" rather than a "Desktop app", and `invalid_client` means the id and secret in
  // `.env` are not a pair. Neither is guessable from the status alone.
  console.error(`Token exchange failed (${String(exchange.status)}): ${await exchange.text()}`);
  process.exit(1);
}

const tokens = (await exchange.json()) as { refresh_token?: string };
const refreshToken = tokens.refresh_token;
if (refreshToken === undefined || refreshToken === "") {
  console.error(
    "Google returned no refresh token. That happens when the app was already authorised and the " +
      "consent screen was skipped — check `prompt: 'consent'` above, or revoke the app at " +
      "https://myaccount.google.com/permissions and run this again.",
  );
  process.exit(1);
}

const before = await readFile(ENV_PATH, "utf8");

/**
 * Which slot to write, and never one that is already taken.
 *
 * A token is written to the next free `GOOGLE_REFRESH_TOKEN_<n>` unless a slot is named, because
 * overwriting slot 1 while re-consenting a second mailbox would silently point `steward` at the
 * wrong account — and it would keep working, just watching the same inbox twice. Pass a slot
 * explicitly to *replace* a mailbox whose token has expired:
 *
 *   node --env-file=.env deployment/oauth/consent.ts 2
 */
const requested = process.argv[2];
const taken = new Set(
  [...before.matchAll(/^GOOGLE_REFRESH_TOKEN_(\d+)=.+$/gm)].map((match) => Number(match[1])),
);
if (requested !== undefined && !/^\d+$/.test(requested)) {
  console.error(`Slot must be a number, got ${requested}.`);
  process.exit(1);
}
let slot = requested === undefined ? 1 : Number(requested);
while (requested === undefined && taken.has(slot)) slot += 1;

const key = `GOOGLE_REFRESH_TOKEN_${String(slot)}`;
const line = `${key}=${refreshToken}`;
const existing = new RegExp(`^${key}=.*$`, "m");
const after = existing.test(before)
  ? before.replace(existing, line)
  : `${before.trimEnd()}\n${line}\n`;
await writeFile(ENV_PATH, after);

console.log(`\nWritten to ${ENV_PATH} as ${key}. Scope: ${SCOPES.join(" ")}`);
if (requested === undefined && slot > 1) {
  console.log(`Slots 1..${String(slot - 1)} were already in use, so this is a new mailbox.`);
}
console.log("steward asks Gmail which address this token opens — nothing to configure.");
console.log("Restart steward to pick it up:");
console.log("  launchctl kickstart -k gui/$UID/com.r2.mailroom.steward");
