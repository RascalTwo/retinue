import { mkdir, readdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { z } from "zod";

/** Every directory the spool uses. `rejected` is not a bucket; it is where unparseable entries go. */
export const SPOOL_DIRS = ["now", "day", "week", "mark-read", "rejected"] as const;
export type SpoolDir = (typeof SPOOL_DIRS)[number];

export function spoolPath(root: string, dir: SpoolDir): string {
  return join(root, dir);
}

/** Creates every spool directory. Safe to call on each start. */
export async function ensureSpool(root: string): Promise<void> {
  await Promise.all(SPOOL_DIRS.map((dir) => mkdir(spoolPath(root, dir), { recursive: true })));
}

/**
 * Writes one entry as `<name>.tmp` and `rename()`s it into place.
 *
 * Rename is atomic, so a reader never observes a half-written entry and no locking is needed
 * anywhere in the system. This is the property the whole file-based queue rests on.
 */
export async function writeEntry(dir: string, name: string, value: unknown): Promise<string> {
  await mkdir(dir, { recursive: true });
  const target = join(dir, `${name}.json`);
  const temporary = join(dir, `${name}.tmp`);
  await writeFile(temporary, JSON.stringify(value, null, 2), "utf8");
  await rename(temporary, target);
  return target;
}

/**
 * Entry filenames are `<epoch-millis>-<uuid>.json`, so a lexical sort is oldest-first. Millis stay
 * 13 digits until the year 2286, which is long enough not to need zero-padding.
 */
export function entryName(id: string, at: Date): string {
  return `${String(at.getTime())}-${id}`;
}

/** Spooled entry paths, oldest first. A missing directory reads as empty, not as an error. */
export async function listEntries(dir: string): Promise<string[]> {
  let names: string[];
  try {
    names = await readdir(dir);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
    throw error;
  }
  return names
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => join(dir, name));
}

export type ReadResult<T> = { ok: true; value: T } | { ok: false; reason: string };

/**
 * Reads and validates one entry.
 *
 * Validation on the read side is not distrust of the writer — it catches version skew, where the
 * file on disk was written by a build other than the one reading it. Types cannot see that.
 */
export async function readEntry<T extends z.ZodType>(
  path: string,
  schema: T,
): Promise<ReadResult<z.infer<T>>> {
  let raw: string;
  try {
    raw = await readFile(path, "utf8");
  } catch (error) {
    return { ok: false, reason: `unreadable: ${(error as Error).message}` };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    return { ok: false, reason: `not JSON: ${(error as Error).message}` };
  }

  const result = schema.safeParse(parsed);
  return result.success
    ? { ok: true, value: result.data }
    : {
        ok: false,
        reason: result.error.issues.map((i) => `${i.path.join(".")}: ${i.message}`).join("; "),
      };
}

/**
 * Moves an entry the reader could not understand into `rejected/`, with the reason beside it.
 *
 * A bad entry must never crash the service and never block the queue behind it: r2-pa lost three
 * days to one unparseable item wedging its loop while everything behind it went unseen.
 */
export async function rejectEntry(root: string, path: string, reason: string): Promise<string> {
  const rejected = spoolPath(root, "rejected");
  await mkdir(rejected, { recursive: true });
  const name = path.split("/").pop() ?? "unknown.json";
  const target = join(rejected, name);
  await rename(path, target);
  await writeFile(`${target}.why`, `${new Date().toISOString()}\n${reason}\n`, "utf8");
  return target;
}

/** How many entries are sitting in `rejected/`, so a service can announce that the folder is a hole. */
export async function rejectedCount(root: string): Promise<number> {
  return (await listEntries(spoolPath(root, "rejected"))).length;
}

/** Removes a delivered entry. Only ever called after the thing it describes has been sent. */
export async function removeEntry(path: string): Promise<void> {
  await rm(path, { force: true });
}
