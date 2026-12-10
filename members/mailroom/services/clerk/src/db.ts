import { mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";

export interface RunRow {
  sha256: string;
  path: string;
  startedAt: string;
  finishedAt: string;
  model: string;
  chunkTokens: number;
  chunks: number;
  /** Items the chunks returned, before anything was dropped or merged. */
  rawItems: number;
  /** Updates the chunks returned (called off, moved, reassigned, done, detail), before any drop. */
  rawUpdates: number;
  /** Items and updates whose quote is nowhere in the transcript: inventions, logged and never posted. */
  hallucinated: number;
  malformed: number;
  /** Items posted. Zero is a real outcome and gets a row like any other. */
  items: number;
  title: string | null;
  entryId: string | null;
  /** Where the raw per-chunk answers and the consolidated result sit. */
  rawDir: string;
  error: string | null;
}

/**
 * clerk's own record: which recordings it has seen, and every extraction it ran — including the ones
 * that found nothing and the ones that failed. Same rule as `steward`'s `never`: a system that logs
 * only what it acted on cannot show what it wrongly ignored.
 */
export class ClerkDb {
  private readonly db: DatabaseSync;

  constructor(path: string) {
    if (path !== ":memory:") mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec("PRAGMA journal_mode = WAL");
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      -- Keyed on steno's media hash, so a recording re-transcribed or moved is not posted twice.
      CREATE TABLE IF NOT EXISTS seen (
        sha256  TEXT PRIMARY KEY,
        path    TEXT NOT NULL,
        seen_at TEXT NOT NULL,
        how     TEXT NOT NULL  -- 'install': there before clerk was, never posted; 'extracted'
      );
      CREATE TABLE IF NOT EXISTS runs (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        sha256        TEXT NOT NULL,
        path          TEXT NOT NULL,
        started_at    TEXT NOT NULL,
        finished_at   TEXT NOT NULL,
        model         TEXT NOT NULL,
        chunk_tokens  INTEGER NOT NULL,
        chunks        INTEGER NOT NULL,
        raw_items     INTEGER NOT NULL,
        raw_updates   INTEGER NOT NULL DEFAULT 0,
        hallucinated  INTEGER NOT NULL,
        malformed     INTEGER NOT NULL,
        items         INTEGER NOT NULL,
        title         TEXT,
        entry_id      TEXT,
        raw_dir       TEXT NOT NULL,
        error         TEXT
      );
    `);
  }

  /** When the install-time seeding ran, or null if it never has. */
  seededAt(): string | null {
    const row = this.db.prepare("SELECT value FROM meta WHERE key = 'seeded_at'").get() as
      | {
          value: string;
        }
      | undefined;
    return row?.value ?? null;
  }

  markSeeded(at: string): void {
    this.db.prepare("INSERT OR REPLACE INTO meta (key, value) VALUES ('seeded_at', ?)").run(at);
  }

  hasSeen(sha256: string): boolean {
    return this.db.prepare("SELECT 1 FROM seen WHERE sha256 = ?").get(sha256) !== undefined;
  }

  markSeen(sha256: string, path: string, how: "install" | "extracted", at: string): void {
    this.db
      .prepare("INSERT OR IGNORE INTO seen (sha256, path, seen_at, how) VALUES (?, ?, ?, ?)")
      .run(sha256, path, at, how);
  }

  recordRun(run: RunRow): void {
    this.db
      .prepare(
        `INSERT INTO runs (sha256, path, started_at, finished_at, model, chunk_tokens, chunks,
           raw_items, raw_updates, hallucinated, malformed, items, title, entry_id, raw_dir, error)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(
        run.sha256,
        run.path,
        run.startedAt,
        run.finishedAt,
        run.model,
        run.chunkTokens,
        run.chunks,
        run.rawItems,
        run.rawUpdates,
        run.hallucinated,
        run.malformed,
        run.items,
        run.title,
        run.entryId,
        run.rawDir,
        run.error,
      );
  }

  runs(): RunRow[] {
    const rows = this.db.prepare("SELECT * FROM runs ORDER BY id").all() as Record<
      string,
      string | number | null
    >[];
    return rows.map((r) => ({
      sha256: String(r.sha256),
      path: String(r.path),
      startedAt: String(r.started_at),
      finishedAt: String(r.finished_at),
      model: String(r.model),
      chunkTokens: Number(r.chunk_tokens),
      chunks: Number(r.chunks),
      rawItems: Number(r.raw_items),
      rawUpdates: Number(r.raw_updates),
      hallucinated: Number(r.hallucinated),
      malformed: Number(r.malformed),
      items: Number(r.items),
      title: r.title === null ? null : String(r.title),
      entryId: r.entry_id === null ? null : String(r.entry_id),
      rawDir: String(r.raw_dir),
      error: r.error === null ? null : String(r.error),
    }));
  }

  close(): void {
    this.db.close();
  }
}
