import { z } from "zod";

/**
 * The four piles every message is sorted into. `never` is recorded by `steward` and goes no
 * further, which is why it is absent from {@link QueueBucket}.
 */
export const Verdict = z.enum(["now", "day", "week", "never"]);
export type Verdict = z.infer<typeof Verdict>;

/**
 * The buckets that correspond to a spool directory. `never` never reaches the queue.
 *
 * Deliberately *not* a field on a queue entry: an entry sitting in `queue/now/` is a `now` entry,
 * and writing it down a second time inside the file would be two homes for one fact.
 */
export const QueueBucket = z.enum(["now", "day", "week"]);
export type QueueBucket = z.infer<typeof QueueBucket>;

const isoDateTime = z.iso.datetime({ offset: true });

/**
 * What every queue entry carries regardless of where it came from.
 *
 * The queue is a transport and carries no judgement at all. Which model judged it, when, and why
 * are all `steward`'s own facts and live in `steward.sqlite`; the reader is handed the original
 * message and reaches its own conclusions.
 *
 * The classifier's reason used to travel with the entry. It was removed after measuring it: given
 * the same two real messages, composing with and without it produced no extra information one
 * time and *lost* information the other — an inherited "immediately" displaced a concrete "5:14 PM
 * on August 7th". Everything the reason said was derived from a message the reader already holds,
 * so feeding it across the seam only anchored one model on another's wording.
 */
const entryCore = {
  /** Identifies this spooled entry, not the thing it describes. */
  id: z.uuid(),
  /**
   * When the source received the message — for Gmail, its `internalDate`.
   *
   * Not the `Date:` header, which the sender writes and which is routinely wrong or forged, and
   * not when `steward` happened to scan it.
   */
  receivedAt: isoDateTime,
};

/**
 * A message that came from Gmail.
 *
 * `type` names the source, and the payload lives under a key of the same name — so adding a second
 * source is a new member of {@link QueueEntry} rather than a reshaping of this one, and a reader
 * can tell what it is holding without guessing from which fields happen to be present.
 */
export const GmailEntry = z.object({
  ...entryCore,
  type: z.literal("gmail"),
  /**
   * Which mailbox this arrived in — the account's own address, as Gmail reports it.
   *
   * Intrinsic, never configured. `steward` reads it back from the token via `users.getProfile`
   * rather than being told, so it cannot disagree with whatever that token actually opens. An
   * operator-chosen nickname could be typo'd or reused; an address resolved from the credential
   * cannot.
   *
   * Deliberately *not* in {@link entryCore}: an alert about the model being down belongs to no
   * mailbox, and a field every entry must carry would force a sentinel there. `herald` needs this
   * only for Gmail — the deep link and the mark-read request — so it lives where it is true.
   */
  source: z.string().min(1),
  /**
   * The link back to this message, in whatever mail app actually holds it.
   *
   * Built by the source, because only the source knows how to address itself: Gmail's link is
   * derivable from an address and an id, but Outlook's needs a mailbox URL `herald` never sees.
   * Deriving it downstream is how a corporate-tenant message came to be announced with a `mail.google.com`
   * link that renders "account temporarily unavailable".
   *
   * Optional only for entries written before this field existed. They are already in the spool and
   * must not be rejected on read for lacking it; `herald` falls back to {@link gmailPermalink},
   * which is exactly what produced their link before. Nothing writes an entry without one now.
   */
  permalink: z.string().min(1).optional(),
  gmail: z.object({
    /**
     * Gmail's own message id.
     *
     * Cannot be derived from {@link GmailEntry.gmail.raw}: the RFC 822 `Message-ID:` header is a
     * different identifier entirely. This is what mark-read and the deep link back to the mailbox
     * key on.
     */
    id: z.string().min(1),
    /**
     * The entire original message, RFC 822, base64url — exactly as Gmail returned it.
     *
     * Everything else about the message is derived from this by whoever needs it: sender, subject,
     * body, links. `steward` is the only component that can reach Gmail, so whatever it does not
     * carry across here is gone for good — and an earlier version of this system flattened HTML to
     * text before spooling, discarding every link in the inbox.
     */
    raw: z.string(),
  }),
});
export type GmailEntry = z.infer<typeof GmailEntry>;

/**
 * Something the system needs to say about itself.
 *
 * The second source, and it is not a message — it is **wording already written**. Everything else in
 * the queue hands `herald` an original and lets it decide what to say; an alert cannot, because the
 * thing it reports is usually the model that would have done the deciding. `steward` writes the
 * sentence and `herald` says it verbatim.
 *
 * That is the whole reason the split works: the service that can *detect* an outage is `steward` —
 * a model that will not answer means nothing gets classified, so nothing is spooled and `herald`
 * never notices anything is wrong. The service that can *speak* is `herald`. So the detection
 * travels down the same queue as the mail.
 */
export const AlertEntry = z.object({
  ...entryCore,
  type: z.literal("alert"),
  alert: z.object({
    /**
     * The sentence to send, as it will be sent. Bounded because Discord's own ceiling is 2000 and a
     * self-report that needs more than a couple of lines has failed at being one.
     */
    text: z.string().min(1).max(500),
    /**
     * What this is about.
     *
     * Not a raised/cleared flag: the wording carries that, and two facts about one alert in two
     * places is how they come to disagree. This is here so one kind of alert can be told apart
     * from another without parsing English.
     *
     * `source` is a mailbox `steward` has stopped polling — a refused token, usually. Which
     * mailbox is in the sentence rather than in a field, because that is what an alert *is* here:
     * wording already written. A model outage belongs to no mailbox and stays `model`.
     */
    about: z.enum(["model", "source"]),
  }),
});
export type AlertEntry = z.infer<typeof AlertEntry>;

/**
 * Something said later that changes or adds to an action item: called off, a new deadline, a new
 * owner, done, or more detail. Its own quote and time, found in the transcript like an item's.
 */
export const ItemUpdate = z.object({
  change: z.enum(["called-off", "moved", "reassigned", "done", "detail"]),
  /** One sentence saying what changed. */
  note: z.string().min(1),
  /** The new owner, when `reassigned`. */
  accountable: z.string().min(1).nullable(),
  /** The new timing words, when `moved`. */
  due: z.string().min(1).nullable(),
  saidAtSeconds: z.number().nonnegative(),
  quote: z.string().min(1),
});
export type ItemUpdate = z.infer<typeof ItemUpdate>;

/** One action item `clerk` pulled out of a recording, with the sentence that proves it. */
export const ActionItem = z.object({
  /** One imperative sentence. */
  action: z.string().min(1),
  /** A soft label: the same sentence has come back as two different kinds from two chunks. */
  kind: z.enum(["commitment", "request", "recommendation", "opportunity"]),
  /** Who was named as doing it, from what was said — never from steno's `speaker` fields. */
  accountable: z.string().min(1).nullable(),
  /**
   * The name came from context rather than being said outright: "Chad, can you…" then "Yeah, I'll
   * do it". Rendered as "Chad (likely)". Defaulted so entries spooled before it existed still parse.
   */
  accountableInferred: z.boolean().default(false),
  /** "I'll do it": the speaker took it on, identity unknown until speakers are trustworthy. */
  selfAssigned: z.boolean(),
  /** The words used for timing ("by Friday"), never a computed date. */
  due: z.string().min(1).nullable(),
  /**
   * Seconds into the recording, found by locating {@link ActionItem.quote} in the transcript —
   * never the model's own figure, which has been measured wrong by a constant ~2,000s.
   */
  saidAtSeconds: z.number().nonnegative(),
  /** Verbatim from the transcript, untruncated. An item whose quote cannot be found never gets here. */
  quote: z.string().min(1),
  /**
   * Everything said about it later, in time order, however far apart. `accountable` and `due` above
   * already carry the latest owner and timing. A call-off or "done" never changes the item itself:
   * links were measured wrong 3 times in 10, so it is posted as a hint for a human to judge.
   */
  updates: z.array(ItemUpdate).default([]),
});
export type ActionItem = z.infer<typeof ActionItem>;

/**
 * A recorded meeting's action items — `clerk`'s output, the third source.
 *
 * This one **does** carry judgement across the seam, which is what ADR 0003 forbids for mail; its
 * 2026-10-11 amendment is why that is acceptable here. steno keeps the transcript forever and any
 * reader can fetch it again by `machine`/`path`/`sha256`, so nothing is unrecoverable — and the
 * items arrive structured, so `herald` renders them without a model.
 */
export const MeetingEntry = z.object({
  ...entryCore,
  type: z.literal("meeting"),
  meeting: z.object({
    /** steno's machine id: `records/<machine>/…`. */
    machine: z.string().min(1),
    /** The record's path under `records/<machine>/`, i.e. the mirrored media path plus `.json`. */
    path: z.string().min(1),
    /** steno's media hash. With `machine`, the way back to the original. */
    sha256: z.string().min(1),
    /** Whatever consolidation called it, or null if consolidation gave nothing usable. */
    title: z.string().min(1).nullable(),
    /** Distinct meetings in one recording, when consolidation reports more than one. */
    meetings: z.array(z.string()),
    /** When recording started, from OBS's filename — local wall-clock, `YYYY-MM-DD HH:MM`. */
    startedAt: z.string().nullable(),
    durationSeconds: z.number().nonnegative(),
    /**
     * steno's `capture.remote`. `silent` or `partial` means only the mic was heard; null means
     * the record predates the check, which is unknown rather than bad.
     */
    callAudio: z.enum(["ok", "partial", "silent", "absent-track"]).nullable(),
    /** Possibly empty: "no action items found" is still announced, as the liveness signal. */
    items: z.array(ActionItem),
    /** Updates the linking pass could not tie to any item: posted on their own, never dropped. */
    unlinked: z.array(ItemUpdate).default([]),
  }),
});
export type MeetingEntry = z.infer<typeof MeetingEntry>;

/**
 * Today's commute glare briefing — `outrider`'s output, the fourth source.
 *
 * Wording already written, like an alert: `outrider` does the sun-and-route arithmetic and `herald`
 * says the result verbatim, because a model rewording departure times could only get one wrong.
 */
export const CommuteEntry = z.object({
  ...entryCore,
  type: z.literal("commute"),
  commute: z.object({
    /** The message, as it will be sent. Bounded well under Discord's 2000. */
    text: z.string().min(1).max(1500),
  }),
});
export type CommuteEntry = z.infer<typeof CommuteEntry>;

/**
 * A night's dream summary — the `dream` skill's output (ai-setup), the fifth source.
 *
 * Wording already written, like a commute briefing: `nightly.sh` counts what is waiting for review
 * and `herald` says it verbatim. Its whole job is the morning nudge, because proposals nobody is
 * told about are proposals nobody judges.
 */
export const DreamEntry = z.object({
  ...entryCore,
  type: z.literal("dream"),
  dream: z.object({
    /** The message, as it will be sent. Bounded well under Discord's 2000. */
    text: z.string().min(1).max(1500),
  }),
});
export type DreamEntry = z.infer<typeof DreamEntry>;

/**
 * One spooled item awaiting announcement.
 *
 * A discriminated union, as promised — mail was simply the first source, an alert is the second
 * a meeting's action items the third,
 * a commute briefing the fourth,
 * and a dream summary the fifth.
 * Readers narrow on `type` and the compiler makes them: `SOURCE_EMOJI` in `herald`'s composer is a
 * `Record` over exactly these types precisely so a new one cannot be added without deciding what it
 * looks like.
 */
export const QueueEntry = z.discriminatedUnion("type", [
  GmailEntry,
  AlertEntry,
  MeetingEntry,
  CommuteEntry,
  DreamEntry,
]);
export type QueueEntry = z.infer<typeof QueueEntry>;

/**
 * The Phoenix session key for one message — the string that puts a classification and the wording
 * it produced side by side, across two projects a trace could never span.
 *
 * Here rather than in either service because both must build it *identically* and neither owns it.
 * If the two ever disagreed the halves would stop meeting and reviewing would show half the picture
 * with nothing said — the kind of drift a shared function makes impossible and a test only catches
 * after the fact.
 *
 * Qualified by source because Phoenix looks a session up by id alone, with no project *and* no
 * mailbox filter, and a Gmail message id carries no mailbox identity: it is a millisecond timestamp
 * with 20 random bits under it. Two mailboxes sharing one would merge two unrelated messages into a
 * single review session, and judging one would annotate both. That needs a same-millisecond arrival
 * and a one-in-a-million match, so it will not happen — but the dataset every judgement is built on
 * is not where you trust an id format nobody documents.
 */
export function sessionId(source: string, messageId: string): string {
  return `${source}:${messageId}`;
}

/**
 * The deep link back to a message in Gmail.
 *
 * Here rather than in `herald` because both services need the identical string and neither owns it:
 * `steward` writes it onto the entry as {@link GmailEntry.permalink}, and `herald` still builds it
 * for entries spooled before that field existed.
 *
 * `?authuser=<address>` rather than the usual `/u/<n>/`. A numeric index means "whichever Google
 * account this browser signed into first", which on a machine with a work account and a personal one
 * is a coin flip — and putting the address in the `/u/` slot instead does not work at all, it returns
 * Gmail's "account temporarily unavailable" page. `authuser` is what Google itself uses to
 * disambiguate, and it was checked against the live mailbox rather than assumed.
 *
 * `#all/` rather than `#inbox/` so the link still resolves once the mail has been archived.
 */
export function gmailPermalink(gmailId: string, account: string): string {
  return `https://mail.google.com/mail/?authuser=${account}#all/${gmailId}`;
}

/**
 * `herald` asking `steward` to mark a message read, written only after a successful send.
 * Read state follows delivery, so this is the only way read state ever changes.
 */
export const MarkReadRequest = z.object({
  id: z.uuid(),
  type: z.literal("gmail"),
  /**
   * Which mailbox {@link MarkReadRequest.gmailId} belongs to. Copied from the entry that was
   * announced.
   *
   * Load-bearing, and the reason is not obvious: the Gmail API is scoped by user, so asking one
   * account's token to mark another account's message id does not fail loudly — it 404s, `markRead`
   * reports `gone`, and the request is dropped as "deleted since it was announced". Read state
   * would be lost with nothing said. A watcher drains only its own requests and leaves the rest.
   */
  source: z.string().min(1),
  gmailId: z.string().min(1),
  /** The queue entry whose delivery triggered this, for tracing one to the other. */
  entryId: z.uuid(),
  requestedAt: isoDateTime,
});
export type MarkReadRequest = z.infer<typeof MarkReadRequest>;
