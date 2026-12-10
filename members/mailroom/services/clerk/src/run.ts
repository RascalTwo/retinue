import { randomUUID } from "node:crypto";
import { closeSync, mkdirSync, openSync, readFileSync, rmSync, writeSync } from "node:fs";
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, relative, sep } from "node:path";
import { SpanStatusCode, type Tracer } from "@opentelemetry/api";
import { MeetingEntry } from "@r2/contracts";
import { entryName, spoolPath, writeEntry } from "@r2/contracts/spool";
import type { ClerkDb } from "./db.ts";
import type { Extraction, Extractor } from "./extract.ts";
import { log } from "./log.ts";
import { StenoRecord } from "./transcript.ts";

/**
 * Takes the lock, or returns null if a live process holds it.
 *
 * launchd fires every 5 minutes and a 77-minute meeting takes ~15 to extract, so ticks overlap. A
 * lock left by a process that died is taken over: its pid is checked rather than trusted.
 */
export function acquireLock(path: string): (() => void) | null {
  mkdirSync(dirname(path), { recursive: true });
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const fd = openSync(path, "wx");
      writeSync(fd, `${String(process.pid)}\n`);
      closeSync(fd);
      return (): void => {
        rmSync(path, { force: true });
      };
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
      const pid = Number.parseInt(readFileSync(path, "utf8"), 10);
      try {
        process.kill(pid, 0);
        return null; // Alive: a run is in progress.
      } catch {
        rmSync(path, { force: true }); // Dead, or never a pid: stale.
      }
    }
  }
  return null;
}

export interface ClerkDeps {
  /** `records/<machine>/` in steno's data repo. This Mac only; the PC records games. */
  recordsRoot: string;
  machine: string;
  queueRoot: string;
  /** Where each run's raw per-chunk answers and consolidated result are kept. */
  rawRoot: string;
  db: ClerkDb;
  extractor: Pick<Extractor, "model" | "extract">;
  tracer: Tracer;
  now?: () => Date;
}

export interface ClerkReport {
  /** Records marked seen at install, never to be posted. Non-zero only on the first run. */
  seeded: number;
  extracted: number;
  failed: number;
}

async function recordPaths(root: string): Promise<string[]> {
  try {
    const names = await readdir(root, { recursive: true });
    return names.filter((name) => name.endsWith(".json")).sort();
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
    throw error;
  }
}

async function readRecord(root: string, path: string): Promise<StenoRecord | null> {
  try {
    const parsed = StenoRecord.safeParse(JSON.parse(await readFile(join(root, path), "utf8")));
    if (parsed.success) return parsed.data;
    log.warn("record.unreadable", { path, reason: parsed.error.message });
  } catch (error) {
    // Possibly mid-sync; it is tried again next tick, and costs no model call to do so.
    log.warn("record.unreadable", { path, reason: (error as Error).message });
  }
  return null;
}

/** `2026-10-08 13:00` out of OBS's `2026-10-08 13-00-08.mkv`, or null for any other name. */
export function startedAt(path: string): string | null {
  const match = /(\d{4}-\d{2}-\d{2})[ _](\d{2})-(\d{2})-\d{2}/.exec(basename(path));
  return match === null ? null : `${match[1] ?? ""} ${match[2] ?? ""}:${match[3] ?? ""}`;
}

/**
 * One launchd tick: walk this Mac's records, extract each one not yet seen, spool its entry.
 *
 * The first tick ever marks everything already there as seen and posts nothing — there is no
 * backfill. A record is marked seen only once its entry is spooled, so a crash in between
 * re-extracts and posts twice rather than never: the usual duplicate-over-drop trade.
 */
export async function runOnce(deps: ClerkDeps): Promise<ClerkReport> {
  const clock = deps.now ?? ((): Date => new Date());
  const report: ClerkReport = { seeded: 0, extracted: 0, failed: 0 };
  const paths = await recordPaths(deps.recordsRoot);

  if (deps.db.seededAt() === null) {
    const at = clock().toISOString();
    for (const path of paths) {
      const record = await readRecord(deps.recordsRoot, path);
      if (record === null) continue;
      deps.db.markSeen(record.sha256, path, "install", at);
      report.seeded += 1;
    }
    deps.db.markSeeded(at);
    log.info("clerk.seeded", { records: report.seeded });
    return report;
  }

  for (const path of paths) {
    const record = await readRecord(deps.recordsRoot, path);
    if (record === null || deps.db.hasSeen(record.sha256)) continue;
    if (await extractOne(deps, path, record, clock)) report.extracted += 1;
    else report.failed += 1;
  }
  return report;
}

/**
 * `--rerun <record>`: extracts and posts one record again, seen or not — including one marked seen
 * at install. `record` is a path relative to this Mac's records, or an absolute path to any record
 * in steno's `records/`: steno moves a Mac recording under the PC's archive once it is filed, and
 * an old meeting is exactly what gets rerun. Each rerun is its own run row and raw folder, so the
 * earlier one stays to compare against.
 */
export async function rerun(deps: ClerkDeps, record: string): Promise<boolean> {
  const clock = deps.now ?? ((): Date => new Date());
  const records = dirname(deps.recordsRoot);
  const [machine, ...rest] = isAbsolute(record)
    ? relative(records, record).split(sep)
    : [deps.machine, record];
  const path = rest.join(sep);
  if (machine === undefined || machine === ".." || path === "" || path.startsWith(".."))
    throw new Error(`${record} is not under ${records}`);
  const owner = { ...deps, machine, recordsRoot: join(records, machine) };
  const parsed = await readRecord(owner.recordsRoot, path);
  if (parsed === null) throw new Error(`${record}: no readable steno record`);
  return extractOne(owner, path, parsed, clock);
}

async function extractOne(
  deps: ClerkDeps,
  path: string,
  record: StenoRecord,
  clock: () => Date,
): Promise<boolean> {
  const started = clock();
  const rawDir = join(
    deps.rawRoot,
    `${started.toISOString().replaceAll(":", "-")}-${record.sha256.slice(0, 12)}`,
  );
  const span = deps.tracer.startSpan("recording");
  span.setAttributes({
    "openinference.span.kind": "CHAIN",
    "input.value": path,
    "recording.sha256": record.sha256,
    "recording.machine": deps.machine,
  });

  let extraction: Extraction | null = null;
  let entryId: string | null = null;
  let error: string | null = null;
  try {
    extraction = await deps.extractor.extract(record.segments, span);
    await keepRaw(rawDir, extraction);

    const entry = MeetingEntry.parse({
      id: randomUUID(),
      receivedAt: clock().toISOString(),
      type: "meeting",
      meeting: {
        machine: deps.machine,
        path,
        sha256: record.sha256,
        title: extraction.title,
        meetings: extraction.meetings,
        startedAt: startedAt(path),
        durationSeconds: record.segments[record.segments.length - 1]?.end ?? 0,
        callAudio: record.capture?.remote ?? null,
        items: extraction.items,
        unlinked: extraction.unlinked,
      },
    });
    await writeFile(join(rawDir, "entry.json"), JSON.stringify(entry, null, 2));
    // One recording, one entry, always `now`: the bucket is a constant, not a judgement.
    await writeEntry(spoolPath(deps.queueRoot, "now"), entryName(entry.id, clock()), entry);
    entryId = entry.id;
    deps.db.markSeen(record.sha256, path, "extracted", clock().toISOString());
    span.setAttribute("output.value", JSON.stringify(entry.meeting.items));
    span.setStatus({ code: SpanStatusCode.OK });
  } catch (caught) {
    // Ollama down, usually. Not marked seen, so the next tick tries again.
    error = (caught as Error).message;
    span.setStatus({ code: SpanStatusCode.ERROR, message: error });
  } finally {
    span.end();
  }

  const outcomes = extraction?.chunks.flatMap((c) => c.items) ?? [];
  const updates = extraction?.chunks.flatMap((c) => c.updates) ?? [];
  const dropped = [...outcomes, ...updates];
  const row = {
    sha256: record.sha256,
    path,
    startedAt: started.toISOString(),
    finishedAt: clock().toISOString(),
    model: deps.extractor.model,
    chunkTokens: extraction?.chunkTokens ?? 0,
    chunks: extraction?.chunks.length ?? 0,
    rawItems: outcomes.length,
    rawUpdates: updates.length,
    hallucinated: dropped.filter((o) => o.dropped === "quote-not-found").length,
    malformed: dropped.filter((o) => o.dropped === "malformed").length,
    items: extraction?.items.length ?? 0,
    title: extraction?.title ?? null,
    entryId,
    rawDir,
    error,
  };
  deps.db.recordRun(row);
  // Inventions are logged with their quote, never posted.
  for (const o of dropped.filter((o) => o.dropped === "quote-not-found")) {
    log.warn("item.hallucinated", { path, raw: o.raw });
  }
  if (error === null) log.info("clerk.extracted", { ...row });
  else log.error("clerk.failed", { ...row });
  return error === null;
}

/** Every chunk's raw answer, and the consolidation's, beside the result — so a drop is visible. */
async function keepRaw(dir: string, extraction: Extraction): Promise<void> {
  await mkdir(dir, { recursive: true });
  for (const c of extraction.chunks) {
    await writeFile(
      join(dir, `chunk-${String(c.index + 1).padStart(2, "0")}.json`),
      JSON.stringify(c, null, 2),
    );
  }
  await writeFile(
    join(dir, "consolidation.json"),
    JSON.stringify(
      {
        title: extraction.title,
        meetings: extraction.meetings,
        unlinked: extraction.unlinked,
        calls: extraction.consolidation,
      },
      null,
      2,
    ),
  );
}
