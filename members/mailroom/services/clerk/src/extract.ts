import { context, type Span, SpanStatusCode, type Tracer, trace } from "@opentelemetry/api";
import { type ActionItem, ItemUpdate } from "@r2/contracts";
import { llmSpan } from "@r2/observability";
import { Ollama } from "ollama";
import { z } from "zod";
import { chunk, resolveQuote, type Segment, spoken } from "./transcript.ts";

/**
 * Tokens per chunk. Set by the 2026-10-11 re-measure on two two-sided recordings — the table and
 * the reasoning are in `docs/NEXT.md` §S. A constant, not an env var: changing it changes recall.
 */
export const CHUNK_TOKENS = 1200;

// The spike's prompt plus `updates` and context-clue attribution (2026-10-12). The re-measure of
// that change is in NEXT.md §S; any further change to it needs one too.
const EXTRACT = `You are reading part of a verbatim transcript of a recorded meeting. It has NO speaker
labels, so you cannot know who is talking.

Extract every ACTION ITEM: anything someone committed to do, was asked to do, was invited to do, or
that was recommended. Include all of them.

For each:
- "action": one imperative sentence.
- "kind": "commitment" | "request" | "recommendation" | "opportunity".
- "accountable": the named person who will PERFORM the action, or null. Use context clues: if someone
  is asked by name ("Chad, can you take that?") and the next lines accept ("Yeah, I'll do it"), Chad
  is accountable. A person merely mentioned nearby is NOT the performer. With no clue, null. Never guess.
- "accountableInferred": true if the name came from context clues rather than being said with the action.
- "selfAssigned": true if the speaker committed themselves ("I'll do it", "I can take that"), else false.
- "due": the words used for timing ("by Friday"), or null. Never invent.
- "saidAtSeconds": the integer seconds value in the [] marker on the line, as a number.
- "quote": the exact sentence from the transcript that is the evidence.

List an action item even if it is called off or changed later in this part.

Separately, list every UPDATE: something said that changes or adds to an action discussed earlier,
possibly in an earlier part of the recording you cannot see. For each:
- "change": "called-off" (cancelled, not needed, "let's not") | "moved" (new timing) | "reassigned"
  (someone else will do it) | "done" (already finished) | "detail" (more about how or what).
- "note": one sentence naming the action it is about and what changed.
- "accountable": the new performer, if reassigned, else null.
- "due": the new timing words, if moved, else null.
- "saidAtSeconds": as above.
- "quote": the exact sentence from the transcript that is the evidence.

Also give "topic": one short line describing what this part of the recording was about.

Return ONLY JSON: {"topic": "...", "items": [...], "updates": [...]}.

TRANSCRIPT PART:
`;

// Consolidation is three small asks, never one big one. One pass over a 6-hour recording's 187
// items (2026-10-12) folded 13 distinct actions into one merge group and got 0 of 4 links right: a
// long list degrades the same way a long transcript does (NEXT.md §S). So merges are asked of a few
// neighbouring chunks at a time, the title of the topics alone, and each update's link on its own.
// None re-emits an item: re-emitting cost 292s of a 688s pipeline on 2026-09-20, so text is carried
// across in code (see `merge`, `link`).

/** Chunks per merge window, overlapping by one: what one pass handled well on a 77-minute meeting. */
export const MERGE_WINDOW = 3;

const MERGE = `These action items were extracted independently from consecutive parts of ONE recording,
so the same real-world action may appear more than once with different wording.

Return "merges": groups of ids that are the SAME real-world action, e.g. [[3, 7]]. Only group items
you are sure are the same action; different actions on the same topic are NOT the same action.
Items that stand alone are left out.

Return ONLY JSON: {"merges": [[...]]}.

ITEMS:
%ITEMS%
`;

const TITLE = `These are the topics of consecutive parts of ONE recording, in order.

- "title": a short human name for the meeting.
- "meetings": if the topics show this recording covers MORE THAN ONE distinct meeting, list them as
  short names; otherwise an empty list.

Return ONLY JSON: {"title": "...", "meetings": [...]}.

TOPICS:
%TOPICS%
`;

const LINK = `Later in a recorded meeting, this was said:

UPDATE: %UPDATE%

Which ONE of the action items below, all said earlier in the same meeting and listed oldest first,
is it about? An update is usually about something said shortly before it. Pick an item only if the
update clearly refers to that same action; sharing a topic or a word is not enough. If you are not
sure, answer null: an update that is not linked is still shown on its own, but a wrong link marks
the wrong item.

If you pick an item, also say what the update does to it, judged against that item:
"called-off" (it will no longer be done: "no, you don't need to", "let's not", "actually, don't",
replaced by a different plan) | "moved" (new timing) | "reassigned" (someone else will do it) |
"done" (already finished) | "detail" (more about how or what, and it still happens).

Return ONLY JSON: {"item": "I<number>", "change": "..."} or {"item": null}.

ITEMS:
%ITEMS%
`;

const blankToNull = (value: unknown): unknown =>
  typeof value === "string" && value.trim() === "" ? null : value;

/** One item as a chunk returned it. Lenient on the soft fields; an item without a quote is useless. */
const ModelItem = z.object({
  action: z.string().min(1),
  kind: z.enum(["commitment", "request", "recommendation", "opportunity"]).catch("commitment"),
  accountable: z.preprocess(blankToNull, z.string().nullable()).catch(null),
  accountableInferred: z.boolean().catch(false),
  selfAssigned: z.boolean().catch(false),
  due: z.preprocess(blankToNull, z.string().nullable()).catch(null),
  saidAtSeconds: z.number().nullable().catch(null),
  quote: z.string().min(1),
});

const ModelUpdate = z.object({
  change: z.enum(["called-off", "moved", "reassigned", "done", "detail"]),
  note: z.string().min(1),
  accountable: z.preprocess(blankToNull, z.string().nullable()).catch(null),
  due: z.preprocess(blankToNull, z.string().nullable()).catch(null),
  saidAtSeconds: z.number().nullable().catch(null),
  quote: z.string().min(1),
});

const ChunkAnswer = z.object({
  topic: z.string().catch(""),
  items: z.array(z.unknown()).catch([]),
  updates: z.array(z.unknown()).catch([]),
});

const MergeAnswer = z.object({ merges: z.array(z.array(z.number().int())).catch([]) });
const TitleAnswer = z.object({
  title: z.preprocess(blankToNull, z.string().nullable()).catch(null),
  meetings: z.array(z.string()).catch([]),
});
const LinkAnswer = z.object({
  item: z.string().nullable().catch(null),
  change: ItemUpdate.shape.change.nullable().catch(null),
});

/** What happened to one item or update a chunk returned. Kept whole, so a drop is visible. */
export interface Outcome<T> {
  /** As the model returned it. */
  raw: unknown;
  /** Present when it parsed and its quote was found; then `saidAtSeconds` is the resolved one. */
  item: T | null;
  /** Why it was dropped, when it was. */
  dropped: "malformed" | "quote-not-found" | null;
  /** The model's own timestamp, for measuring how wrong it was. */
  modelSaidAt: number | null;
}

export interface ChunkResult {
  index: number;
  from: number;
  to: number;
  /** The model's answer, verbatim. */
  raw: string;
  parsed: boolean;
  topic: string;
  items: Outcome<ActionItem>[];
  updates: Outcome<ItemUpdate>[];
}

export interface Extraction {
  model: string;
  chunkTokens: number;
  chunks: ChunkResult[];
  /** Every consolidation call's raw answer: each merge window, the title, each update's link. */
  consolidation: { call: string; raw: string; parsed: boolean }[];
  title: string | null;
  meetings: string[];
  /** The final list: resolved, merged, updates applied, in time order. */
  items: ActionItem[];
  /** Updates no item was linked to. */
  unlinked: ItemUpdate[];
}

export interface ExtractorOptions {
  host: string;
  model: string;
  tracer: Tracer;
  chunkTokens?: number;
}

/** Pulls the JSON object out of an unconstrained answer — see ADR 0004 for why it is unconstrained. */
function jsonOf(answer: string): unknown {
  const start = answer.indexOf("{");
  const end = answer.lastIndexOf("}");
  try {
    return JSON.parse(start === -1 || end <= start ? answer : answer.slice(start, end + 1));
  } catch {
    return null;
  }
}

function malformed<T>(raw: unknown): Outcome<T> {
  return { raw, item: null, dropped: "malformed", modelSaidAt: null };
}

/** Builds the item at the quote's own time, or drops it as invented if the quote isn't there. */
function resolved<T>(
  raw: unknown,
  parsed: { quote: string; saidAtSeconds: number | null },
  at: number | null,
  build: (at: number) => T,
): Outcome<T> {
  return at === null
    ? { raw, item: null, dropped: "quote-not-found", modelSaidAt: parsed.saidAtSeconds }
    : { raw, item: build(at), dropped: null, modelSaidAt: parsed.saidAtSeconds };
}

/**
 * Folds each merge group into its earliest item, in code. The model only says *which* items are
 * one; it never rewrites them, so it cannot lose or alter a quote. Ids it invents, or repeats
 * across groups, are ignored.
 */
export function merge(items: ActionItem[], groups: number[][]): ActionItem[] {
  const taken = new Set<number>();
  const folded = new Map<number, ActionItem>();
  for (const group of groups) {
    const ids = [...new Set(group)].filter((id) => items[id] !== undefined && !taken.has(id));
    if (ids.length < 2) continue;
    for (const id of ids) taken.add(id);
    const members = ids.map((id) => items[id] as ActionItem);
    members.sort((a, b) => a.saidAtSeconds - b.saidAtSeconds);
    const first = members[0] as ActionItem;
    const named = [
      ...new Set(members.flatMap((m) => (m.accountable === null ? [] : [m.accountable]))),
    ];
    folded.set(ids[0] as number, {
      ...first,
      accountable: named.length === 0 ? null : named.join(", "),
      selfAssigned: members.some((m) => m.selfAssigned),
      due: members.find((m) => m.due !== null)?.due ?? null,
      updates: members.flatMap((m) => m.updates),
    });
  }
  return items
    .flatMap((item, id) =>
      taken.has(id) ? (folded.has(id) ? [folded.get(id) as ActionItem] : []) : [item],
    )
    .sort((a, b) => a.saidAtSeconds - b.saidAtSeconds);
}

/** The model's ids within one window, mapped to global ones, joined where groups share an item. */
export function unionGroups(groups: number[][]): number[][] {
  const parent = new Map<number, number>();
  const root = (x: number): number => {
    let r = x;
    while (parent.has(r) && parent.get(r) !== r) r = parent.get(r) as number;
    parent.set(x, r);
    return r;
  };
  for (const group of groups) {
    const [first, ...rest] = group;
    if (first === undefined) continue;
    if (!parent.has(first)) parent.set(first, first);
    for (const id of rest) {
      if (!parent.has(id)) parent.set(id, id);
      parent.set(root(id), root(first));
    }
  }
  const joined = new Map<number, number[]>();
  for (const id of parent.keys()) joined.set(root(id), [...(joined.get(root(id)) ?? []), id]);
  return [...joined.values()].filter((g) => g.length > 1).map((g) => g.sort((a, b) => a - b));
}

/**
 * Hangs each linked update on its item and returns the ones nothing claimed, in code: the model
 * only names pairs. An update goes to the first item it is linked to; unknown ids are ignored.
 * Ids are positions in `items` before merging, which is what the model was shown.
 */
export function link(
  items: ActionItem[],
  updates: ItemUpdate[],
  pairs: number[][],
): { items: ActionItem[]; unlinked: ItemUpdate[] } {
  const owner = new Map<number, number>();
  for (const [u, i] of pairs) {
    if (u === undefined || i === undefined || updates[u] === undefined || items[i] === undefined)
      continue;
    if (!owner.has(u)) owner.set(u, i);
  }
  const linked = items.map((item, i) => ({
    ...item,
    updates: [...item.updates, ...updates.filter((_, u) => owner.get(u) === i)],
  }));
  return { items: linked, unlinked: updates.filter((_, u) => !owner.has(u)) };
}

/**
 * The item as its updates left it, applied in time order: latest owner, latest timing. A call-off
 * or "done" is left as a line under the item, never a status — the link can be wrong.
 */
export function settle(item: ActionItem): ActionItem {
  const updates = [...item.updates].sort((a, b) => a.saidAtSeconds - b.saidAtSeconds);
  let { accountable, accountableInferred, due } = item;
  for (const u of updates) {
    if (u.change === "reassigned" && u.accountable !== null) {
      accountable = u.accountable;
      accountableInferred = false;
    }
    if (u.change === "moved" && u.due !== null) due = u.due;
  }
  return { ...item, accountable, accountableInferred, due, updates };
}

export class Extractor {
  private readonly client: Ollama;

  private readonly options: ExtractorOptions;

  constructor(options: ExtractorOptions) {
    this.options = options;
    this.client = new Ollama({ host: options.host });
  }

  get model(): string {
    return this.options.model;
  }

  private async ask(prompt: string): Promise<string> {
    // Streamed so a long answer is never an idle connection, unconstrained (ADR 0004), thinking off,
    // and pinned: identical chunks gave byte-identical output on 2026-09-20, which is what makes a
    // review repeatable. num_ctx as the spike measured it.
    const stream = await this.client.chat({
      model: this.options.model,
      stream: true,
      think: false,
      messages: [{ role: "user", content: prompt }],
      options: { temperature: 0, seed: 0, num_ctx: 40960 },
    });
    let content = "";
    for await (const part of stream) content += part.message.content;
    return content;
  }

  /** Every chunk, then one consolidation, each its own span under `parent`. */
  async extract(segments: Segment[], parent: Span): Promise<Extraction> {
    const chunkTokens = this.options.chunkTokens ?? CHUNK_TOKENS;
    const transcript = spoken(segments);
    const chunks: ChunkResult[] = [];

    for (const [index, part] of chunk(segments, chunkTokens).entries()) {
      const from = part[0]?.start ?? 0;
      const to = part[part.length - 1]?.end ?? from;
      const prompt =
        EXTRACT + part.map((s) => `[${String(Math.floor(s.start))}] ${s.text.trim()}`).join("\n");
      const raw = await llmSpan(
        this.options.tracer,
        "extract.chunk",
        this.options.model,
        prompt,
        (span) => {
          span.setAttributes({ "chunk.index": index, "chunk.from": from, "chunk.to": to });
          return this.ask(prompt);
        },
        (answer) => answer,
        parent,
      );
      const answer = ChunkAnswer.safeParse(jsonOf(raw));
      const locate = (quote: string): number | null =>
        resolveQuote(transcript, quote, { from, to });
      const items = (answer.success ? answer.data.items : []).map((rawItem) => {
        const parsed = ModelItem.safeParse(rawItem);
        if (!parsed.success) return malformed<ActionItem>(rawItem);
        return resolved(rawItem, parsed.data, locate(parsed.data.quote), (at) => ({
          ...parsed.data,
          saidAtSeconds: at,
          updates: [],
        }));
      });
      const updates = (answer.success ? answer.data.updates : []).map((rawUpdate) => {
        const parsed = ModelUpdate.safeParse(rawUpdate);
        if (!parsed.success) return malformed<ItemUpdate>(rawUpdate);
        return resolved(rawUpdate, parsed.data, locate(parsed.data.quote), (at) => ({
          ...parsed.data,
          saidAtSeconds: at,
        }));
      });
      chunks.push({
        index,
        from,
        to,
        raw,
        parsed: answer.success,
        topic: answer.success ? answer.data.topic : "",
        items,
        updates,
      });
    }

    return this.consolidate(chunks, chunkTokens, parent);
  }

  /** Merges, title and links over chunks already extracted; separate so saved chunks can replay. */
  async consolidate(chunks: ChunkResult[], chunkTokens: number, parent: Span): Promise<Extraction> {
    const found = chunks.flatMap((c) => c.items.flatMap((i) => (i.item === null ? [] : [i.item])));
    const said = chunks.flatMap((c) => c.updates.flatMap((u) => (u.item === null ? [] : [u.item])));
    // Which chunk each found item came from, for the merge windows.
    const chunkOf = chunks.flatMap((c) =>
      c.items.flatMap((i) => (i.item === null ? [] : [c.index])),
    );

    const consolidation: Extraction["consolidation"] = [];
    const parentCtx = trace.setSpan(context.active(), parent);
    const consolidate = this.options.tracer.startSpan("consolidate", {}, parentCtx);
    consolidate.setAttributes({
      "openinference.span.kind": "CHAIN",
      "items.in": found.length,
      "updates.in": said.length,
    });
    const call = async <T>(
      name: string,
      prompt: string,
      schema: z.ZodType<T>,
    ): Promise<T | null> => {
      const raw = await llmSpan(
        this.options.tracer,
        `consolidate.${name.split(" ")[0] ?? name}`,
        this.options.model,
        prompt,
        () => this.ask(prompt),
        (answer) => answer,
        consolidate,
      );
      const answer = schema.safeParse(jsonOf(raw));
      consolidation.push({ call: name, raw, parsed: answer.success });
      return answer.success ? answer.data : null;
    };
    const line = (item: ActionItem): string =>
      `at=${String(Math.floor(item.saidAtSeconds))}s who=${String(item.accountable)} ` +
      `action=${JSON.stringify(item.action)} quote=${JSON.stringify(item.quote.slice(0, 160))}`;

    try {
      const groups: number[][] = [];
      for (let first = 0; first < Math.max(chunks.length - 1, 1); first += MERGE_WINDOW - 1) {
        const ids = found.flatMap((_, id) => {
          const c = chunkOf[id] ?? -1;
          return c >= first && c < first + MERGE_WINDOW ? [id] : [];
        });
        if (ids.length < 2) continue;
        const answer = await call(
          `merge chunks ${String(first + 1)}-${String(first + MERGE_WINDOW)}`,
          MERGE.replace(
            "%ITEMS%",
            ids
              .map((id, local) => `id=${String(local)} ${line(found[id] as ActionItem)}`)
              .join("\n"),
          ),
          MergeAnswer,
        );
        for (const group of answer?.merges ?? []) {
          groups.push(group.flatMap((local) => (ids[local] === undefined ? [] : [ids[local]])));
        }
      }

      const named = await call(
        "title",
        TITLE.replace(
          "%TOPICS%",
          chunks.map((c, i) => `${String(i + 1)}. ${c.topic || "?"}`).join("\n"),
        ),
        TitleAnswer,
      );

      const pairs: number[][] = [];
      for (const [u, update] of said.entries()) {
        const earlier = found.flatMap((item, id) =>
          item.saidAtSeconds <= update.saidAtSeconds ? [id] : [],
        );
        if (earlier.length === 0) continue;
        const answer = await call(
          `link U${String(u)}`,
          LINK.replace(
            "%UPDATE%",
            `${update.change}: ${JSON.stringify(update.quote)} (${update.note})`,
          ).replace(
            "%ITEMS%",
            earlier.map((id) => `I${String(id)} ${line(found[id] as ActionItem)}`).join("\n"),
          ),
          LinkAnswer,
        );
        const id = Number.parseInt(answer?.item?.replace(/^I/i, "") ?? "", 10);
        if (!earlier.includes(id)) continue;
        pairs.push([u, id]);
        // The chunk named the change without seeing the item; the link call sees both, so it decides.
        // Measured 2026-10-12: chunks labelled every reversal "detail".
        if (answer?.change) said[u] = { ...update, change: answer.change };
      }

      const linked = link(found, said, pairs);
      consolidate.setStatus({ code: SpanStatusCode.OK });
      return {
        model: this.options.model,
        chunkTokens,
        chunks,
        consolidation,
        title: named?.title ?? null,
        meetings: named?.meetings ?? [],
        items: merge(linked.items, unionGroups(groups)).map(settle),
        unlinked: linked.unlinked.sort((a, b) => a.saidAtSeconds - b.saidAtSeconds),
      };
    } finally {
      consolidate.end();
    }
  }
}
