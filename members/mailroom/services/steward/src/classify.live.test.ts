import { describe, expect, test } from "vitest";
import { OllamaClassifier } from "./classify.ts";
import type { MailMessage } from "./gmail.ts";

// Rung 1 of the fidelity ladder: the real model, not a stand-in. Ollama is local, so the thing
// whose judgement the whole system rests on is exercised directly rather than described.
//
// Roughly 30s per classification on an M-series Mac, so this file is slow by nature — about 95% of
// the whole suite's runtime. It is skipped rather than failed when Ollama is not running, and
// `npm run test:fast` skips the file outright by its `.live.` name.
//
// Everything in here must genuinely need the model. Anything that does not belongs in
// classify.test.ts, or `test:fast` quietly stops covering it.

const HOST = process.env.OLLAMA_HOST ?? "http://127.0.0.1:11434";
const MODEL = process.env.CLASSIFIER_MODEL ?? "gemma4:12b";
const CALL_TIMEOUT_MS = 120_000;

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

const available = await modelAvailable();

function mail(overrides: Partial<MailMessage>): MailMessage {
  return {
    id: "live",
    threadId: "t-live",
    from: "someone@example.com",
    subject: "",
    body: "",
    raw: "",
    receivedAt: "2026-08-08T09:00:00.000Z",
    ...overrides,
  };
}

/** Any address will do: these exercise the model, and no override file exists for this one. */
const SOURCE = "live@example.com";

describe.skipIf(!available)(`the real classifier (${MODEL})`, () => {
  const classifier = new OllamaClassifier({
    host: HOST,
    model: MODEL,
    promptDir: "services/steward/prompts",
  });

  // r2-pa sent no sampling options, so the same email answered `normal, urgent, urgent, urgent,
  // low` across five identical reads. Pinning temperature and seed does not make the verdict
  // correct; it makes it repeatable, which is what every later measurement depends on.
  test(
    "Given the same message read twice, When temperature and seed are pinned, Then the verdict is identical",
    async () => {
      const message = mail({
        from: "Dana Whitfield <dana@example.com>",
        subject: "Re: room for the 4pm",
        body: "Did the booking for the 4pm hold? Heading over shortly.",
      });

      const first = await classifier.classify(SOURCE, message);
      const second = await classifier.classify(SOURCE, message);

      expect(second.verdict).toBe(first.verdict);
      expect(second.reason).toBe(first.reason);
    },
    CALL_TIMEOUT_MS * 2,
  );

  // Over half of r2-pa's unwanted notifications were retail marketing whose only claim to urgency
  // was its own copy. This is the specific failure the prompt is written against.
  test(
    "Given marketing whose only urgency is its own copy, When it is classified, Then it is not worth interrupting for",
    async () => {
      const result = await classifier.classify(
        SOURCE,
        mail({
          from: "SuperSaver Deals <no-reply@supersaver.example>",
          subject: "FINAL HOURS — 70% off ends tonight!",
          body: "Don't miss out! Act now before this exclusive offer disappears forever.",
        }),
      );

      expect(result.verdict).toBe("never");
      expect(result.model).toBe(MODEL);
    },
    CALL_TIMEOUT_MS,
  );

  // Found by running the real inbox: a Claude.ai sign-in link was filed `never`, because the
  // prompt's only carve-outs for automated mail were failures and money. Mail the recipient
  // triggered themselves is the most time-critical category there is and had no clause at all.
  test(
    "Given a sign-in link the recipient asked for, When it is classified, Then it is worth interrupting for",
    async () => {
      const result = await classifier.classify(
        SOURCE,
        mail({
          from: "Anthropic <no-reply@mail.anthropic.com>",
          subject: "Your secure link to Claude.ai is here",
          body: "Click below to finish signing in. This link expires in 10 minutes.",
        }),
      );

      expect(result.verdict).toBe("now");
    },
    CALL_TIMEOUT_MS,
  );

  // The line is whether something happened, not who sent it: the same bank is `now` for a real
  // transaction and `never` for its scheduled digest.
  test(
    "Given a bank reporting money actually moving, When it is classified, Then it is worth interrupting for",
    async () => {
      const result = await classifier.classify(
        SOURCE,
        mail({
          from: "First State Bank <alerts@firststate.example>",
          subject: "Withdrawal Alert",
          body: "A withdrawal of $420.00 was posted to your checking account ending 4412 today.",
        }),
      );

      expect(result.verdict).toBe("now");
    },
    CALL_TIMEOUT_MS,
  );

  test(
    "Given the same bank's scheduled daily digest, When it is classified, Then it is not worth interrupting for",
    async () => {
      const result = await classifier.classify(
        SOURCE,
        mail({
          from: "First State Bank <alerts@firststate.example>",
          subject: "Daily Balance Alert",
          body: "Your checking account ending 4412 has a balance of $3,120.55 as of this morning.",
        }),
      );

      expect(result.verdict).toBe("never");
    },
    CALL_TIMEOUT_MS,
  );
});
