import { mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";
import type { Verdict } from "@r2/contracts";

/**
 * The two things that can stop working.
 *
 * `model` is shared by every mailbox — one Ollama, one outage, one alert. `source` is one mailbox
 * whose token Gmail has refused, which the others carry on without.
 */
export type OutageKind = "model" | "source";

export interface Decision {
  /** Which mailbox this was judged for — the account's own address. */
  source: string;
  gmailId: string;
  threadId: string;
  verdict: Verdict;
  reason: string;
  model: string;
  sender: string;
  subject: string;
  receivedAt: string;
  /** When `steward` catalogued it — not when the source received it. Those differ by hours. */
  cataloguedAt: string;
  /** The spooled entry this produced, or null for `never`, which goes no further. */
  entryId: string | null;
}

/**
 * The operational record: what was decided, what has been seen, what has been marked read.
 *
 * `decisions` is permanent and is the dataset everything later is built on. It doubles as the
 * dedup table — a message is "seen" exactly when it has a row — which is why replay is a matter of
 * deleting rows rather than of a flag.
 */
export class StewardDb {
  private readonly db: DatabaseSync;

  constructor(path: string) {
    if (path !== ":memory:") mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec("PRAGMA journal_mode = WAL");
    this.db.exec(`
      -- Keyed by (source, gmail_id) rather than by the id alone. A Gmail message id turns out to
      -- be a millisecond timestamp shifted left 20 bits with 20 random bits under it — measured
      -- across all 20 real ids in this database, 2026-08-09 — so it carries no mailbox identity
      -- and two mailboxes collide only on a same-millisecond arrival that also matches 20 random
      -- bits. That will not happen here. The key is compound anyway, because the alternative is
      -- depending on the collision properties of a format Google documents nowhere.
      --
      -- The source column is not merely insurance: it is what says which mailbox a judgement was
      -- made for, and without it this table cannot answer the question the review loop exists to
      -- ask.
      CREATE TABLE IF NOT EXISTS decisions (
        source      TEXT NOT NULL,
        gmail_id    TEXT NOT NULL,
        thread_id   TEXT NOT NULL,
        verdict     TEXT NOT NULL,
        reason      TEXT NOT NULL,
        model       TEXT NOT NULL,
        sender      TEXT NOT NULL,
        subject     TEXT NOT NULL,
        received_at TEXT NOT NULL,
        catalogued_at TEXT NOT NULL,
        entry_id    TEXT,
        PRIMARY KEY (source, gmail_id)
      );
      -- One row per mailbox. Two mailboxes have two histories, and sharing a cursor between them
      -- loses mail rather than duplicating it.
      CREATE TABLE IF NOT EXISTS cursor (
        source     TEXT PRIMARY KEY,
        history_id TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );
      -- ponytail: keyed by gmail_id alone, so the same id marked in two mailboxes keeps one row.
      -- Nothing in the service reads this table — it is a record, not a decision — so the ceiling
      -- is a lost audit line in a case that needs a same-millisecond collision. Widen the key to
      -- (source, gmail_id) if anything ever queries it.
      CREATE TABLE IF NOT EXISTS marked_read (
        gmail_id     TEXT PRIMARY KEY,
        source       TEXT NOT NULL,
        entry_id     TEXT NOT NULL,
        requested_at TEXT NOT NULL,
        marked_at    TEXT NOT NULL
      );
      -- A row's presence *is* the open outage. In the database rather than in memory because the
      -- service is restarted by launchd on every fatal: an outage remembered in a variable would
      -- announce itself again on every restart, which is precisely the repetition the alert exists
      -- to avoid.
      --
      -- Keyed by (kind, subject) so one table covers both things that can stop working: the model,
      -- which is shared by every mailbox and so has an empty subject, and a single mailbox whose
      -- token has been refused. Two tables would mean writing "announce once, however long it
      -- lasts" twice, and the second copy is the one that would drift.
      CREATE TABLE IF NOT EXISTS outage (
        kind       TEXT NOT NULL,
        subject    TEXT NOT NULL,
        started_at TEXT NOT NULL,
        reason     TEXT NOT NULL,
        PRIMARY KEY (kind, subject)
      );
    `);
  }

  /** True once a message has a decision row in that mailbox, whatever that decision was. */
  hasSeen(source: string, gmailId: string): boolean {
    const row = this.db
      .prepare("SELECT 1 FROM decisions WHERE source = ? AND gmail_id = ?")
      .get(source, gmailId);
    return row !== undefined;
  }

  /**
   * Records one decision, including `never`. A system that logs only what it acted on cannot show
   * you what it wrongly ignored, and those are the mistakes worth finding.
   */
  recordDecision(decision: Decision): void {
    this.db
      .prepare(
        `INSERT OR REPLACE INTO decisions
           (source, gmail_id, thread_id, verdict, reason, model, sender, subject, received_at, catalogued_at, entry_id)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(
        decision.source,
        decision.gmailId,
        decision.threadId,
        decision.verdict,
        decision.reason,
        decision.model,
        decision.sender,
        decision.subject,
        decision.receivedAt,
        decision.cataloguedAt,
        decision.entryId,
      );
  }

  decisionsFor(source: string, gmailId: string): Decision | null {
    const row = this.db
      .prepare("SELECT * FROM decisions WHERE source = ? AND gmail_id = ?")
      .get(source, gmailId) as Record<string, string | null> | undefined;
    if (row === undefined) return null;
    return {
      source: row.source ?? "",
      gmailId: row.gmail_id ?? "",
      threadId: row.thread_id ?? "",
      verdict: (row.verdict ?? "never") as Verdict,
      reason: row.reason ?? "",
      model: row.model ?? "",
      sender: row.sender ?? "",
      subject: row.subject ?? "",
      receivedAt: row.received_at ?? "",
      cataloguedAt: row.catalogued_at ?? "",
      entryId: row.entry_id ?? null,
    };
  }

  countByVerdict(): Record<string, number> {
    const rows = this.db
      .prepare("SELECT verdict, COUNT(*) AS n FROM decisions GROUP BY verdict")
      .all() as { verdict: string; n: number }[];
    return Object.fromEntries(rows.map((r) => [r.verdict, r.n]));
  }

  getCursor(source: string): string | null {
    const row = this.db.prepare("SELECT history_id FROM cursor WHERE source = ?").get(source) as
      | {
          history_id: string;
        }
      | undefined;
    return row?.history_id ?? null;
  }

  /**
   * Advanced only after a cycle has fully handled everything it read for that mailbox. Saving it
   * earlier is how a cursor walks past mail that was never classified.
   */
  setCursor(source: string, historyId: string, at: Date): void {
    this.db
      .prepare(
        `INSERT INTO cursor (source, history_id, updated_at) VALUES (?, ?, ?)
         ON CONFLICT(source) DO UPDATE SET history_id = excluded.history_id, updated_at = excluded.updated_at`,
      )
      .run(source, historyId, at.toISOString());
  }

  recordMarkedRead(
    source: string,
    gmailId: string,
    entryId: string,
    requestedAt: string,
    at: Date,
  ): void {
    this.db
      .prepare(
        `INSERT OR REPLACE INTO marked_read (gmail_id, source, entry_id, requested_at, marked_at)
         VALUES (?, ?, ?, ?, ?)`,
      )
      .run(gmailId, source, entryId, requestedAt, at.toISOString());
  }

  wasMarkedRead(source: string, gmailId: string): boolean {
    return (
      this.db
        .prepare("SELECT 1 FROM marked_read WHERE gmail_id = ? AND source = ?")
        .get(gmailId, source) !== undefined
    );
  }

  /**
   * Opens an outage, and says whether it was already open.
   *
   * The return value is the dedup: an outage lasting an hour is sixty failed cycles and exactly one
   * `true`, so the owner is told once rather than once a minute. `subject` is the mailbox for a
   * `source` outage and empty for `model`, which every mailbox shares.
   */
  openOutage(kind: OutageKind, subject: string, at: Date, reason: string): boolean {
    if (this.outageSince(kind, subject) !== null) return false;
    this.db
      .prepare("INSERT INTO outage (kind, subject, started_at, reason) VALUES (?, ?, ?, ?)")
      .run(kind, subject, at.toISOString(), reason);
    return true;
  }

  /** When the open outage began, or null if nothing is wrong. */
  outageSince(kind: OutageKind, subject: string): Date | null {
    const row = this.db
      .prepare("SELECT started_at FROM outage WHERE kind = ? AND subject = ?")
      .get(kind, subject) as { started_at: string } | undefined;
    return row === undefined ? null : new Date(row.started_at);
  }

  /** Closes the outage and hands back when it began, or null if there was none to close. */
  closeOutage(kind: OutageKind, subject: string): Date | null {
    const since = this.outageSince(kind, subject);
    if (since === null) return null;
    this.db.prepare("DELETE FROM outage WHERE kind = ? AND subject = ?").run(kind, subject);
    return since;
  }

  close(): void {
    this.db.close();
  }
}
