import { mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";

export interface Announcement {
  entryId: string;
  gmailId: string;
  bucket: string;
  /** What `herald` actually wrote, verbatim — the whole message, not this entry's line of it. */
  message: string;
  model: string;
  sentAt: string;
}

/**
 * What was said, and how it was worded.
 *
 * Kept separate from `steward.sqlite` on purpose: "was that a good message?" and "was that the
 * right bucket?" are different questions and need separate answers. One row per entry per send —
 * a digest covering eleven entries writes eleven rows all carrying the same text, so "which
 * announcement covered this entry" stays answerable. A re-send after a crash is a real event and
 * is recorded as one.
 */
export class HeraldDb {
  private readonly db: DatabaseSync;

  constructor(path: string) {
    if (path !== ":memory:") mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec("PRAGMA journal_mode = WAL");
    // Databases written before the plain fallback was removed still carry a `degraded` column.
    // It defaults to 0 and nothing writes or reads it, so it is left where it lies rather than
    // migrated — dropping a column nobody consults is a risk taken for tidiness.
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS announcements (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_id TEXT NOT NULL,
        gmail_id TEXT NOT NULL,
        bucket   TEXT NOT NULL,
        message  TEXT NOT NULL,
        model    TEXT NOT NULL,
        sent_at  TEXT NOT NULL
      );
      CREATE INDEX IF NOT EXISTS announcements_entry ON announcements (entry_id);

      CREATE TABLE IF NOT EXISTS digest_runs (
        bucket        TEXT PRIMARY KEY,
        last_boundary TEXT NOT NULL
      );
    `);
  }

  recordAnnouncement(announcement: Announcement): void {
    this.db
      .prepare(
        `INSERT INTO announcements (entry_id, gmail_id, bucket, message, model, sent_at)
         VALUES (?, ?, ?, ?, ?, ?)`,
      )
      .run(
        announcement.entryId,
        announcement.gmailId,
        announcement.bucket,
        announcement.message,
        announcement.model,
        announcement.sentAt,
      );
  }

  announcementsFor(entryId: string): Announcement[] {
    const rows = this.db
      .prepare("SELECT * FROM announcements WHERE entry_id = ? ORDER BY id")
      .all(entryId) as Record<string, string | number | null>[];
    return rows.map((row) => ({
      entryId: String(row.entry_id ?? ""),
      gmailId: String(row.gmail_id ?? ""),
      bucket: String(row.bucket ?? ""),
      message: String(row.message ?? ""),
      model: String(row.model ?? ""),
      sentAt: String(row.sent_at ?? ""),
    }));
  }

  /**
   * The boundary this bucket was last delivered for, or null if it never has been.
   *
   * This is the whole reason the table exists. `herald` wakes every sixty seconds, so at 08:01 it
   * has to tell "the 08:00 digest already went" from "the 08:00 digest is due" — and an empty pile
   * cannot answer that, because a boundary is allowed to produce a message when there is nothing
   * to report.
   */
  lastDeliveredBoundary(bucket: string): Date | null {
    const row = this.db
      .prepare("SELECT last_boundary FROM digest_runs WHERE bucket = ?")
      .get(bucket) as { last_boundary: string } | undefined;
    return row?.last_boundary === undefined ? null : new Date(row.last_boundary);
  }

  /** Written only once the pile behind a boundary is actually delivered — never before. */
  recordDeliveredBoundary(bucket: string, boundary: Date): void {
    this.db
      .prepare(
        `INSERT INTO digest_runs (bucket, last_boundary) VALUES (?, ?)
         ON CONFLICT (bucket) DO UPDATE SET last_boundary = excluded.last_boundary`,
      )
      .run(bucket, boundary.toISOString());
  }

  count(): number {
    const row = this.db.prepare("SELECT COUNT(*) AS n FROM announcements").get() as { n: number };
    return row.n;
  }

  close(): void {
    this.db.close();
  }
}
