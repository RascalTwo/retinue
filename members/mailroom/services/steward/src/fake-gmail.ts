import { serve } from "@r2/contracts/serve";
/**
 * A stand-in Gmail that speaks real HTTP.
 *
 * Fidelity ladder rung 2, served rather than intercepted: the adapter under test makes actual
 * requests through the real `@googleapis/gmail` client and parses actual JSON, so the client's own
 * error shapes — which is where the 404-vs-429 distinction is decided — are the ones exercised.
 * Neither Microcks nor Mock Service Worker is used here; `node:http` needs no Docker, no spec
 * conversion and no dependency. Trade-off: like any hand-written fake, it encodes our belief about
 * the API and keeps passing if Google changes. Worth revisiting with Microcks against Google's
 * Discovery Document once the shape stops moving.
 */
export interface GmailRoute {
  status: number;
  body: unknown;
}

export interface FakeGmailScript {
  profile?: GmailRoute;
  history?: GmailRoute;
  messagesList?: GmailRoute;
  message?: (id: string) => GmailRoute;
  /** `users.messages.modify` — the one write. Defaults to accepting it. */
  modify?: (id: string) => GmailRoute;
}

/** What a `modify` request actually asked for, so a test can assert the label rather than the call. */
export interface ModifyCall {
  id: string;
  addLabelIds: string[];
  removeLabelIds: string[];
}

export interface FakeGmail {
  rootUrl: string;
  /** Every path the client actually requested, in order. */
  hits: string[];
  /** Every `modify` body received, parsed. */
  modifications: ModifyCall[];
  stop(): void;
}

/** Gmail's error envelope, which is what `classifyFault` reads a reason out of. */
export function gmailError(code: number, reason: string, message = reason): unknown {
  return {
    error: {
      code,
      message,
      errors: [{ message, domain: "global", reason }],
      status: message,
    },
  };
}

export async function startFakeGmail(script: FakeGmailScript): Promise<FakeGmail> {
  const hits: string[] = [];
  const modifications: ModifyCall[] = [];

  const server = await serve(async (request) => {
    const url = new URL(request.url);
    hits.push(url.pathname);

    // `modify` is a POST with a body, and the body is the interesting part: a test that only
    // knows the endpoint was called cannot tell removing `UNREAD` from archiving the message.
    const modifying = /\/messages\/([^/]+)\/modify$/.exec(url.pathname);
    if (modifying?.[1] !== undefined) {
      const id = modifying[1];
      const body = (await request.json()) as {
        addLabelIds?: string[];
        removeLabelIds?: string[];
      };
      modifications.push({
        id,
        addLabelIds: body.addLabelIds ?? [],
        removeLabelIds: body.removeLabelIds ?? [],
      });
      const route = script.modify?.(id) ?? { status: 200, body: { id } };
      return Response.json(route.body, { status: route.status });
    }

    const route = pick(url.pathname, script);
    if (route === undefined) {
      return Response.json(gmailError(404, "notFound"), { status: 404 });
    }
    return Response.json(route.body, { status: route.status });
  });

  return {
    rootUrl: `http://localhost:${String(server.port)}/`,
    hits,
    modifications,
    stop: () => {
      server.stop();
    },
  };
}

function pick(pathname: string, script: FakeGmailScript): GmailRoute | undefined {
  if (pathname.endsWith("/profile")) return script.profile;
  if (pathname.endsWith("/history")) return script.history;
  if (pathname.endsWith("/messages")) return script.messagesList;

  const match = /\/messages\/([^/]+)$/.exec(pathname);
  if (match?.[1] !== undefined) return script.message?.(match[1]);
  return undefined;
}

/** Builds a Gmail `messages.get` response in `raw` format — a real RFC 822 message, base64url. */
export function fakeMessage(options: {
  id: string;
  threadId?: string;
  from: string;
  subject: string;
  body: string;
  html?: string;
  receivedAtMs?: number;
}): unknown {
  const eml =
    options.html === undefined
      ? [
          `From: ${options.from}`,
          `Subject: ${options.subject}`,
          "Content-Type: text/plain",
          "",
          options.body,
        ].join("\r\n")
      : [
          `From: ${options.from}`,
          `Subject: ${options.subject}`,
          'Content-Type: multipart/alternative; boundary="b1"',
          "",
          "--b1",
          "Content-Type: text/plain",
          "",
          options.body,
          "",
          "--b1",
          "Content-Type: text/html",
          "",
          options.html,
          "",
          "--b1--",
        ].join("\r\n");

  return {
    id: options.id,
    threadId: options.threadId ?? `thread-${options.id}`,
    internalDate: String(options.receivedAtMs ?? Date.parse("2026-08-08T09:00:00.000Z")),
    snippet: options.body.slice(0, 50),
    raw: Buffer.from(eml, "utf8").toString("base64url"),
  };
}
