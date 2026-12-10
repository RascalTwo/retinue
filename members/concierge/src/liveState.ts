// What the PC says on the live socket, checked, and the screen's state built from it. No React in here, so it can be tested alone.
import { z } from "zod";

const thumb = z.object({ id: z.string(), small: z.string() });
export type Thumb = z.infer<typeof thumb>;
const request = z.object({
  id: z.string(),
  want: z.string(),
  kind: z.enum(["question", "change"]),
  facts: z.array(z.string()).default([]),
  unsure: z.string().default(""),
  thumbs: z.array(thumb).default([]),
  /** Left the list: handed to the Operator. */
  sent: z.boolean().default(false),
  /**
   * Where a request is. It is waiting (held until the Operator has answered an earlier message, so they go together) or confirm (hard to undo: it waits for a tap);
   * then, like a question, sent, done, failed (not delivered), lost (a change that was handed over and never answered), or stale (too old to go by itself).
   */
  state: z.enum(["", "waiting", "confirm", "sent", "done", "failed", "lost", "stale"]).default(""),
  /** What the Operator said (or why it couldn't). */
  answer: z.string().default(""),
  /** What the camera made of the thing in view when it was asked for: shown beside its exact code, which wins when they disagree. */
  looks: z.string().default(""),
  /** Made while the PC was busy: one card per sentence, in the words as said, with no tidying. */
  plain: z.boolean().default(false),
  /** Pictures that went with it, and whether they are private files (deleted when the Operator is done) or kept. */
  sent_pictures: z.object({ count: z.number(), private: z.boolean() }).nullish(),
});
export type Request = z.infer<typeof request>;

const Said = z.object({
  type: z.literal("said"),
  n: z.number(),
  text: z.string(),
  route: z.enum(["do", "look", "chat", "none"]),
  seen: z.string().default(""),
  thumbs: z.array(thumb).default([]),
});
const Deeper = z.object({
  type: z.literal("deeper"),
  n: z.number(),
  count: z.number(),
  thumbs: z.array(thumb).default([]),
});
const Answer = z.object({
  type: z.literal("answer"),
  n: z.number(),
  text: z.string(),
  say: z.number().optional(),
  /** Said aloud, but the card shows it: no bubble. */
  quiet: z.boolean().optional(),
});
const Req = z.object({ type: z.literal("req"), id: z.string() });
const Entries = z.discriminatedUnion("type", [Said, Deeper, Answer, Req]);

export const messageSchema = z.discriminatedUnion("type", [
  Said,
  Deeper,
  Answer,
  Req,
  z.object({ type: z.literal("history"), log: z.array(Entries), items: z.array(request) }),
  z.object({ type: z.literal("requests"), items: z.array(request) }),
  z.object({ type: z.literal("partial"), text: z.string() }),
  z.object({ type: z.literal("hush") }),
  z.object({ type: z.literal("seen"), kind: z.string(), text: z.string() }),
  /** busy: another program wants the PC's graphics card, so it is voice only, with no camera, until it is free. */
  z.object({
    type: z.literal("status"),
    ear: z.boolean(),
    voice: z.boolean(),
    busy: z.boolean().default(false),
  }),
  z.object({ type: z.literal("problem"), text: z.string() }),
  z.object({ type: z.literal("voice"), id: z.number(), phone: z.literal(true) }),
  z.object({ type: z.literal("pic"), id: z.string(), gone: z.literal(true) }),
]);
export type Message = z.infer<typeof messageSchema>;

export type Entry =
  | {
      kind: "said";
      n: number;
      text: string;
      route: "do" | "look" | "chat" | "none";
      seen: string;
      thumbs: Thumb[];
      closer?: { count: number; thumbs: Thumb[] };
    }
  | { kind: "answer"; n: number; text: string }
  | { kind: "card"; id: string };

export type View = {
  entries: Entry[];
  items: Request[];
  /** The words so far of what is being said now. */
  partial: string;
  /** How many pictures are being looked at, while it looks closer. */
  closer: number | null;
  /** A code the camera just read. `at` changes with every one, so the same code twice still shows. */
  code: { text: string; at: number } | null;
  /** Whether the PC's ear and voice are ready; null until it has said. */
  ready: { ear: boolean; voice: boolean } | null;
  problem: string | null;
  /** The PC is busy with something else: voice only. */
  busy: boolean;
};

export const empty: View = {
  entries: [],
  items: [],
  partial: "",
  closer: null,
  code: null,
  ready: null,
  problem: null,
  busy: false,
};

export type Action = Message | { type: "dismiss-problem" } | { type: "dismiss-code" };

const only = (entries: Entry[], items: Request[]) =>
  entries.filter((e) => e.kind !== "card" || items.some((r) => r.id === e.id));

/** Adds one entry to the conversation, in the order it came. */
function add(entries: Entry[], m: z.infer<typeof Entries>): Entry[] {
  if (m.type === "said")
    return [
      ...entries,
      { kind: "said", n: m.n, text: m.text, route: m.route, seen: m.seen, thumbs: m.thumbs },
    ];
  if (m.type === "answer") return [...entries, { kind: "answer", n: m.n, text: m.text }];
  if (m.type === "deeper")
    return entries.map((e) =>
      e.kind === "said" && e.n === m.n ? { ...e, closer: { count: m.count, thumbs: m.thumbs } } : e,
    );
  // A card goes in before its `requests` message arrives; that message removes it if it isn't there.
  return entries.some((e) => e.kind === "card" && e.id === m.id)
    ? entries
    : [...entries, { kind: "card", id: m.id }];
}

function build(log: z.infer<typeof Entries>[], items: Request[]): Entry[] {
  let entries: Entry[] = [];
  for (const m of log) entries = add(entries, m);
  return only(entries, items); // the log remembers cards for requests since removed
}

export function reduce(v: View, a: Action): View {
  switch (a.type) {
    case "history":
      return {
        ...v,
        entries: build(a.log, a.items),
        items: a.items,
        partial: "",
        closer: null,
      };
    case "requests":
      return { ...v, items: a.items, entries: only(v.entries, a.items) }; // a card whose request is gone leaves
    case "said":
      return { ...v, entries: add(v.entries, a), partial: "", problem: null };
    case "answer":
      return a.quiet ? v : { ...v, entries: add(v.entries, a), closer: null };
    case "deeper":
      return { ...v, entries: add(v.entries, a), closer: a.count };
    case "req":
      return { ...v, entries: add(v.entries, a) };
    case "partial":
      return { ...v, partial: a.text };
    case "hush":
      return { ...v, partial: "" };
    case "seen":
      return { ...v, code: { text: a.text, at: (v.code?.at ?? 0) + 1 } };
    case "status":
      return { ...v, ready: { ear: a.ear, voice: a.voice }, busy: a.busy };
    case "problem":
      return { ...v, problem: a.text };
    case "dismiss-problem":
      return { ...v, problem: null };
    case "dismiss-code":
      return { ...v, code: null };
    case "voice":
    case "pic":
      break; // for the speaker and the picture viewer, not the conversation
  }
  return v;
}
