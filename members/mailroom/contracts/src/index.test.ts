import { describe, expect, test } from "vitest";
import { MarkReadRequest, QueueEntry, sessionId } from "./index.ts";

const validEntry = {
  id: "0199f1a0-0000-7000-8000-000000000001",
  type: "gmail",
  source: "someone@example.com",
  receivedAt: "2026-08-08T09:15:00.000Z",
  gmail: { id: "18f0c0ffee", raw: "RnJvbTogYUBiLmM" },
};

describe("QueueEntry", () => {
  test("Given an entry steward just wrote, When it is validated, Then it is accepted", () => {
    expect(QueueEntry.safeParse(validEntry).success).toBe(true);
  });

  // Version skew is the failure the read-side check exists for: the file on disk was written by a
  // different build, so the type system never saw it.
  test("Given an entry from an older build missing a field, When herald reads it, Then it is rejected", () => {
    const { receivedAt: _dropped, ...olderBuild } = validEntry;
    expect(QueueEntry.safeParse(olderBuild).success).toBe(false);
  });

  // The discriminator is what lets a reader know what it is holding before it looks at anything
  // else, and what makes a second source a new member rather than a reshaping of this one.
  test("Given an entry from a source this build does not know, When herald reads it, Then it is rejected", () => {
    const fromElsewhere = { ...validEntry, type: "slack" };
    expect(QueueEntry.safeParse(fromElsewhere).success).toBe(false);
  });

  test("Given an entry with no source named, When herald reads it, Then it is rejected", () => {
    const { type: _dropped, ...untyped } = validEntry;
    expect(QueueEntry.safeParse(untyped).success).toBe(false);
  });

  // Gmail's own id cannot be recovered from the raw message — the RFC 822 `Message-ID:` header is
  // a different identifier — so an entry without it can never be marked read or linked back to.
  test("Given an entry with no Gmail id, When herald reads it, Then it is rejected", () => {
    const noId = { ...validEntry, gmail: { raw: "RnJvbTogYUBiLmM" } };
    expect(QueueEntry.safeParse(noId).success).toBe(false);
  });
});

describe("AlertEntry", () => {
  const validAlert = {
    id: "0199f1a0-0000-7000-8000-000000000003",
    type: "alert",
    receivedAt: "2026-08-09T04:15:00.000Z",
    alert: { text: "Ollama stopped answering.", about: "model" },
  };

  test("Given an alert steward wrote, When it is validated, Then it is accepted", () => {
    expect(QueueEntry.safeParse(validAlert).success).toBe(true);
  });

  // The discriminator is doing real work now that there are two members: an alert carries no
  // `gmail` key at all, so a reader that guessed from the fields present would be reading a
  // half-parsed mail entry.
  test("Given an alert, When it is parsed, Then it narrows to the alert member and not to mail", () => {
    const parsed = QueueEntry.parse(validAlert);
    expect(parsed.type).toBe("alert");
    if (parsed.type !== "alert") throw new Error("narrowed to the wrong member");
    expect(parsed.alert.text).toBe("Ollama stopped answering.");
  });

  // An alert whose wording did not survive is worse than no alert: it announces that something is
  // wrong while saying nothing about what, and there is no original to fall back to.
  test("Given an alert with no wording, When herald reads it, Then it is rejected", () => {
    const empty = { ...validAlert, alert: { text: "", about: "model" } };
    expect(QueueEntry.safeParse(empty).success).toBe(false);
  });

  test("Given an alert about something this build does not know, When herald reads it, Then it is rejected", () => {
    const unknown = { ...validAlert, alert: { text: "Disk is full.", about: "disk" } };
    expect(QueueEntry.safeParse(unknown).success).toBe(false);
  });
});

describe("MarkReadRequest", () => {
  test("Given a request herald wrote after sending, When steward reads it, Then it is accepted", () => {
    const request = {
      id: "0199f1a0-0000-7000-8000-000000000002",
      type: "gmail",
      source: "someone@example.com",
      gmailId: "18f0c0ffee",
      entryId: validEntry.id,
      requestedAt: "2026-08-08T09:16:00.000Z",
    };
    expect(MarkReadRequest.safeParse(request).success).toBe(true);
  });
});

describe("a mark-read request names its mailbox", () => {
  // The silent one. The Gmail API is scoped by user, so handing one account's token another
  // account's message id does not fail loudly — it 404s, reads as "deleted since it was announced",
  // and the request is dropped with read state lost and nothing said. This field is what stops the
  // wrong mailbox from ever being asked, so a build that forgets it must be rejected on read.
  test("Given a request from a build that predates sources, When steward reads it, Then it is rejected", () => {
    const request = {
      id: "0199f1a0-0000-7000-8000-000000000002",
      type: "gmail",
      gmailId: "18f0c0ffee",
      entryId: validEntry.id,
      requestedAt: "2026-08-08T09:16:00.000Z",
    };
    expect(MarkReadRequest.safeParse(request).success).toBe(false);
  });

  test("Given a classification and the wording it produced, When each builds a session id, Then they agree", () => {
    expect(sessionId("someone@example.com", "18f0c0ffee")).toBe("someone@example.com:18f0c0ffee");
    // Two mailboxes, one message id: two sessions, not one merged one.
    expect(sessionId("a@example.com", "shared")).not.toBe(sessionId("b@example.com", "shared"));
  });
});
