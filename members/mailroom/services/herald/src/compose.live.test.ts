import type { GmailEntry } from "@r2/contracts";
import { describe, expect, test } from "vitest";
import { OllamaComposer, renderMessages, type SourceLabels } from "./compose.ts";

// Rung 1 of the fidelity ladder: the real model writing real wording. What a digest reads like is
// not something a fake can tell you, and it is the only question this file exists to answer.
//
// Roughly 35s per email, so a digest of four is a couple of minutes. Skipped rather than failed
// when Ollama is not running, and `npm run test:fast` skips the file outright by its `.live.` name.

const HOST = process.env.OLLAMA_HOST ?? "http://127.0.0.1:11434";
const MODEL = process.env.COMPOSER_MODEL ?? "gemma4:12b";
const CALL_TIMEOUT_MS = 300_000;
const ACCOUNT = "someone@example.com";
/** Nicknames are display-only, so most tests pass an empty map and see the address. */
const LABELS: SourceLabels = {};

async function modelAvailable(): Promise<boolean> {
  try {
    const response = await fetch(`${HOST}/api/tags`, { signal: AbortSignal.timeout(2000) });
    if (!response.ok) return false;
    const body = (await response.json()) as { models?: { name?: string }[] };
    return (body.models ?? []).some((m) => m.name === MODEL);
  } catch {
    return false;
  }
}

function entryOf(index: number, from: string, subject: string, body: string): GmailEntry {
  const eml = [`From: ${from}`, `Subject: ${subject}`, "Content-Type: text/plain", "", body].join(
    "\r\n",
  );
  return {
    id: `0199f1a0-0000-7000-8000-00000000000${String(index)}`,
    type: "gmail",
    source: ACCOUNT,
    receivedAt: "2026-08-08T09:00:00.000Z",
    gmail: { id: `live${String(index)}`, raw: Buffer.from(eml, "utf8").toString("base64url") },
  };
}

/** A day's worth of the mix this actually sees: one that wants an answer, and three that do not. */
const PILE = [
  entryOf(
    1,
    "Dana Whitfield <dana@example.com>",
    "Re: room for the 4pm",
    "Did the booking for the 4pm hold? I need to tell the client before end of day.",
  ),
  entryOf(
    2,
    "Supersaver <deals@supersaver.example>",
    "Fuel saver weekend",
    "Save 10 cents a gallon this weekend at participating stores.",
  ),
  entryOf(
    3,
    "GitHub <notifications@github.com>",
    "[repo] CI failed on main",
    "The build for commit 3e4adac failed on main. See the run for details.",
  ),
  entryOf(
    4,
    "Public Library <noreply@library.org>",
    "Your hold is ready",
    "The book you reserved is ready for pickup and will be held for 7 days.",
  ),
];

describe("composing a real digest", () => {
  test(
    "Given a day's pile, When the model composes it, Then one message covers every email and reads as a briefing",
    async () => {
      if (!(await modelAvailable())) return;

      const composer = new OllamaComposer({ host: HOST, model: MODEL });
      const composition = await composer.compose(PILE);

      // Every email accounted for, each pointing back at its own message.
      expect(composition.items).toHaveLength(PILE.length);
      expect(new Set(composition.items.map((item) => item.entry.gmail.id)).size).toBe(PILE.length);

      // A pile gets a header; the model is told to leave it empty only for a lone email.
      expect(composition.header).not.toBe("");

      const messages = renderMessages(composition, LABELS);
      expect(messages).toHaveLength(1);
      for (const item of composition.items) {
        expect(messages[0]).toContain(item.entry.gmail.id);
      }
    },
    CALL_TIMEOUT_MS,
  );

  test(
    "Given a single email, When the model composes it, Then it needs no header and says more about the one thing",
    async () => {
      if (!(await modelAvailable())) return;

      const composer = new OllamaComposer({ host: HOST, model: MODEL });
      const one = PILE[0];
      if (one === undefined) throw new Error("fixture missing");

      const composition = await composer.compose([one]);

      expect(composition.items).toHaveLength(1);
      expect(composition.header).toBe("");
      // The whole point of matching length to count: a lone message earns real sentences.
      expect((composition.items[0]?.text ?? "").length).toBeGreaterThan(60);
    },
    CALL_TIMEOUT_MS,
  );
});
