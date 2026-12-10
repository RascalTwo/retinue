import { randomUUID } from "node:crypto";
import { type GmailEntry, MarkReadRequest, QueueBucket, QueueEntry } from "@r2/contracts";
import {
  entryName,
  listEntries,
  readEntry,
  rejectEntry,
  rejectedCount,
  removeEntry,
  spoolPath,
  writeEntry,
} from "@r2/contracts/spool";
import {
  type Composer,
  type Composition,
  MAX_BATCH,
  renderAlert,
  renderCommute,
  renderDream,
  renderMeeting,
  renderMessages,
  type SourceLabels,
} from "./compose.ts";
import type { HeraldDb } from "./db.ts";
import { log } from "./log.ts";
import { type Notifier, NotifyError } from "./notify.ts";
import { lastBoundary, type Schedule } from "./schedule.ts";

/** What a bucket does when its boundary arrives and there is nothing waiting. */
export type WhenEmpty = "quiet" | "say";

export interface BucketPlan {
  /** When this pile is delivered. Empty means every poll, which is what `now` is. */
  schedules: Schedule[];
  whenEmpty: WhenEmpty;
}

export interface CycleDeps {
  composer: Composer;
  notifier: Notifier;
  db: HeraldDb;
  queueRoot: string;
  /** Which Google account the Gmail deep links should open in. */
  sourceLabels: SourceLabels;
  /** One per bucket. `now` carries no schedules; `day` and `week` carry theirs. */
  plans: Record<QueueBucket, BucketPlan>;
  now?: () => Date;
}

export interface HeraldReport {
  /** Entries announced. A digest of eleven counts eleven. */
  sent: number;
  /** Discord messages actually written. A digest of eleven is usually one. */
  messages: number;
  /** Entries left where they were because the model could not be reached this cycle. */
  deferred: number;
  /** Entries moved aside this cycle because they could not be understood. */
  rejected: number;
  /** How many sit in `rejected/` in total. Announced whenever it is not zero. */
  rejectedWaiting: number;
}

/**
 * Announces whatever is due, oldest first.
 *
 * All three buckets go through the same drain. The only thing that differs between `now` and a
 * digest is when it fires and how many entries go into one model call — which is exactly the
 * "statistical, not structural" difference `SPEC.md` describes, and the reason there is no second
 * code path here to drift from this one.
 *
 * The ordering within a batch is the load-bearing part: send, then request mark-read, then delete.
 * A crash anywhere before the delete re-sends next cycle. That is a duplicate notification, which
 * is a nuisance — the alternative, clearing on read, drops the message silently, which is the
 * failure the system exists to prevent.
 */
export async function runCycle(deps: CycleDeps): Promise<HeraldReport> {
  const clock = deps.now ?? ((): Date => new Date());
  const now = clock();
  const report: HeraldReport = {
    sent: 0,
    messages: 0,
    deferred: 0,
    rejected: 0,
    rejectedWaiting: 0,
  };

  for (const bucket of QueueBucket.options) {
    const plan = deps.plans[bucket];
    const boundary = lastBoundary(plan.schedules, now);

    // A bucket with no schedule drains every poll. One with a schedule drains only when a boundary
    // has passed that has not already been delivered for.
    if (boundary !== null) {
      const delivered = deps.db.lastDeliveredBoundary(bucket);
      if (delivered !== null && delivered >= boundary) continue;
    }

    const drained = await drainBucket(deps, bucket, plan, boundary, clock, report);

    // Recorded only when the whole pile went out. A batch the model could not compose leaves the
    // boundary unmarked, so the next poll sixty seconds later tries the same delivery again.
    if (boundary !== null && drained) deps.db.recordDeliveredBoundary(bucket, boundary);
  }

  report.rejectedWaiting = await rejectedCount(deps.queueRoot);
  if (report.rejectedWaiting > 0) {
    log.warn("rejected.waiting", { count: report.rejectedWaiting });
  }
  return report;
}

/** Reads everything waiting in one bucket, announces it in batches, and says whether all of it went. */
async function drainBucket(
  deps: CycleDeps,
  bucket: QueueBucket,
  plan: BucketPlan,
  boundary: Date | null,
  clock: () => Date,
  report: HeraldReport,
): Promise<boolean> {
  const waiting: { path: string; entry: QueueEntry }[] = [];

  // The directory *is* the bucket — it is not repeated inside the entry.
  for (const path of await listEntries(spoolPath(deps.queueRoot, bucket))) {
    const result = await readEntry(path, QueueEntry);
    if (!result.ok) {
      // Never crash, never block the queue behind it, and never do it quietly — a rejected folder
      // nobody is told about is a hole in the system.
      await rejectEntry(deps.queueRoot, path, result.reason);
      report.rejected += 1;
      log.warn("entry.rejected", { path, reason: result.reason });
      continue;
    }
    waiting.push({ path, entry: result.value });
  }

  if (waiting.length === 0) {
    // Only a scheduled bucket can say anything here: `now` has no boundary, so an empty `now` pile
    // is simply an ordinary quiet minute rather than an occasion.
    if (boundary !== null && plan.whenEmpty === "say") {
      await deps.notifier.send(`📭 Nothing in the ${bucket} pile.`, bucket);
      report.messages += 1;
    }
    return true;
  }

  let complete = true;

  // Alerts go out first and never reach the composer. That bypass is the one branch this feature
  // adds, and it is unavoidable: an alert exists because something is broken, and the usual broken
  // thing is the very model that would be asked to word it. Handing it over would lose exactly the
  // message that matters, in exactly the situation it matters in.
  //
  // They lead the cycle rather than trail it because an alert explains the pile behind it — "the
  // classifier stopped answering" arriving after the mail it is explaining is a worse read.
  for (const item of waiting) {
    if (item.entry.type !== "alert") continue;
    await deps.notifier.send(renderAlert(item.entry), bucket);
    report.messages += 1;
    report.sent += 1;
    // Nothing is recorded in `announcements` and no mark-read is written: there is no mail behind
    // this to mark, and no model wording to review later. The two tables are about the mailbox, and
    // this entry never touched it.
    await removeEntry(item.path);
    log.info("alert.announced", { about: item.entry.alert.about });
  }

  // A meeting's items arrive structured, so they bypass the composer too — rendered, never worded.
  // Like an alert, nothing is recorded here: what was extracted is `clerk`'s fact, in its own
  // database. One entry may take several messages; a send that fails part-way re-sends the whole
  // entry next cycle, which is the usual duplicate-over-drop trade.
  for (const item of waiting) {
    if (item.entry.type !== "meeting") continue;
    const messages = renderMeeting(item.entry);
    for (const message of messages) await deps.notifier.send(message, bucket);
    report.messages += messages.length;
    report.sent += 1;
    await removeEntry(item.path);
    log.info("meeting.announced", {
      sha256: item.entry.meeting.sha256,
      items: item.entry.meeting.items.length,
      messages: messages.length,
    });
  }

  // A commute briefing is wording already written, so it is said verbatim like an alert.
  for (const item of waiting) {
    if (item.entry.type !== "commute") continue;
    await deps.notifier.send(renderCommute(item.entry), bucket);
    report.messages += 1;
    report.sent += 1;
    await removeEntry(item.path);
    log.info("commute.announced", {});
  }

  // A dream summary is wording already written too: said verbatim, the morning nudge to review.
  for (const item of waiting) {
    if (item.entry.type !== "dream") continue;
    await deps.notifier.send(renderDream(item.entry), bucket);
    report.messages += 1;
    report.sent += 1;
    await removeEntry(item.path);
    log.info("dream.announced", {});
  }

  // Only mail is composed, and the type says so — `compose` takes `GmailEntry[]`.
  const mail = waiting.filter(
    (item): item is { path: string; entry: GmailEntry } => item.entry.type === "gmail",
  );

  for (let i = 0; i < mail.length; i += MAX_BATCH) {
    const batch = mail.slice(i, i + MAX_BATCH);

    let composition: Composition;
    try {
      composition = await deps.composer.compose(batch.map((item) => item.entry));
    } catch (error) {
      // A model outage delays mail; it never loses it. Every entry stays exactly where it is and
      // goes out properly once the model is back, which is why there is no degraded wording here.
      // ponytail: an entry the model chokes on individually would retry forever. Nothing has ever
      // done that — the grammar constrains the shape — so no attempt counter until one does.
      log.warn("compose.failed", { bucket, count: batch.length, reason: (error as Error).message });
      report.deferred += batch.length;
      complete = false;
      continue;
    }

    const paths = new Map(batch.map((item) => [item.entry.id, item.path]));
    await announce(deps, bucket, composition, paths, clock(), report);
    if (composition.items.length < batch.length) complete = false;
  }

  return complete;
}

/** Sends one composition, then clears exactly the entries it actually covered. */
async function announce(
  deps: CycleDeps,
  bucket: QueueBucket,
  composition: Composition,
  paths: Map<string, string>,
  sentAt: Date,
  report: HeraldReport,
): Promise<void> {
  const messages = renderMessages(composition, deps.sourceLabels);
  for (const message of messages) {
    await deps.notifier.send(message, bucket);
  }
  report.messages += messages.length;

  // What the owner was handed, kept whole. A digest is one message covering many entries, so every
  // entry records the message it appeared in rather than its own line out of context.
  const text = messages.join("\n");

  for (const item of composition.items) {
    const entry = item.entry;
    deps.db.recordAnnouncement({
      entryId: entry.id,
      gmailId: entry.gmail.id,
      bucket,
      message: text,
      model: composition.model,
      sentAt: sentAt.toISOString(),
    });

    // Read state follows delivery. This request is the only way mail is ever marked read, and it
    // is written only now that the owner has actually been told.
    const request = MarkReadRequest.parse({
      id: randomUUID(),
      type: "gmail",
      // Carried straight from the entry. Without it the request says which message but not which
      // mailbox, and the drain would hand the id to whichever token it had — which 404s, reads as
      // "deleted since announced", and drops the request with read state silently lost.
      source: entry.source,
      gmailId: entry.gmail.id,
      entryId: entry.id,
      requestedAt: sentAt.toISOString(),
    });
    await writeEntry(
      spoolPath(deps.queueRoot, "mark-read"),
      entryName(request.id, sentAt),
      request,
    );

    const path = paths.get(entry.id);
    if (path !== undefined) await removeEntry(path);
    report.sent += 1;
  }
}

/** Wraps a cycle so the poll loop can tell "Discord is unreachable" from "stop". */
export async function runCycleSafely(
  deps: CycleDeps,
): Promise<{ report: HeraldReport } | { backOff: true } | { fatal: Error }> {
  try {
    return { report: await runCycle(deps) };
  } catch (error) {
    if (error instanceof NotifyError) {
      // The entry was not deleted, so it is re-sent next cycle rather than lost.
      log.warn("notify.failed", { reason: error.message });
      return { backOff: true };
    }
    return { fatal: error instanceof Error ? error : new Error(String(error)) };
  }
}
