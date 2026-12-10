import { serve } from "@r2/contracts/serve";
/**
 * A stand-in Discord that speaks real HTTP.
 *
 * Fidelity ladder rung 2, served rather than intercepted: the real `@discordjs/rest` client does
 * the requests, so its route building, headers and error handling are the ones under test. Neither
 * Microcks nor Mock Service Worker is used — `node:http` needs no Docker and no dependency. Like
 * any hand-written fake this encodes our belief about the API; Discord publishes an official
 * OpenAPI spec, so Microcks is the upgrade path if conformance drift ever bites.
 */
export interface SentMessage {
  channelId: string;
  content: string;
  /** The flags bitfield as sent, so a test can see embed suppression was actually asked for. */
  flags: number;
}

export interface FakeDiscord {
  api: string;
  sent: SentMessage[];
  /** Set to a status code to make every send fail, standing in for Discord being unreachable. */
  failWith: number | null;
  stop(): void;
}

export async function startFakeDiscord(): Promise<FakeDiscord> {
  const sent: SentMessage[] = [];
  const state = { failWith: null as number | null };

  const server = await serve(async (request) => {
    const url = new URL(request.url);

    if (state.failWith !== null) {
      return Response.json({ message: "nope" }, { status: state.failWith });
    }

    if (url.pathname.endsWith("/users/@me/channels")) {
      return Response.json({ id: "dm-channel" });
    }

    const match = /\/channels\/([^/]+)\/messages$/.exec(url.pathname);
    if (match?.[1] !== undefined) {
      const body = (await request.json()) as { content?: unknown; flags?: unknown };
      sent.push({
        channelId: match[1],
        content: typeof body.content === "string" ? body.content : "",
        flags: typeof body.flags === "number" ? body.flags : 0,
      });
      return Response.json({ id: `msg-${String(sent.length)}` });
    }

    return Response.json({ message: "unknown route" }, { status: 404 });
  });

  return {
    api: `http://localhost:${String(server.port)}/api`,
    sent,
    get failWith(): number | null {
      return state.failWith;
    },
    set failWith(value: number | null) {
      state.failWith = value;
    },
    stop: () => {
      server.stop();
    },
  };
}
