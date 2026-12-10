import { randomUUID } from "node:crypto";
import { MarkReadRequest, type QueueBucket, QueueEntry } from "@r2/contracts";
import {
  entryName,
  listEntries,
  readEntry,
  rejectEntry,
  removeEntry,
  spoolPath,
  writeEntry,
} from "@r2/contracts/spool";
import type { Classification, Classifier } from "./classify.ts";
import type { StewardDb } from "./db.ts";
import { GmailError, type Mailbox, type MarkReadOutcome } from "./gmail.ts";
import { log } from "./log.ts";
import { McpError } from "./mcp.ts";

export interface CycleDeps {
  /**
   * One per mailbox. Polled in order, and — the load-bearing part — *independently*: a mailbox that
   * fails takes only its own turn down with it.
   */
  mailboxes: Mailbox[];
  classifier: Classifier;
  db: StewardDb;
  queueRoot: string;
  maxMessagesPerCycle: number;
  /** Injectable clock, so tests can assert on timestamps without sleeping. */
  now?: () => Date;
}

export interface CycleReport {
  examined: number;
  alreadySeen: number;
  /** Messages that 404'd between listing and fetching. Skipped, never retried. */
  gone: number;
  spooled: Record<QueueBucket, number>;
  never: number;
  markReadDrained: number;
  /** Requests Gmail refused to honour, still queued. Non-zero means the scope is missing. */
  markReadDenied: number;
  /**
   * Requests belonging to a mailbox this cycle could not act for. Left in place, never deleted.
   */
  markReadForeign: number;
  rejected: number;
  /** Mailboxes that took a full turn this cycle. */
  polled: number;
  /** Mailboxes refused outright — announced once, skipped until whatever is wrong is fixed. */
  dead: number;
  /**
   * Browser sources whose browser was not there. Logged, never announced — a shut laptop is not
   * news. Counted so a source that is quietly unreachable for days is still visible in the log.
   */
  unreachable: number;
  resynced: boolean;
  /** Gmail had more than this cycle could take. Benign incrementally, lossy during a resync. */
  truncated: boolean;
  cursorAdvanced: boolean;
  /** At least one mailbox asked to be paced. The loop waits longer; nothing was lost. */
  paced: boolean;
}

function emptyReport(): CycleReport {
  return {
    examined: 0,
    alreadySeen: 0,
    gone: 0,
    spooled: { now: 0, day: 0, week: 0 },
    never: 0,
    markReadDrained: 0,
    markReadDenied: 0,
    markReadForeign: 0,
    rejected: 0,
    polled: 0,
    dead: 0,
    unreachable: 0,
    resynced: false,
    truncated: false,
    cursorAdvanced: false,
    paced: false,
  };
}

/**
 * Whether this process has already said the mailbox is refusing writes.
 *
 * One line per start rather than one per request per cycle: every queued request fails while the
 * scope is missing, so the honest report would otherwise be several thousand identical lines a day
 * — the same repetition task H removed from the outage alert.
 */
let deniedReported = false;

/**
 * Drains `queue/mark-read/`, which is how `steward` stays the only thing holding write access to
 * the mailbox.
 *
 * This is the *only* place in the system that writes to Gmail, and it is reached only after
 * `herald` has already announced the message. Read state follows delivery, so a wrong verdict can
 * send mail to the wrong pile but can never mark unseen mail as read: `never` is never queued, so
 * it is never announced, so it never arrives here.
 */
async function drainMarkRead(
  deps: CycleDeps,
  live: Map<string, Mailbox>,
  report: CycleReport,
): Promise<void> {
  const clock = deps.now ?? ((): Date => new Date());
  const dir = spoolPath(deps.queueRoot, "mark-read");

  for (const path of await listEntries(dir)) {
    const result = await readEntry(path, MarkReadRequest);
    if (!result.ok) {
      await rejectEntry(deps.queueRoot, path, result.reason);
      report.rejected += 1;
      // Announced, not swallowed: a rejected folder nobody is told about is a hole in the system.
      log.warn("mark-read.rejected", { path, reason: result.reason });
      continue;
    }

    const mailbox = live.get(result.value.source);
    if (mailbox === undefined) {
      // Not ours to act on — a mailbox whose token is dead this cycle, or one belonging to some
      // other watcher sharing this queue. **Left in place, never deleted.** Handing the id to the
      // wrong token would 404, read as `gone`, and drop the request: read state lost with nothing
      // said. Waiting costs nothing, because the request is the only record that this message is
      // owed a mark.
      report.markReadForeign += 1;
      continue;
    }

    let outcome: MarkReadOutcome;
    try {
      outcome = await mailbox.markRead(result.value.gmailId);
    } catch (error) {
      // Per request, not per drain: one mailbox being paced must not stop another's requests being
      // honoured. The request is left where it is either way — `continue` without removing it —
      // which is what makes pacing cost nothing but a wait.
      await noteSourceFault(deps, result.value.source, error, report, clock());
      continue;
    }

    if (outcome === "denied") {
      // Kept, not dropped and not fatal. The mailbox is refusing writes — a token still carrying
      // `gmail.readonly` — and the request is the only record that this message was owed a mark.
      // Leaving it queued means the backlog drains by itself the moment the scope is granted.
      report.markReadDenied += 1;
      if (!deniedReported) {
        deniedReported = true;
        log.error("mark-read.denied", {
          gmailId: result.value.gmailId,
          note: "Gmail refused the write — the token needs the gmail.modify scope. Requests are kept and will drain once it is granted.",
        });
      }
      continue;
    }

    if (outcome === "gone") {
      // Deleted since it was announced. No attempt can ever succeed, so the request is dropped
      // rather than retried forever — and nothing is recorded, because nothing was marked.
      await removeEntry(path);
      log.info("mark-read.gone", { gmailId: result.value.gmailId });
      continue;
    }

    deps.db.recordMarkedRead(
      result.value.source,
      result.value.gmailId,
      result.value.entryId,
      result.value.requestedAt,
      clock(),
    );
    await removeEntry(path);
    report.markReadDrained += 1;
  }
}

/**
 * How long an outage lasted, in words rather than in milliseconds.
 *
 * Round numbers on purpose: the owner wants to know whether they missed ten minutes or overnight,
 * and "14 minutes" answers that where "13m 47s" only looks precise.
 */
export function howLong(since: Date, until: Date): string {
  const minutes = Math.round((until.getTime() - since.getTime()) / 60_000);
  if (minutes < 1) return "less than a minute";
  if (minutes === 1) return "a minute";
  if (minutes < 60) return `${String(minutes)} minutes`;
  const hours = Math.round(minutes / 60);
  return hours === 1 ? "an hour" : `${String(hours)} hours`;
}

/** Spools something the system needs to say about itself, into the pile that is read immediately. */
async function spoolAlert(
  deps: CycleDeps,
  about: "model" | "source",
  text: string,
  at: Date,
): Promise<void> {
  const entry = QueueEntry.parse({
    id: randomUUID(),
    type: "alert",
    // For mail this is when the message arrived. For an alert the event *is* the noticing, so the
    // two are the same moment.
    receivedAt: at.toISOString(),
    // Which mailbox a `source` alert is about lives in the sentence, not in a field: an alert is
    // wording already written, and `about` exists only so one kind can be told from another
    // without parsing English.
    alert: { text, about },
  });
  await writeEntry(spoolPath(deps.queueRoot, "now"), entryName(entry.id, at), entry);
}

/**
 * Says the model is back, if it is and if anyone was told it was not.
 *
 * Asked at the top of every cycle rather than after a successful classification, because a quiet
 * inbox produces no classifications — and an outage that ends during a quiet hour is exactly when
 * the owner is most likely to still be waiting to hear.
 */
async function checkOutageEnded(deps: CycleDeps, at: Date): Promise<void> {
  const since = deps.db.outageSince("model", "");
  if (since === null) return;
  if (!(await deps.classifier.reachable())) return;

  deps.db.closeOutage("model", "");
  await spoolAlert(
    deps,
    "model",
    `The classifier is answering again, after ${howLong(since, at)}. Anything held while it was down goes out from here.`,
    at,
  );
  log.info("model.recovered", { since: since.toISOString() });
}

/**
 * Says a mailbox has stopped being readable, once, and carries on with the others.
 *
 * This is the second door failure comes through, and the one N mailboxes opened. A refused token is
 * `fatal` to Gmail's way of thinking and used to exit the process — which with one mailbox was
 * merely loud, and with several would mean an expired work token silently stopping personal mail
 * from being classified at all. Nothing about that failure is worth taking the other mailboxes
 * down for, and everything about it is worth saying out loud.
 */
async function markSourceDead(
  deps: CycleDeps,
  source: string,
  reason: string,
  at: Date,
): Promise<void> {
  log.error("source.dead", { source, reason });
  if (!deps.db.openOutage("source", source, at, reason)) return;
  await spoolAlert(
    deps,
    "source",
    // The reason arrives as a whole clause rather than a code, because two kinds of source fail
    // here now and only the caller knows which: Gmail refuses a credential, a browser answers with
    // the wrong page. A sentence built around "Gmail refused" would be a lie half the time.
    `${source} is not being read — ${reason.slice(0, 160)}. Every other mailbox is unaffected. Mail already in it is not lost, but nothing new from it will be sorted until it is working again.`,
    at,
  );
}

/** Says a mailbox is readable again, if anyone was told it was not. */
async function checkSourceRecovered(deps: CycleDeps, source: string, at: Date): Promise<void> {
  const since = deps.db.outageSince("source", source);
  if (since === null) return;
  deps.db.closeOutage("source", source);
  await spoolAlert(
    deps,
    "source",
    `${source} is being read again, after ${howLong(since, at)}. Anything that arrived while it was unreachable is still in the mailbox and gets sorted from here.`,
    at,
  );
  log.info("source.recovered", { source, since: since.toISOString() });
}

/**
 * Says the model has stopped answering — once, however long it lasts.
 *
 * This is the whole reason the alert travels down the queue: `steward` is the only service that can
 * notice. A model that will not answer means nothing is classified, so nothing is spooled, so
 * `herald` sees an ordinary quiet minute. It would stay silent in exactly the case that matters.
 */
async function raiseOutage(deps: CycleDeps, error: unknown, at: Date): Promise<void> {
  const reason = error instanceof Error ? error.message : String(error);
  log.warn("model.unreachable", { reason });
  if (!deps.db.openOutage("model", "", at, reason)) return;

  await spoolAlert(
    deps,
    "model",
    `The classifier stopped answering — ${reason.slice(0, 200)}. Mail is being held, not lost: it is still in every mailbox and goes out once the model is back.`,
    at,
  );
}

/**
 * What to do about a mailbox that just failed.
 *
 * The distinction is Gmail's own, and it is the whole point of doing this per mailbox: a refusal is
 * permanent until a human re-consents, so it is announced and the mailbox is set aside. Pacing or a
 * sick API is temporary and costs nothing — the cursor did not move — so it is noted and retried
 * without a word. Announcing the temporary ones would train the owner to ignore the channel that
 * has to work when it matters.
 *
 * Anything that is not a Gmail fault is rethrown. A bug in this service is not a mailbox problem
 * and must not be quietly absorbed into one.
 */
async function noteSourceFault(
  deps: CycleDeps,
  subject: string,
  error: unknown,
  report: CycleReport,
  at: Date,
): Promise<void> {
  // A browser source draws the same line in its own vocabulary. `unreachable` is Chrome being
  // closed — a state the owner created, so it is logged and retried and never announced, or they
  // would get a DM every evening and another every morning. `broken` is Chrome answering with the
  // wrong page: signed out, session expired, selectors moved. Nobody knows but this machine, so it
  // is announced exactly like a refused token.
  if (error instanceof McpError) {
    if (error.fault === "unreachable") {
      report.unreachable += 1;
      log.warn("browser.unreachable", { subject, reason: error.message });
      return;
    }
    report.dead += 1;
    await markSourceDead(deps, subject, error.message, at);
    return;
  }
  if (!(error instanceof GmailError)) throw error;
  const { fault } = error;
  if (fault.kind === "paced" || fault.kind === "unwell") {
    report.paced = true;
    log.warn("gmail.retryable", {
      subject,
      kind: fault.kind,
      status: fault.status,
      reason: fault.reason,
    });
    return;
  }
  report.dead += 1;
  await markSourceDead(
    deps,
    subject,
    `Gmail refused its credentials (${"reason" in fault ? fault.reason : fault.kind})`,
    at,
  );
}

/**
 * One mailbox's turn: read what is new, judge it, record it, spool it.
 *
 * The cursor advances only at the very end, and only if nothing forced an early exit. Saving it
 * mid-batch is how a cursor walks past mail that was never classified.
 */
async function pollSource(
  deps: CycleDeps,
  source: string,
  mailbox: Mailbox,
  report: CycleReport,
): Promise<void> {
  const clock = deps.now ?? ((): Date => new Date());
  const cursor = deps.db.getCursor(source);
  const listed = await mailbox.listNew(cursor, deps.maxMessagesPerCycle);
  report.polled += 1;
  report.resynced ||= listed.resynced;
  report.truncated ||= listed.truncated;
  if (listed.resynced) {
    log.warn("cursor.expired", { source, cursor, replacedWith: listed.historyId });
  }
  if (listed.truncated) {
    if (listed.resynced || cursor === null) {
      // The lossy case, and the only one worth shouting about. The scan is bounded by design, but
      // mail inside the window is being passed over for good and a silent inbox looks like an
      // empty one — the exact way r2-pa went blind for three days without anyone noticing.
      log.warn("resync.truncated", {
        source,
        took: listed.ids.length,
        windowDays: "see RESYNC_DAYS",
        note: "older mail inside the window will not be classified; widen MAX_MESSAGES_PER_CYCLE to reach it",
      });
    } else {
      // Benign: the cursor is parked on the last record consumed, so the rest arrives next cycle.
      log.info("backlog.pending", {
        source,
        took: listed.ids.length,
        cursorParkedAt: listed.historyId,
      });
    }
  }

  for (const id of listed.ids) {
    report.examined += 1;

    if (deps.db.hasSeen(source, id)) {
      report.alreadySeen += 1;
      continue;
    }

    const message = await mailbox.fetch(id);
    if (message === null) {
      // Deleted between listing and fetching. Skipping is correct here and only here — a `fetch`
      // that fails any other way throws, and the cursor stays put.
      report.gone += 1;
      log.info("message.gone", { source, id });
      continue;
    }

    const cataloguedAt = clock();
    let classification: Classification;
    try {
      classification = await deps.classifier.classify(source, message);
    } catch (error) {
      // This mailbox's turn ends here, deliberately, and the cursor below is never reached: this
      // message and everything behind it stays unclassified and unrecorded, so the next cycle
      // reads exactly the same mail again. That is what "delayed, never lost" is made of — the
      // alternative, carrying on to the next message, would work through the whole batch failing
      // one at a time and could advance the cursor past mail nobody ever judged.
      //
      // Only *this* mailbox stops. The model is shared, so the next one will almost certainly fail
      // the same way — and be deduped into the same single alert — but that is for it to discover.
      // A `return` here rather than a throw is what keeps one sick mailbox from freezing the rest.
      await raiseOutage(deps, error, clock());
      return;
    }

    let entryId: string | null = null;
    if (classification.verdict !== "never") {
      const entry = QueueEntry.parse({
        id: randomUUID(),
        type: "gmail",
        receivedAt: message.receivedAt,
        reason: classification.reason,
        // Which mailbox it came from travels with it. `herald` needs it to name the right mailbox
        // on the mark-read request, and to head the right group in a digest.
        source,
        // So does the link back to it. Built here because only the mailbox knows how to address
        // itself — `herald` never sees an Outlook URL, and deriving one from the address produced
        // a `mail.google.com` link for corporate-tenant mail that opens "account temporarily unavailable".
        permalink: mailbox.permalink(source, message.id),
        gmail: { id: message.id, raw: message.raw },
      });

      // The entry is spooled *before* the decision is recorded. Recording first and crashing here
      // would mark the message seen with nothing queued — a silent drop, which is the failure this
      // whole system exists to prevent. This order risks a duplicate entry instead, which is a
      // nuisance.
      // The bucket is the directory, and only the directory. Writing it inside the file too would
      // be a second home for one fact, and the two could disagree.
      const bucket = classification.verdict;
      await writeEntry(spoolPath(deps.queueRoot, bucket), entryName(entry.id, cataloguedAt), entry);
      entryId = entry.id;
      report.spooled[bucket] += 1;
    } else {
      report.never += 1;
    }

    deps.db.recordDecision({
      source,
      gmailId: message.id,
      threadId: message.threadId,
      verdict: classification.verdict,
      reason: classification.reason,
      model: classification.model,
      sender: message.from,
      subject: message.subject,
      receivedAt: message.receivedAt,
      cataloguedAt: cataloguedAt.toISOString(),
      entryId,
    });
  }

  if (listed.historyId !== null) {
    deps.db.setCursor(source, listed.historyId, clock());
    report.cursorAdvanced = true;
  }
}

/**
 * One poll across every mailbox.
 *
 * Addresses are resolved first, because which mailboxes answered decides which mark-read requests
 * this cycle is allowed to act on — a request for a mailbox that did not answer is left alone
 * rather than handed to the wrong token.
 *
 * Every mailbox is then taken in turn inside its own `try`. That is the load-bearing line of this
 * function: one dead token, one expired cursor, one refused mailbox stops itself and nothing else.
 */
export async function runCycle(deps: CycleDeps): Promise<CycleReport> {
  const clock = deps.now ?? ((): Date => new Date());
  const report = emptyReport();

  const live = new Map<string, Mailbox>();
  for (const mailbox of deps.mailboxes) {
    try {
      const source = await mailbox.source();
      live.set(source, mailbox);
      await checkSourceRecovered(deps, source, clock());
      // A mailbox that has never resolved was announced under its label, so that outage has to be
      // closed under the same name — otherwise the row outlives the problem and silently suppresses
      // the next alert for this mailbox.
      if (deps.db.closeOutage("source", mailbox.label) !== null) {
        log.info("source.identified", { source, was: mailbox.label });
      }
    } catch (error) {
      await noteSourceFault(deps, mailbox.label, error, report, clock());
    }
  }

  await drainMarkRead(deps, live, report);
  await checkOutageEnded(deps, clock());

  for (const [source, mailbox] of live) {
    try {
      await pollSource(deps, source, mailbox, report);
    } catch (error) {
      await noteSourceFault(deps, source, error, report, clock());
    }
  }

  return report;
}

/**
 * Which mailboxes get a turn this cycle, and marks them as having had one.
 *
 * Sources do not share one beat, and no longer even share one kind of beat. Each mailbox carries
 * its own {@link Beat} — every cycle for the work inbox, hourly or daily for the quiet ones, and
 * half-hourly for the browser, which cannot be driven at Gmail's rate without being both wasteful
 * and conspicuous. A mailbox that is not due is left out of the cycle entirely rather than
 * half-served — not resolved, not polled, and its mark-read requests left queued as
 * `markReadForeign`, which is exactly the "not ours to act on this cycle" the multi-mailbox work
 * already built. Marking read is a browser action and belongs on the browser's beat.
 *
 * `lastPolled` is the caller's, keyed by mailbox rather than by address, because a mailbox that has
 * never answered has no address yet. In memory rather than in the database on purpose: after a
 * restart every source takes a turn immediately, which is what you want — the first cycle after a
 * boot is when you most want to know whether the browser path still works. It also means a mailbox
 * can never be starved by a schedule the process keeps restarting past.
 */
export function mailboxesDue(
  mailboxes: Mailbox[],
  lastPolled: Map<Mailbox, Date>,
  now: Date,
): Mailbox[] {
  return mailboxes.filter((mailbox) => {
    const previous = lastPolled.get(mailbox);
    if (previous !== undefined && !mailbox.beat.due(previous, now)) return false;
    lastPolled.set(mailbox, now);
    return true;
  });
}

/**
 * Wraps a cycle so a poll loop can tell "back off" apart from "stop".
 *
 * Gmail faults no longer reach here — {@link noteSourceFault} handles them per mailbox, because a
 * fault belongs to the mailbox that caused it and never to the process. What is left is the case
 * that really should stop everything: a bug, a broken database, a queue that cannot be written.
 */
export async function runCycleSafely(
  deps: CycleDeps,
): Promise<{ report: CycleReport } | { fatal: Error }> {
  try {
    // Whether to back off is `report.paced`, not a separate return: with several mailboxes a cycle
    // can both be paced by one and do real work for another, and a `backOff` that replaced the
    // report would throw away everything the others did.
    return { report: await runCycle(deps) };
  } catch (error) {
    return { fatal: error instanceof Error ? error : new Error(String(error)) };
  }
}
