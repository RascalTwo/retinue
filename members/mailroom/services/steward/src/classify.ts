import { readFile } from "node:fs/promises";
import { join } from "node:path";
import type { Tracer } from "@opentelemetry/api";
import { sessionId, Verdict } from "@r2/contracts";
import { llmSpan, noopTracing } from "@r2/observability";
import { Ollama } from "ollama";
import { z } from "zod";
import type { MailMessage } from "./gmail.ts";

/**
 * Ollama compiles the classifier's output schema into a grammar and rejects the request outright
 * at a `maxLength` of 2000 or more, per field.
 *
 * Lives here rather than in `contracts` because the reason never leaves this service — it is
 * recorded in `steward.sqlite` and nothing downstream reads it.
 */
export const REASON_MAX_LENGTH = 1000;

export interface Classification {
  verdict: Verdict;
  reason: string;
  model: string;
}

/** The judgement step, behind an interface so the cycle can be tested without a model. */
export interface Classifier {
  /**
   * `source` chooses the prompt as well as labelling the result: "bulk mail addressed to a list is
   * never" is right for a personal inbox and wrong for a work one, where a list may be how a team
   * communicates.
   */
  classify(source: string, message: MailMessage): Promise<Classification>;
  /**
   * Whether the model is there at all, asked only while an outage is open.
   *
   * Without this the all-clear would have to wait for the next email to arrive and be classified
   * successfully — so a quiet inbox would leave the owner told that the model is down and never told
   * that it came back, which is the half of the problem that is easiest to get wrong.
   */
  reachable(): Promise<boolean>;
}

/**
 * What the model is required to return.
 *
 * `reason` is bounded at {@link REASON_MAX_LENGTH} rather than left open, or Ollama rejects the
 * request outright.
 */
const ClassifierOutput = z.object({
  // Field order is load-bearing, not cosmetic. Ollama compiles this schema into a grammar, and the
  // grammar emits properties in declaration order, so `reason` first means the verdict is
  // generated conditioned on the reasoning that precedes it. Reversed, the model commits to a
  // bucket and then writes a justification it can no longer act on — the explanation becomes
  // decoration rather than the thing doing the work.
  reason: z.string().min(1).max(REASON_MAX_LENGTH),
  bucket: Verdict,
});

/** Long bodies are truncated: the judgement lives in the opening, and grammars get slow. */
const MAX_BODY_CHARS = 4000;

/** The prompt every Gmail mailbox gets unless one of them has a file of its own. */
const DEFAULT_PROMPT_FILE = "email.md";

/** Null only for a file that is not there. Anything else throws — see {@link systemPrompt}. */
async function readIfPresent(path: string): Promise<string | null> {
  try {
    return await readFile(path, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw error;
  }
}

/**
 * The prompt for one mailbox: `<source>.md` if it exists, otherwise {@link DEFAULT_PROMPT_FILE}.
 *
 * The filename is the key, so there is no map to keep in step with the tokens. An override replaces
 * the default outright rather than extending it — the rule most likely to need changing for a work
 * inbox is "bulk mail addressed to a list is `never`", and an appended exception would leave two
 * contradictory sentences in one prompt for the model to choose between. Two files that share most
 * of their text can be seen to disagree; one file arguing with itself cannot.
 *
 * Read per classification rather than cached: a file read is nothing beside an 11-second model
 * call, and it means editing a prompt is judged on the next message instead of the next restart.
 * Only a missing file falls back — a permissions error throws, because silently judging work mail
 * with the personal prompt is exactly the failure nothing downstream could detect.
 */
export async function systemPrompt(dir: string, source: string): Promise<string> {
  const override = await readIfPresent(join(dir, `${source}.md`));
  if (override !== null) return override;
  const fallback = await readIfPresent(join(dir, DEFAULT_PROMPT_FILE));
  if (fallback === null)
    throw new Error(`No classifier prompt at ${join(dir, DEFAULT_PROMPT_FILE)}`);
  return fallback;
}

function userPrompt(message: MailMessage): string {
  const body = message.body.slice(0, MAX_BODY_CHARS);
  return `From: ${message.from}
Subject: ${message.subject}
Received: ${message.receivedAt}

${body}`;
}

export interface OllamaClassifierOptions {
  host: string;
  model: string;
  /** Where `<source>.md` and `email.md` live. See {@link systemPrompt}. */
  promptDir: string;
  /**
   * Where each judgement is recorded for a human to agree or disagree with.
   *
   * Defaults to a tracer that goes nowhere, so tests and a Phoenix-less machine both work without
   * saying anything about it.
   */
  tracer?: Tracer | undefined;
}

export class OllamaClassifier implements Classifier {
  private readonly client: Ollama;
  private readonly tracer: Tracer;

  private readonly options: OllamaClassifierOptions;

  constructor(options: OllamaClassifierOptions) {
    this.options = options;
    this.client = new Ollama({ host: options.host });
    this.tracer = options.tracer ?? noopTracing().tracer;
  }

  /**
   * Asks Ollama for its models and looks for this one by name.
   *
   * Deliberately stronger than "the server answered": a model that has been deleted or renamed
   * leaves Ollama running and every classification failing, and an all-clear on that would be a lie
   * the owner has no way to check.
   */
  async reachable(): Promise<boolean> {
    try {
      const { models } = await this.client.list();
      return models.some((model) => model.name === this.options.model);
    } catch {
      return false;
    }
  }

  async classify(source: string, message: MailMessage): Promise<Classification> {
    return llmSpan(
      this.tracer,
      "classify",
      this.options.model,
      userPrompt(message),
      async (span) => {
        // Enough to find the mail again from the review surface without duplicating the record
        // that already lives in steward.sqlite. ADR 0002: Phoenix holds the judgement, not the log.
        span.setAttributes({
          // Shared with `herald` rather than spelled out twice — the two must agree exactly or the
          // classification and the wording stop meeting. Why it looks the way it does is on
          // `sessionId` itself.
          "session.id": sessionId(source, message.id),
          "mail.source": source,
          "mail.gmail_id": message.id,
          "mail.from": message.from,
          "mail.subject": message.subject,
        });
        return this.ask(source, message);
      },
      (result) => JSON.stringify({ bucket: result.verdict, reason: result.reason }),
    );
  }

  private async ask(source: string, message: MailMessage): Promise<Classification> {
    // Measured over the same 16 real messages, `gemma4:12b`, 2026-08-09 — the four combinations of
    // `format` and `think`, all of which returned the identical verdict on all 16:
    //
    // | | mean | total |
    // |---|---|---|
    // | `format` + thinking, what shipped before | 52.6s | 842s |
    // | no `format`, thinking | 31.9s | 511s |
    // | `format`, no thinking | **11.0s** | 175s |
    // | neither | 9.6s | 154s |
    //
    // **Thinking is the expensive one here, and `format` is not** — which is the opposite of what
    // ADR 0004 found for the composer, and why that diff was measured rather than copied. The
    // grammar's cost is per decoded token, so it is set by how much the model writes: the composer
    // wrote hundreds of tokens and paid 96% of its wall clock, while a verdict and one sentence is
    // ~30 tokens and pays 1.4s. Thinking is what was writing 1500 characters nobody reads.
    //
    // So `format` stays. It costs 13% and buys the guarantee that the verdict is one of exactly
    // four — the thing that must never be wrong here — where dropping it would trade that for a
    // prompt instruction and a retry. Revisit if a model ever writes long reasons: the tax follows
    // the token count, not the schema.
    const response = await this.client.chat({
      model: this.options.model,
      format: z.toJSONSchema(ClassifierOutput),
      // 2445 tokens of deliberation to move nothing. Classification was the one job where thinking
      // might have earned its cost — that is why it was left on until someone checked — and on 16
      // real messages it changed no verdict for 42 seconds each. The messages were easy ones,
      // though, so if review ever turns up a hard case the model gets wrong, this is the first line
      // to put back.
      think: false,
      // Still `false`, unlike the composer's. Ollama sends nothing until the answer exists, so a
      // long call dies of an idle connection — but that killed a 590s composition, and a
      // classification is now 11s. Streaming would be three lines guarding against nothing.
      stream: false,
      messages: [
        { role: "system", content: await systemPrompt(this.options.promptDir, source) },
        { role: "user", content: userPrompt(message) },
      ],
      options: {
        // Left unset, Ollama's default temperature makes the same message answer differently on
        // every read — r2-pa measured one email returning normal, urgent, urgent, urgent, low
        // across five identical reads. Pinning does not make it correct; it makes it repeatable,
        // which is the only useful kind of wrong.
        temperature: 0,
        seed: 0,
      },
    });

    const parsed = ClassifierOutput.safeParse(JSON.parse(response.message.content));
    if (!parsed.success) {
      throw new Error(
        `${this.options.model} returned output the classifier schema rejects: ${parsed.error.message}`,
      );
    }
    return { verdict: parsed.data.bucket, reason: parsed.data.reason, model: this.options.model };
  }
}
