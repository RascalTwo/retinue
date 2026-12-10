import { serve } from "@r2/contracts/serve";
import { afterEach, describe, expect, test } from "vitest";
import { MirroredNotifier, type Notifier, NotifyError, NtfyNotifier } from "./notify.ts";

/**
 * Rung 2 for ntfy: a `node:http` stand-in, so the real `fetch` call and its headers are what is
 * under test. Hand-written like the Discord fake — ntfy publishes no spec to check it against.
 */
interface Published {
  path: string;
  headers: Headers;
  body: string;
}

async function startFakeNtfy(
  status = 200,
): Promise<{ url: string; published: Published[]; stop: () => void }> {
  const published: Published[] = [];
  const server = await serve(async (request) => {
    published.push({
      path: new URL(request.url).pathname,
      headers: request.headers,
      body: await request.text(),
    });
    return Response.json({ id: "msg" }, { status });
  });
  return {
    url: `http://localhost:${String(server.port)}`,
    published,
    stop: () => {
      server.stop();
    },
  };
}

let stop = (): void => undefined;

/** Caught rather than `.rejects`, which is not thenable here (see classify.test.ts). */
async function raised(sending: Promise<void>): Promise<unknown> {
  try {
    await sending;
    return undefined;
  } catch (error) {
    return error;
  }
}
afterEach(() => {
  stop();
});

function ntfyAt(url: string): NtfyNotifier {
  return new NtfyNotifier({ url, topic: "herald", token: "tk_pub", ackToken: "tk_ack" });
}

describe("publishing to ntfy", () => {
  test("Given an ntfy server, When herald sends, Then it publishes the text with an Acknowledge button that clears that very notification", async () => {
    const fake = await startFakeNtfy();
    stop = fake.stop;

    await ntfyAt(fake.url).send("**work**\n📧 Something happened", "now");

    const [sent] = fake.published;
    expect(sent?.path).toBe("/herald");
    expect(sent?.body).toBe("**work**\n📧 Something happened");
    expect(sent?.headers.get("authorization")).toBe("Bearer tk_pub");
    expect(sent?.headers.get("markdown")).toBe("yes");
    expect(sent?.headers.get("priority")).toBe("high");
    const sequenceId = sent?.headers.get("x-sequence-id") ?? "";
    expect(sequenceId).toMatch(/^[-_A-Za-z0-9]{1,64}$/);
    expect(sent?.headers.get("actions")).toBe(
      `http, Acknowledge, ${fake.url}/herald/${sequenceId}/clear, method=PUT, headers.Authorization=Bearer tk_ack`,
    );
  });

  test("Given a scheduled pile, When herald sends, Then it arrives at default priority rather than cutting through", async () => {
    const fake = await startFakeNtfy();
    stop = fake.stop;

    await ntfyAt(fake.url).send("📬 the day pile", "day");

    expect(fake.published[0]?.headers.get("priority")).toBe("default");
  });

  test("Given ntfy refuses the token, When herald sends, Then it raises a NotifyError", async () => {
    const fake = await startFakeNtfy(403);
    stop = fake.stop;

    expect(await raised(ntfyAt(fake.url).send("hello", "day"))).toBeInstanceOf(NotifyError);
  });
});

/** In-memory stand-ins: the mirror's contract is about order and failure, not about any wire. */
function recording(fails = false): Notifier & { sent: string[] } {
  const sent: string[] = [];
  return {
    sent,
    send: (text) => {
      if (fails) return Promise.reject(new NotifyError("down"));
      sent.push(text);
      return Promise.resolve();
    },
  };
}

describe("copying to a mirror", () => {
  test("Given the mirror is down, When herald sends, Then Discord still gets it and nothing is raised", async () => {
    const discord = recording();

    await new MirroredNotifier(discord, recording(true)).send("hello", "day");

    expect(discord.sent).toEqual(["hello"]);
  });

  test("Given Discord is down, When herald sends, Then it raises and the mirror is not sent a message that will be re-sent", async () => {
    const mirror = recording();

    expect(
      await raised(new MirroredNotifier(recording(true), mirror).send("hello", "day")),
    ).toBeInstanceOf(NotifyError);
    expect(mirror.sent).toEqual([]);
  });

  test("Given both are up, When herald sends, Then both get the same text", async () => {
    const discord = recording();
    const mirror = recording();

    await new MirroredNotifier(discord, mirror).send("hello", "day");

    expect([discord.sent, mirror.sent]).toEqual([["hello"], ["hello"]]);
  });
});
