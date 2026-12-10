import { describe, expect, test } from "vitest";
import { fakeMessage, gmailError, startFakeGmail } from "./fake-gmail.ts";
import { GmailError, type GmailFault, GmailMailbox } from "./gmail.ts";

// Rung 2 of the fidelity ladder, via `node:http` — see the note in `fake-gmail.ts` for why not
// Microcks or MSW. The real `@googleapis/gmail` client does the requests and produces the errors.

function mailboxAgainst(rootUrl: string): GmailMailbox {
  return new GmailMailbox({ resyncDays: 3, rootUrl, auth: "test-key", label: "a test mailbox" });
}

/** Fails loudly when the call succeeds, so none of these can pass by not raising at all. */
async function faultFrom(action: Promise<unknown>): Promise<GmailFault> {
  try {
    await action;
  } catch (error) {
    if (error instanceof GmailError) return error.fault;
    throw error;
  }
  throw new Error("expected a GmailError, but the call succeeded");
}

describe("fetching one message", () => {
  test("Given a message with a plain-text body, When it is fetched, Then its text and headers are extracted", async () => {
    const fake = await startFakeGmail({
      message: () => ({
        status: 200,
        body: fakeMessage({
          id: "m1",
          from: "A Human <human@example.com>",
          subject: "Are we still on for 4pm?",
          body: "Just checking the room booking held.",
        }),
      }),
    });

    const message = await mailboxAgainst(fake.rootUrl).fetch("m1");
    fake.stop();

    expect(message).not.toBeNull();
    expect(message?.from).toBe("A Human <human@example.com>");
    expect(message?.subject).toBe("Are we still on for 4pm?");
    expect(message?.body).toBe("Just checking the room booking held.");
    expect(message?.receivedAt).toBe("2026-08-08T09:00:00.000Z");
  });

  // r2-pa lost three days to one deleted message pinning its cursor through 563 consecutive failed
  // polls, invisible because a silent inbox looks like an empty one.
  test("Given a message deleted since it was listed, When it is fetched, Then it is skipped rather than retried", async () => {
    const fake = await startFakeGmail({
      message: () => ({ status: 404, body: gmailError(404, "notFound") }),
    });

    const message = await mailboxAgainst(fake.rootUrl).fetch("gone");
    fake.stop();

    expect(message).toBeNull();
  });

  // The distinction that matters: skipping a 404 is correct, skipping a 429 advances the cursor
  // past real mail that was never read.
  test("Given Gmail refusing with 429, When a message is fetched, Then it raises a paced fault rather than skipping", async () => {
    const fake = await startFakeGmail({
      message: () => ({ status: 429, body: gmailError(429, "rateLimitExceeded") }),
    });

    const fault = await faultFrom(mailboxAgainst(fake.rootUrl).fetch("m1"));
    fake.stop();

    expect(fault.kind).toBe("paced");
  });

  test("Given Gmail returning 500, When a message is fetched, Then it raises an unwell fault rather than skipping", async () => {
    const fake = await startFakeGmail({
      message: () => ({ status: 500, body: gmailError(500, "backendError") }),
    });

    const fault = await faultFrom(mailboxAgainst(fake.rootUrl).fetch("m1"));
    fake.stop();

    expect(fault.kind).toBe("unwell");
  });
});

// Gmail publishes no pacing header — it paces by refusing, sometimes with a 403. A 403 for any
// other reason is a real failure and must not be retried as if it were backpressure.
describe("telling a rate-limit 403 from a real 403", () => {
  test("Given a 403 whose reason is a rate limit, When a message is fetched, Then it is treated as pacing", async () => {
    const fake = await startFakeGmail({
      message: () => ({ status: 403, body: gmailError(403, "userRateLimitExceeded") }),
    });

    const fault = await faultFrom(mailboxAgainst(fake.rootUrl).fetch("m1"));
    fake.stop();

    expect(fault.kind).toBe("paced");
    expect(fault).toMatchObject({ reason: "userRateLimitExceeded" });
  });

  test("Given a 403 for insufficient permission, When a message is fetched, Then it is treated as fatal", async () => {
    const fake = await startFakeGmail({
      message: () => ({ status: 403, body: gmailError(403, "insufficientPermissions") }),
    });

    const fault = await faultFrom(mailboxAgainst(fake.rootUrl).fetch("m1"));
    fake.stop();

    expect(fault.kind).toBe("fatal");
  });
});

describe("listing what is new", () => {
  test("Given a live cursor, When new mail is listed, Then the added message ids come back with a new cursor", async () => {
    const fake = await startFakeGmail({
      history: {
        status: 200,
        body: {
          historyId: "5000",
          history: [
            { id: "1", messagesAdded: [{ message: { id: "m1", threadId: "t1" } }] },
            { id: "2", messagesAdded: [{ message: { id: "m2", threadId: "t2" } }] },
          ],
        },
      },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew("4000", 50);
    fake.stop();

    expect(listed.ids).toEqual(["m1", "m2"]);
    expect(listed.historyId).toBe("5000");
    expect(listed.resynced).toBe(false);
    expect(listed.truncated).toBe(false);
  });

  // Gmail hands back drafts under `labelId: INBOX` — the message sits in an inbox *thread*, so the
  // filter that looks like it excludes them does not. Every autosave is a fresh message id, so
  // without this one reply typed slowly is announced a dozen times as it is written.
  test("Given history holding a draft autosave, When new mail is listed, Then only the mail that arrived comes back", async () => {
    const fake = await startFakeGmail({
      history: {
        status: 200,
        body: {
          historyId: "5000",
          history: [
            { id: "1", messagesAdded: [{ message: { id: "draft1", labelIds: ["DRAFT"] } }] },
            { id: "2", messagesAdded: [{ message: { id: "m1", labelIds: ["INBOX", "UNREAD"] } }] },
            { id: "3", messagesAdded: [{ message: { id: "draft2", labelIds: ["DRAFT"] } }] },
          ],
        },
      },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew("4000", 50);
    fake.stop();

    expect(listed.ids).toEqual(["m1"]);
    // The cursor still clears the skipped records. Holding it back would re-read the same drafts
    // every cycle for as long as the reply stayed unsent.
    expect(listed.historyId).toBe("5000");
  });

  // Mail already sent is not mail to be told about — and it arrives here for the same reason a
  // draft does, once the reply the owner was writing is finally on its way.
  test("Given history holding mail the owner sent, When new mail is listed, Then it is not listed", async () => {
    const fake = await startFakeGmail({
      history: {
        status: 200,
        body: {
          historyId: "5000",
          history: [
            { id: "1", messagesAdded: [{ message: { id: "sent1", labelIds: ["SENT"] } }] },
            { id: "2", messagesAdded: [{ message: { id: "m1", labelIds: ["INBOX"] } }] },
          ],
        },
      },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew("4000", 50);
    fake.stop();

    expect(listed.ids).toEqual(["m1"]);
  });

  // A busy inbox must be worked through a batch at a time, not skipped. Parking the cursor on the
  // last record actually consumed is what makes the backlog survive the cycle limit.
  test("Given more history than the cycle limit, When new mail is listed, Then the cursor parks on the last record consumed", async () => {
    const fake = await startFakeGmail({
      history: {
        status: 200,
        body: {
          historyId: "9000",
          history: [
            { id: "100", messagesAdded: [{ message: { id: "m1" } }] },
            { id: "200", messagesAdded: [{ message: { id: "m2" } }] },
            { id: "300", messagesAdded: [{ message: { id: "m3" } }] },
          ],
        },
      },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew("50", 2);
    fake.stop();

    expect(listed.ids).toEqual(["m1", "m2"]);
    expect(listed.truncated).toBe(true);
    // Not "9000" — that would step over m3 and it would never be classified.
    expect(listed.historyId).toBe("200");
  });

  // The resync path cannot page across cycles, so this is the case that genuinely loses mail. It
  // must be reported rather than inferred from a quiet inbox.
  test("Given a resync window with more mail than the limit, When it is listed, Then it reports being truncated", async () => {
    const fake = await startFakeGmail({
      profile: { status: 200, body: { historyId: "9000" } },
      messagesList: {
        status: 200,
        body: { messages: [{ id: "m1" }, { id: "m2" }], nextPageToken: "more-behind-this" },
      },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew(null, 2);
    fake.stop();

    expect(listed.truncated).toBe(true);
  });

  // A historyId older than 7 days 404s. A service that has been off for a week always lands here,
  // so this is an expected path — it must resync, not crash and not silently read nothing.
  test("Given a cursor older than Gmail keeps, When new mail is listed, Then it falls back to a bounded resync", async () => {
    const fake = await startFakeGmail({
      history: { status: 404, body: gmailError(404, "notFound") },
      profile: { status: 200, body: { emailAddress: "me@example.com", historyId: "9000" } },
      messagesList: { status: 200, body: { messages: [{ id: "m7" }, { id: "m8" }] } },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew("stale-cursor", 50);
    fake.stop();

    expect(listed.resynced).toBe(true);
    expect(listed.ids).toEqual(["m7", "m8"]);
    expect(listed.historyId).toBe("9000");
  });

  test("Given no cursor at all, When new mail is listed, Then it scans a bounded window without reporting a resync", async () => {
    const fake = await startFakeGmail({
      profile: { status: 200, body: { historyId: "1000" } },
      messagesList: { status: 200, body: { messages: [{ id: "m1" }] } },
    });

    const listed = await mailboxAgainst(fake.rootUrl).listNew(null, 50);
    fake.stop();

    expect(listed.resynced).toBe(false);
    expect(listed.ids).toEqual(["m1"]);
    expect(listed.historyId).toBe("1000");
  });

  test("Given Gmail is unwell, When new mail is listed, Then it raises rather than reporting an empty inbox", async () => {
    const fake = await startFakeGmail({
      history: { status: 503, body: gmailError(503, "backendError") },
    });

    const fault = await faultFrom(mailboxAgainst(fake.rootUrl).listNew("4000", 50));
    fake.stop();

    expect(fault.kind).toBe("unwell");
  });
});

// The one write this system makes. What matters is not that `modify` was called but *what it
// asked for*: a test that only checks the endpoint cannot tell removing `UNREAD` from archiving
// the message, and the second one is not recoverable from a notification.
describe("marking a message read", () => {
  test("Given an announced message, When it is marked read, Then only the UNREAD label is removed", async () => {
    const fake = await startFakeGmail({});
    try {
      const outcome = await mailboxAgainst(fake.rootUrl).markRead("m1");

      expect(outcome).toBe("marked");
      expect(fake.modifications).toEqual([
        { id: "m1", addLabelIds: [], removeLabelIds: ["UNREAD"] },
      ]);
    } finally {
      fake.stop();
    }
  });

  // The state this shipped in: the token still carries `gmail.readonly`, because `gmail.modify` is
  // a restricted scope and needs re-consenting. It must not be fatal — `launchd` would restart the
  // service forever and mail would stop being classified over a failure to mark something read.
  test("Given a token without the modify scope, When a write is attempted, Then it is refused rather than fatal", async () => {
    const fake = await startFakeGmail({
      modify: () => ({
        status: 403,
        body: gmailError(
          403,
          "insufficientPermissions",
          "Request had insufficient authentication scopes.",
        ),
      }),
    });
    try {
      expect(await mailboxAgainst(fake.rootUrl).markRead("m1")).toBe("denied");
    } finally {
      fake.stop();
    }
  });

  test("Given a message deleted since it was announced, When it is marked read, Then it is reported gone rather than retried", async () => {
    const fake = await startFakeGmail({
      modify: () => ({ status: 404, body: gmailError(404, "notFound") }),
    });
    try {
      expect(await mailboxAgainst(fake.rootUrl).markRead("m1")).toBe("gone");
    } finally {
      fake.stop();
    }
  });

  // Pacing must stay distinguishable from refusal: skipping a 429 would drop a mark that Gmail was
  // merely asking us to defer.
  test("Given Gmail is pacing us, When a write is attempted, Then it raises rather than reporting an outcome", async () => {
    const fake = await startFakeGmail({
      modify: () => ({ status: 429, body: gmailError(429, "rateLimitExceeded") }),
    });
    try {
      const fault = await faultFrom(mailboxAgainst(fake.rootUrl).markRead("m1"));
      expect(fault.kind).toBe("paced");
    } finally {
      fake.stop();
    }
  });
});
