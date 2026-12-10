import type { Tracer } from "@opentelemetry/api";
import {
  type AlertEntry,
  type CommuteEntry,
  type DreamEntry,
  type GmailEntry,
  gmailPermalink,
  type ItemUpdate,
  type MeetingEntry,
  type QueueEntry,
  sessionId,
} from "@r2/contracts";
import { llmSpan, noopTracing } from "@r2/observability";
import { Ollama } from "ollama";
import PostalMime from "postal-mime";
import { z } from "zod";
import { log } from "./log.ts";
import { MAX_DISCORD_CHARS } from "./notify.ts";

/**
 * One entry's share of a composition: what to say about it, and what to press.
 *
 * `GmailEntry` rather than `QueueEntry`, and that narrowing is the point: composition is what
 * happens to a message that needs turning into words. An alert arrives with its words already
 * written, so it never reaches the model — and the type says so rather than a comment saying so.
 */
export interface ComposedItem {
  entry: GmailEntry;
  text: string;
  /** The one link worth acting on, chosen from that message's candidates, or null if none is. */
  actionUrl: string | null;
}

export interface Composition {
  /**
   * The sentence that frames the items, or `""` when the model judged one unnecessary.
   *
   * Left to the model rather than to a batch-size check here, because that is exactly the
   * "statistical, not structural" difference `SPEC.md` describes: one message needs no framing and
   * eleven do, and the boundary between them is a judgement, not a number.
   */
  header: string;
  /** One per entry the model covered, in the order it wants them read — most urgent first. */
  items: ComposedItem[];
  model: string;
}

export interface Composer {
  /**
   * Turns a batch of entries into one announcement.
   *
   * A batch of one is the `now` case and a batch of eleven is a digest; there is deliberately no
   * separate entry point for the two. What differs between them is how many emails go in, which
   * the model is told and adapts to.
   */
  compose(entries: GmailEntry[]): Promise<Composition>;
}

/**
 * How long any one line is allowed to be, trimmed in code rather than asked of the model.
 *
 * Discord's own ceiling is 2000 for a whole message, so a single item needing more than this has
 * failed at being a notification. The prompt asks for shorter; this is what happens when it does
 * not.
 */
const MAX_MESSAGE_CHARS = 600;

/**
 * How many emails go into one model call.
 *
 * **Time is no longer what decides this.** Measured on `gemma4:12b`, 2026-08-09, after the three
 * settings in {@link OllamaComposer.ask}: one email 7.4s, six 21.6s, ten 25.3s. Almost all of that
 * is fixed cost — the tenth email adds under a second — so batching is now something to want rather
 * than to ration. An earlier reading of ~102s per email was measured before those settings and is
 * not worth reasoning from.
 *
 * What decides it instead is prompt size and the odds of a clean answer: ten emails at
 * {@link MAX_BODY_CHARS} each sit comfortably inside a 32k context, and a shorter answer is a
 * likelier one to parse now that no grammar guarantees the shape. A bigger pile still goes out in
 * full, as consecutive messages, and nothing is dropped.
 *
 * Splitting costs quality, not just calls: two messages mean two headers, and urgency ordered only
 * within each half.
 */
export const MAX_BATCH = 10;

/**
 * What the model is asked for, and what its answer is checked against.
 *
 * **Deliberately free of `min`/`max`, and deliberately not handed to Ollama's `format`.** Both were
 * true once and both were extremely expensive — see {@link OllamaComposer.ask}. Every bound they
 * used to express is enforced below in ordinary code, where it costs nothing: an `email` that names
 * no entry is dropped, an `actionLink` that names no link becomes null, an empty `items` throws, and
 * over-long wording is trimmed. A bound the grammar enforced *and* the code enforced was only ever
 * paying twice for one guarantee.
 */
const ComposerOutput = z.object({
  /**
   * Items before the header: the header summarises the items, so it has to be generated after
   * them or it is a claim the summaries are then bent to fit. Field order is generation order —
   * see `CLAUDE.md`.
   *
   * Now asked for rather than enforced. The grammar used to guarantee this ordering; the prompt's
   * worked example is what carries it instead, and it has held on every measured run. If headers
   * ever start reading like they were written first, this is the thing that slipped.
   */
  items: z.array(
    z.object({
      /** Which email this is about, numbered from 1 in the order they were listed. */
      email: z.number().int(),
      // Wording first, then the link choice: having already said what the recipient wants, the
      // model picks the link that serves it. Choosing first would make the sentence a
      // justification of a link already committed to.
      message: z.string(),
      /**
       * Which candidate link to hand over, numbered from 1, or 0 for none.
       *
       * An index rather than the URL itself: sign-in links are long and signed, and a model asked
       * to reproduce one will eventually corrupt a character and hand over a dead link.
       */
      actionLink: z.number().int(),
    }),
  ),
  /** One sentence framing the list, or empty when there is nothing to frame. */
  header: z.string(),
});

/**
 * Pulls the JSON object out of an answer that was not grammar-constrained into being one.
 *
 * Nothing forces the shape any more, so a model is free to wrap it in a markdown fence or add a
 * sentence either side. Taking the outermost braces costs one line and removes the only class of
 * failure that dropping the grammar introduced. Measured over three seeds on `gemma4:12b`, the
 * answer parsed every time — this is belt and braces, not a workaround for something flaky.
 */
function jsonOf(answer: string): string {
  const start = answer.indexOf("{");
  const end = answer.lastIndexOf("}");
  return start === -1 || end <= start ? answer.trim() : answer.slice(start, end + 1);
}

const MAX_BODY_CHARS = 3000;
const MAX_CANDIDATES = 20;

/**
 * Links never worth pressing. Kept short on purpose — over-filtering loses the one link that
 * mattered, and the model still has to choose from whatever survives.
 */
const NOT_WORTH_PRESSING =
  /unsubscribe|opt[-_]?out|list-manage|email[-_]?preferences|\.(gif|png|jpe?g|css)(\?|$)/i;

/** Everything `herald` needs, read out of the original message rather than handed to it. */
export interface ParsedEmail {
  from: string;
  subject: string;
  text: string;
  links: string[];
}

function decodeEntities(value: string): string {
  return value
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

function htmlToText(html: string): string {
  return html
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** What a message that could not be read looks like. Thin, but never absent. */
const EMPTY_EMAIL: ParsedEmail = { from: "(unknown sender)", subject: "", text: "", links: [] };

/**
 * Reads the original message.
 *
 * All of it happens here rather than in `steward`, which carries the raw RFC 822 across untouched
 * and holds no opinion about it. Deciding what the recipient would want — which is what a sender,
 * a subject and a pressable link are for — is this service's entire job.
 *
 * Never throws: an unparseable message still deserves its notification, it just arrives thinner.
 */
export async function parseEmail(rawBase64Url: string): Promise<ParsedEmail> {
  if (rawBase64Url === "") return EMPTY_EMAIL;

  try {
    const parsed = await PostalMime.parse(Buffer.from(rawBase64Url, "base64url"));

    const address = parsed.from?.address ?? "";
    const name = parsed.from?.name ?? "";
    const from =
      address === "" ? "(unknown sender)" : name === "" ? address : `${name} <${address}>`;

    const html = parsed.html ?? "";
    const plain = parsed.text?.trim() ?? "";

    const links: string[] = [];
    const add = (url: string): void => {
      const cleaned = decodeEntities(url).replace(/[)>\].,;'"]+$/, "");
      if (!cleaned.startsWith("http")) return;
      if (NOT_WORTH_PRESSING.test(cleaned)) return;
      if (!links.includes(cleaned)) links.push(cleaned);
    };
    for (const m of html.matchAll(/href\s*=\s*["']([^"']+)["']/gi)) add(m[1] ?? "");
    for (const m of plain.matchAll(/https?:\/\/[^\s<>"']+/gi)) add(m[0]);

    return {
      from,
      subject: parsed.subject ?? "",
      text: plain !== "" ? plain : htmlToText(html),
      links: links.slice(0, MAX_CANDIDATES),
    };
  } catch {
    return EMPTY_EMAIL;
  }
}

const SYSTEM_PROMPT = `You turn emails into short spoken-English notifications for the person who received them.

You are given one or more emails, numbered. Write one entry for each, plainly, as you would say it
aloud to someone busy:
- who it is from, in human terms
- what they actually want
- anything time-bound, stated concretely

Match the length to how many you were given. One email on its own deserves two or three sentences.
A pile of ten deserves one short sentence each — the recipient is skimming, not reading.

Do not greet, do not sign off, do not editorialise, and do not tell them to check their email —
they know. Do not quote the subject line verbatim; say what it means. If the message asks for
something, say what is being asked.

Order your entries by how much they want an answer, most pressing first. This is not the order you
were given them in, and it is not by date.

Each email lists the links found in it, numbered within that email. For each entry choose the
single link the recipient would actually want to press and answer with its number — a sign-in link,
a password reset, the order they are tracking, the document they are asked to approve. Answer 0
when there is nothing to press, which is the common case: a link that merely opens the sender's
website or an article they were shown is not worth handing over. Do not mention the link in your
sentence; it is attached separately.

Finally, write a header: one sentence framing the whole set, of the kind someone would open with —
"Quiet morning, but two people are waiting on you." Leave the header empty when you were given a
single email, because there is nothing to frame.

Answer with JSON and nothing else — no markdown fence, no commentary before or after. Exactly this
shape, with one entry in "items" for every email you were given:

{"items":[{"email":1,"message":"...","actionLink":0}],"header":"..."}

"email" is the number the email was listed under. "actionLink" is the number of the link to hand
over, or 0 for none. Keep each "message" under 400 characters.`;

function emailPrompt(entry: GmailEntry, email: ParsedEmail, index: number): string {
  const links =
    email.links.length === 0
      ? "(none)"
      : email.links.map((url, i) => `${String(i + 1)}. ${url}`).join("\n");

  return `--- Email ${String(index + 1)} ---
From: ${email.from}
Subject: ${email.subject}
Received: ${entry.receivedAt}

${email.text.slice(0, MAX_BODY_CHARS)}

Links found in this email:
${links}`;
}

function userPrompt(entries: GmailEntry[], emails: ParsedEmail[]): string {
  return entries.map((entry, i) => emailPrompt(entry, emails[i] ?? EMPTY_EMAIL, i)).join("\n\n");
}

/**
 * Assembles what actually gets sent: the sentence, the link worth pressing, and one small marker
 * back to the original.
 *
 * Built here rather than by the model so it is byte-identical on every notification — the model
 * writes prose and nothing else, which is also why it can never mangle a URL.
 */
/**
 * What each source looks like at a glance, before any of the words are read.
 *
 * A `Record` over the entry type rather than a lookup with a fallback: the queue contract is a
 * discriminated union precisely so a second source can arrive, and when one does this fails to
 * compile until it is given a face. A default emoji would instead ship a second source silently
 * wearing mail's.
 */
const SOURCE_EMOJI: Record<QueueEntry["type"], string> = {
  gmail: "📧",
  // The machinery talking about itself, rather than about the mailbox. One face for both the outage
  // and the all-clear on purpose: this marks *who is speaking*, and the sentence says what happened.
  // A 🚨 that turned into a ✅ would be putting that fact in two places, and the emoji is the one
  // that cannot be corrected once it has been read.
  alert: "🔌",
  meeting: "📝",
  commute: "☀️",
  dream: "🌙",
};

/**
 * An alert, rendered.
 *
 * There is nothing to compose and nothing to link to — `steward` wrote the sentence, and this only
 * gives it the same face every other entry gets. It lives here beside {@link renderItem} so that
 * everything the owner can be sent is worded in one file.
 */
export function renderAlert(entry: AlertEntry): string {
  return `${SOURCE_EMOJI.alert} ${entry.alert.text}`;
}

/** A commute briefing, rendered: `outrider` wrote it, so this only adds the face. */
export function renderCommute(entry: CommuteEntry): string {
  return `${SOURCE_EMOJI.commute} ${entry.commute.text}`;
}

/** A dream summary, rendered: `nightly.sh` wrote it, so this only adds the face. */
export function renderDream(entry: DreamEntry): string {
  return `${SOURCE_EMOJI.dream} ${entry.dream.text}`;
}

/** `mm:ss`, or `h:mm:ss` past the hour — the same shape a video player shows. */
export function clock(seconds: number): string {
  const s = Math.floor(seconds);
  const mmss = `${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  return s >= 3600 ? `${String(Math.floor(s / 3600))}:${mmss}` : mmss;
}

/** `↳ moved to Thursday: “…” @ 2:31:55` — what changed, then the words that changed it. */
function updateLine(u: ItemUpdate): string {
  const label = {
    "called-off": "possibly called off",
    moved: u.due === null ? "moved" : `moved to ${u.due}`,
    reassigned: u.accountable === null ? "reassigned" : `now ${u.accountable}`,
    done: "possibly done",
    detail: "detail",
  }[u.change];
  return `↳ ${label}: “${u.quote}” @ ${clock(u.saidAtSeconds)}`;
}

/**
 * A meeting's action items, rendered — every item, in time order, each with its whole quote.
 *
 * No model, for the reason {@link renderAlert} has none: the items arrived structured, and a model
 * could only lose one or invent one. Split on Discord's limit and nothing else (no cap, no filter
 * by `kind`): the header leads the first message and items are never split between messages,
 * except one too long for any message on its own, which is cut at the limit rather than truncated
 * by the notifier — the quote is the evidence, so none of it is dropped.
 */
export function renderMeeting(entry: MeetingEntry, limit = MAX_DISCORD_CHARS): string[] {
  const m = entry.meeting;
  const name = m.title ?? m.path.split("/").pop() ?? m.path;
  const facts = [
    m.startedAt,
    `${String(Math.round(m.durationSeconds / 60))} min`,
    m.items.length === 0
      ? "no action items found"
      : `${String(m.items.length)} item${m.items.length === 1 ? "" : "s"}`,
  ].filter((fact) => fact !== null);
  const header = [`${SOURCE_EMOJI.meeting} **${name}** · ${facts.join(" · ")}`];
  // `absent-track` is left unflagged on purpose: the owner's call scoped the warning to these two.
  if (m.callAudio === "silent" || m.callAudio === "partial") {
    header.push("⚠️ call audio missing: one side only");
  }
  if (m.meetings.length > 1) header.push(`Covers: ${m.meetings.join("; ")}`);

  const items = [...m.items]
    .sort((a, b) => a.saidAtSeconds - b.saidAtSeconds)
    .map((item) => {
      const who =
        item.accountable === null
          ? item.selfAssigned
            ? "the speaker"
            : null
          : `${item.accountable}${item.accountableInferred ? " (likely)" : ""}`;
      const tail = [who, item.due].filter((part) => part !== null).join(", ");
      const head = `☐ **${item.action}**${tail === "" ? "" : ` — ${tail}`}`;
      return [
        head,
        `> “${item.quote}” @ ${clock(item.saidAtSeconds)}`,
        ...[...item.updates]
          .sort((a, b) => a.saidAtSeconds - b.saidAtSeconds)
          .map((u) => `> ${updateLine(u)}`),
      ].join("\n");
    });
  // An update nothing was linked to is still evidence of something said, so it posts on its own.
  const unlinked = [...m.unlinked]
    .sort((a, b) => a.saidAtSeconds - b.saidAtSeconds)
    .map((u, i) => `${i === 0 ? "Also said, not tied to an item above:\n" : ""}${updateLine(u)}`);

  const messages: string[] = [];
  let current = "";
  for (const block of [header.join("\n"), ...items, ...unlinked]) {
    const joined = current === "" ? block : `${current}\n${block}`;
    if (joined.length <= limit) {
      current = joined;
      continue;
    }
    if (current !== "") messages.push(current);
    current = block;
    while (current.length > limit) {
      messages.push(current.slice(0, limit));
      current = current.slice(limit);
    }
  }
  if (current !== "") messages.push(current);
  return messages;
}

/**
 * A friendly name per mailbox, for display only — `{"you@work.example": "work"}`.
 *
 * Presentation, never identity. A mailbox *is* its address, resolved from its own credential; this
 * is only what to call it out loud. Keeping the two apart is why a nickname can be changed, or left
 * out entirely, without anything downstream noticing.
 */
export type SourceLabels = Record<string, string>;

/** `**work** · you@work.example`, or just the address when it has no nickname. */
export function sourceHeading(source: string, labels: SourceLabels): string {
  const label = labels[source];
  return label === undefined ? `**${source}**` : `**${label}** · ${source}`;
}

export function renderItem(item: ComposedItem): string {
  // Built from the entry rather than from configuration. A link carrying the wrong account opens
  // the wrong mailbox — worse than no link — and `GMAIL_WEB_ACCOUNT`, which used to supply this,
  // could disagree with the token the mail actually came from.
  //
  // The entry now carries its own link, because only its source knows how to address itself: an
  // Outlook message needs a mailbox URL `herald` never sees, and building a `mail.google.com` link
  // for one produces Gmail's "account temporarily unavailable" page. The fallback is for entries
  // spooled before the field existed — it is what produced their link at the time, so they render
  // exactly as they always did.
  const link = `[↗](${item.entry.permalink ?? gmailPermalink(item.entry.gmail.id, item.entry.source)})`;
  const action = item.actionUrl === null ? "" : `\n${item.actionUrl}`;
  return `${SOURCE_EMOJI[item.entry.type]} ${item.text} ${link}${action}`;
}

/**
 * Splits a composition into whole Discord messages.
 *
 * The emoji doubles as the bullet, so a single item renders byte-identically to what a `now`
 * announcement has always looked like — a header the model left empty adds nothing, and one item
 * is one line. That is the property that lets `now` and a digest share this code rather than
 * merely resemble each other.
 *
 * Splitting happens on rendered length rather than a count of items, because the only real ceiling
 * is Discord's 2000 characters and an item's length is not known until the model has written it. An
 * item is never split across two messages; a single item longer than the limit is truncated by the
 * notifier, which is the one place that knows the limit is Discord's.
 *
 * Items are headed by the mailbox they came from, and the heading is written here rather than by
 * the model — the same reason the permalink is: this has to be exact, and prose can be paraphrased.
 * One heading per run of items rather than one per item, which for a single `now` announcement is
 * one extra line and for a digest is the thing that makes a merged pile readable.
 */
export function renderMessages(
  composition: Composition,
  labels: SourceLabels,
  limit = MAX_DISCORD_CHARS,
): string[] {
  const messages: string[] = [];
  let current = composition.header;
  let heading: string | null = null;

  for (const item of composition.items) {
    const wanted = sourceHeading(item.entry.source, labels);
    const line = renderItem(item);
    const block = wanted === heading ? line : `${wanted}\n${line}`;
    const joined = current === "" ? block : `${current}\n${block}`;

    if (joined.length > limit && current !== "") {
      messages.push(current);
      // The heading is repeated at the top of the continuation. A group split across two messages
      // would otherwise leave the second message's items sitting under no mailbox at all, which
      // reads as belonging to whichever one was named last — in a different message.
      current = `${wanted}\n${line}`;
    } else {
      current = joined;
    }
    heading = wanted;
  }

  if (current !== "") messages.push(current);
  return messages;
}

export interface OllamaComposerOptions {
  host: string;
  model: string;
  /**
   * Where each wording is recorded for review. `steward` failing means bad judgement and `herald`
   * failing means bad wording — the same surface, but two different questions being asked of it.
   */
  tracer?: Tracer | undefined;
}

export class OllamaComposer implements Composer {
  private readonly client: Ollama;
  private readonly tracer: Tracer;

  private readonly options: OllamaComposerOptions;

  constructor(options: OllamaComposerOptions) {
    this.options = options;
    this.client = new Ollama({ host: options.host });
    this.tracer = options.tracer ?? noopTracing().tracer;
  }

  async compose(entries: GmailEntry[]): Promise<Composition> {
    const emails = await Promise.all(entries.map((entry) => parseEmail(entry.gmail.raw)));
    const prompt = userPrompt(entries, emails);

    return llmSpan(
      this.tracer,
      "compose",
      this.options.model,
      prompt,
      async (span) => {
        // No bucket here: it is the queue directory, not a field on the entry, and plumbing it
        // through just to label a span would put a fact in two places.
        span.setAttributes({
          "mail.count": entries.length,
          // The same session id `steward` used for this message, which is what puts the
          // classification and this wording in one Phoenix session despite living in two projects.
          // It must be built identically in both services or the halves stop meeting — see
          // {@link sessionId}.
          //
          // A digest covers many messages and so belongs to no single session. Rather than pick one
          // arbitrarily and make the correlation lie, a batch of more than one is left unsessioned
          // — `mail.gmail_ids` is how you find it instead.
          ...(entries.length === 1 && entries[0] !== undefined
            ? { "session.id": sessionId(entries[0].source, entries[0].gmail.id) }
            : {}),
          "mail.sources": [...new Set(entries.map((entry) => entry.source))].join(","),
          "mail.gmail_ids": entries.map((entry) => entry.gmail.id).join(","),
          "mail.subjects": emails.map((email) => email.subject).join(" | "),
        });
        return this.ask(entries, emails, prompt);
      },
      (result) => [result.header, ...result.items.map((item) => item.text)].join("\n").trim(),
    );
  }

  /**
   * One call to the model, either asked for JSON or made to produce it.
   *
   * `constrain` is the difference between the fast path and the fallback. Unconstrained, the model
   * is *asked* for JSON in words and almost always obliges — ADR 0004 measured three seeds and three
   * clean parses, at a fraction of the cost. Constrained, Ollama compiles the schema into a grammar
   * that permits no other tokens, so the answer cannot be invalid; that guarantee is most of the
   * wall clock, which is why it is not the default.
   *
   * Returns a reason rather than throwing, because "the model wrote something unusable" is the
   * ordinary case this exists to handle, and the caller's next move depends on which attempt it was.
   */
  private async attempt(
    prompt: string,
    constrain: boolean,
  ): Promise<{ ok: true; value: z.infer<typeof ComposerOutput> } | { ok: false; reason: string }> {
    const stream = await this.client.chat({
      model: this.options.model,
      stream: true,
      think: false,
      ...(constrain ? { format: z.toJSONSchema(ComposerOutput) } : {}),
      messages: [
        { role: "system", content: SYSTEM_PROMPT },
        { role: "user", content: prompt },
      ],
      // Pinned for the same reason `steward` pins them: an unrepeatable wording cannot be reviewed.
      // Left pinned on the retry too — the grammar is what makes it differ, not chance, so the
      // second attempt stays as reviewable as the first.
      options: { temperature: 0, seed: 0 },
    });

    let content = "";
    for await (const part of stream) content += part.message.content;

    let raw: unknown;
    try {
      raw = JSON.parse(jsonOf(content));
    } catch (error) {
      return { ok: false, reason: `not JSON: ${(error as Error).message}` };
    }
    const parsed = ComposerOutput.safeParse(raw);
    return parsed.success
      ? { ok: true, value: parsed.data }
      : { ok: false, reason: parsed.error.message };
  }

  private async ask(
    entries: GmailEntry[],
    emails: ParsedEmail[],
    prompt: string,
  ): Promise<Composition> {
    // Three settings here, each measured rather than assumed, on `gemma4:12b` 2026-08-09. Together
    // they took one three-email composition from **188 seconds to six**. The full argument, with the
    // numbers, is docs/adr/0004-ask-for-json-rather-than-constraining-it.md — read it before adding
    // `format` back.
    //
    // **No `format` on the first attempt.** Handing Ollama a JSON schema turns it into a grammar
    // that constrains every token, and that grammar — not the model — was 96% of the wall clock: 8s
    // of prompt and decode inside a 188s call. llama.cpp's own grammar notes name the mechanism,
    // that a bounded repetition compiles to `x? x? x?…` and "may result in extremely slow
    // sampling", and a `maxLength: 600` is exactly that. Asking for JSON in words costs nothing and
    // the model obliges — three seeds, three clean parses.
    //
    // What that trades away is the *guarantee*, and on 2026-08-09 the bill arrived: one message the
    // model wrote unparseable JSON for, retried identically for 18 minutes. "Retries next poll" was
    // the wrong answer, because at `temperature: 0` the next poll is the same poll. So the grammar
    // is back — as the **fallback**, where its cost is paid once after a failure rather than on
    // every composition. See {@link OllamaComposer.attempt}.
    //
    // **`think: false`.** This model declares a `thinking` capability and nobody had turned it off,
    // so it spent 2445 tokens deliberating to produce 73 tokens of answer — 253s against 12s. It
    // does buy slightly better ordering, and it is not worth 21 times the cost.
    //
    // **`stream: true`.** With `stream: false` Ollama sends nothing until the whole answer exists,
    // so a long call looks like a dead connection and the client drops it — measured at 286s on
    // work that needed 590s. Streaming keeps bytes moving and removes the timeout entirely. It
    // matters far less now that calls are short, and it stays because it costs nothing and the
    // failure it prevents is silent.
    let attempt = await this.attempt(prompt, false);
    if (!attempt.ok) {
      // Asking again with the same settings would produce the *same* answer, byte for byte:
      // `temperature: 0` is greedy decoding, so the seed steers nothing and every retry fails
      // identically. Measured 2026-08-09 — three seeds at temperature 0, one output. That is how a
      // `now` entry sat unannounced for 18 minutes across ~17 cycles, freed only when unrelated
      // mail arrived and changed the batch.
      //
      // So the retry has to *differ*, and the grammar is the version that cannot fail rather than
      // the version that probably will not: raising the temperature would re-roll the dice and
      // could lose again. It costs what ADR 0004 measured — most of the wall clock — but it is paid
      // only after a failure, and once slowly beats never.
      log.warn("compose.unparseable", {
        reason: attempt.reason,
        note: "retrying once with a grammar, which cannot return invalid JSON",
      });
      attempt = await this.attempt(prompt, true);
    }
    if (!attempt.ok) {
      throw new Error(`${this.options.model} returned unusable output: ${attempt.reason}`);
    }
    const parsed = { data: attempt.value };

    // The indices are the model's; the entries and the URLs are ours. Anything it points at that
    // does not exist is dropped rather than crashing, and an entry it simply failed to mention is
    // left out — which leaves that entry in the queue for the next boundary rather than deleting
    // something the owner was never told about.
    const seen = new Set<number>();
    const items: ComposedItem[] = [];
    for (const item of parsed.data.items) {
      const entry = entries[item.email - 1];
      const email = emails[item.email - 1];
      const text = item.message.trim();
      if (entry === undefined || email === undefined || seen.has(item.email) || text === "")
        continue;
      seen.add(item.email);
      items.push({
        entry,
        // Trimmed here rather than bounded in the schema. The grammar used to guarantee this and
        // charged most of the call for it; a `slice` is the same guarantee for nothing, and it
        // shortens an over-long sentence instead of throwing the whole batch away over one.
        text: text.slice(0, MAX_MESSAGE_CHARS),
        actionUrl: email.links[item.actionLink - 1] ?? null,
      });
    }
    if (items.length === 0) {
      throw new Error(`${this.options.model} covered none of the ${String(entries.length)} emails`);
    }
    if (items.length < entries.length) {
      log.warn("compose.partial", { asked: entries.length, covered: items.length });
    }

    return {
      // A single item is framed by nothing, because there is nothing to frame — a sentence
      // summarising one sentence is just that sentence again, and it is what keeps a `now`
      // announcement looking exactly as it always has.
      //
      // Enforced here rather than left to the prompt, which does ask. Under the old grammar the
      // model complied; without one it writes a header anyway, and a redundant line on every
      // urgent notification is not worth the purity of letting it decide.
      header: items.length === 1 ? "" : parsed.data.header.trim().slice(0, MAX_MESSAGE_CHARS),
      items,
      model: this.options.model,
    };
  }
}
