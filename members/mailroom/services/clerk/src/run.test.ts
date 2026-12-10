import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdir, mkdtemp, readdir, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { MeetingEntry } from "@r2/contracts";
import { ensureSpool, listEntries, spoolPath } from "@r2/contracts/spool";
import { noopTracing } from "@r2/observability";
import { afterEach, beforeEach, describe, expect, test } from "vitest";
// herald's fake, reused: it speaks Ollama's streaming /api/chat over real HTTP, which is all the
// extractor's client needs. Rung 2 of the fidelity ladder; the real model is the re-measure.
import { type FakeOllama, startFakeOllama } from "../../herald/src/fake-ollama.ts";
import { ClerkDb } from "./db.ts";
import { Extractor } from "./extract.ts";
import { acquireLock, rerun, runOnce, startedAt } from "./run.ts";

const tracer = noopTracing().tracer;
let root: string;
let db: ClerkDb;
let ollama: FakeOllama | null = null;

beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), "r2-clerk-"));
  await ensureSpool(join(root, "queue"));
  db = new ClerkDb(join(root, "clerk.sqlite"));
});

afterEach(() => {
  ollama?.stop();
  ollama = null;
  db.close();
});

/** A steno record: one segment per line, a minute apart. `speaker` is there to be ignored. */
async function record(
  name: string,
  sha256: string,
  lines: string[],
  capture?: object,
): Promise<void> {
  const path = join(root, "records", "Users/me/Movies", `${name}.mkv.json`);
  await mkdir(dirname(path), { recursive: true });
  const segments = lines.map((text, i) => ({
    start: i * 60,
    end: i * 60 + 50,
    text,
    speaker: "WRONG",
  }));
  await writeFile(path, JSON.stringify({ sha256, segments, ...(capture ? { capture } : {}) }));
}

async function deps(
  answers: string[],
  options: { host?: string } = {},
): Promise<Parameters<typeof runOnce>[0]> {
  ollama = await startFakeOllama({ answers });
  return {
    recordsRoot: join(root, "records"),
    machine: "test-mac",
    queueRoot: join(root, "queue"),
    rawRoot: join(root, "raw"),
    db,
    // 20 tokens: each line below is its own chunk, so a two-line record is two model calls.
    extractor: new Extractor({
      host: options.host ?? ollama.url,
      model: "fake",
      tracer,
      chunkTokens: 20,
    }),
    tracer,
  };
}

async function spooled(): Promise<MeetingEntry[]> {
  const paths = await listEntries(spoolPath(join(root, "queue"), "now"));
  return Promise.all(
    paths.map(async (p) => MeetingEntry.parse(JSON.parse(await readFile(p, "utf8")))),
  );
}

const LINE_A = "Okay so I will send Chad the sequence diagram before Friday, that is a promise.";
const LINE_B = "Chad, can you also send the diagram over to Dana once it lands in your inbox?";
const nothing = JSON.stringify({ topic: "chit-chat", items: [] });
const consolidated = (merges: number[][], title = "Design sync"): string =>
  JSON.stringify({ merges, title, meetings: [] });

describe("no backfill", () => {
  test("Given records already there at install, When the first tick runs, Then they are marked seen and nothing is posted", async () => {
    await record("2026-10-01 09-00-00", "old", [LINE_A]);

    const report = await runOnce(await deps([nothing]));

    expect(report).toEqual({ seeded: 1, extracted: 0, failed: 0 });
    expect(await spooled()).toHaveLength(0);
    expect(ollama?.constrained).toHaveLength(0); // not one model call
    expect(db.hasSeen("old")).toBe(true);
  });

  test("Given an installed clerk, When a new record appears, Then it is posted once and never again", async () => {
    await runOnce(await deps([nothing])); // install, on an empty catalog
    await record("2026-10-08 13-00-08", "new", [LINE_A]);
    ollama?.stop();

    const first = await runOnce(await deps([nothing, consolidated([])]));
    const second = await runOnce(await deps([nothing, consolidated([])]));

    expect(first.extracted).toBe(1);
    expect(second.extracted).toBe(0);
    expect(await spooled()).toHaveLength(1);
  });
});

describe("rerunning one record", () => {
  test("Given a record marked seen at install, When it is rerun by path, Then it is posted, and the tick still skips it", async () => {
    await record("2026-10-01 09-00-00", "old", [LINE_A]);
    await runOnce(await deps([nothing])); // install: marks it seen
    ollama?.stop();

    const absolute = join(root, "records", "Users/me/Movies", "2026-10-01 09-00-00.mkv.json");
    expect(await rerun(await deps([nothing, consolidated([], "Again")]), absolute)).toBe(true);
    ollama?.stop();
    const tick = await runOnce(await deps([nothing, consolidated([])]));

    expect(tick.extracted).toBe(0);
    const posted = await spooled();
    expect(posted.map((e) => e.meeting.title)).toEqual(["Again"]);
    expect(posted[0]?.meeting.path).toBe("Users/me/Movies/2026-10-01 09-00-00.mkv.json");
    expect(db.runs()).toHaveLength(1);
  });

  test("Given a Mac meeting steno has since filed under the PC's archive, When rerun by absolute path, Then the entry points at its new home", async () => {
    await runOnce(await deps([nothing])); // install
    ollama?.stop();
    const moved = join(root, "records-all", "desktop-pc", "J/raw", "2026-10-08 13-00-08.mkv.json");
    await mkdir(dirname(moved), { recursive: true });
    await writeFile(
      moved,
      JSON.stringify({ sha256: "filed", segments: [{ start: 0, end: 5, text: LINE_A }] }),
    );
    const d = {
      ...(await deps([nothing, consolidated([])])),
      recordsRoot: join(root, "records-all", "test-mac"),
    };

    expect(await rerun(d, moved)).toBe(true);

    const [entry] = await spooled();
    expect(entry?.meeting).toMatchObject({
      machine: "desktop-pc",
      path: "J/raw/2026-10-08 13-00-08.mkv.json",
      sha256: "filed",
    });
  });

  test("Given a path outside the records, When it is rerun, Then it is refused without a model call", async () => {
    const d = await deps([nothing]);
    // Caught rather than `.rejects`, which is not thenable here (see classify.test.ts).
    const raised = async (path: string): Promise<string> => {
      try {
        await rerun(d, path);
        return "";
      } catch (error) {
        return (error as Error).message;
      }
    };
    expect(await raised("/etc/hosts")).toContain("not under");
    expect(await raised("missing.mkv.json")).toContain("no readable steno record");
    expect(ollama?.constrained).toHaveLength(0);
  });
});

describe("extracting a recording", () => {
  beforeEach(async () => {
    await runOnce(await deps([nothing]));
    ollama?.stop();
  });

  test("Given a meeting, When extracted, Then quotes set the time, inventions are dropped and merges keep the text", async () => {
    await record("2026-10-08 13-00-08", "meet", [LINE_A, LINE_B], { remote: "silent" });
    const chunk1 = {
      topic: "diagram",
      items: [
        {
          action: "Send Chad the sequence diagram",
          kind: "commitment",
          accountable: null,
          selfAssigned: true,
          due: "before Friday",
          saidAtSeconds: 2000, // off by ~2,000s, as measured on 2026-09-20
          quote: "I will send Chad the sequence diagram before Friday",
        },
        {
          action: "Fix the projector",
          kind: "request",
          accountable: "",
          selfAssigned: false,
          due: null,
          saidAtSeconds: 1,
          quote: "So, can everybody see my scream now", // never said
        },
        { action: "no quote at all" },
      ],
    };
    const chunk2 = {
      topic: "handoff",
      items: [
        {
          action: "Forward the diagram to Dana",
          kind: "request",
          accountable: "Chad",
          selfAssigned: false,
          due: null,
          saidAtSeconds: 60,
          quote: "Chad, can you also send the diagram over to Dana",
        },
      ],
    };

    const report = await runOnce(
      await deps([
        JSON.stringify(chunk1),
        `\`\`\`json\n${JSON.stringify(chunk2)}\n\`\`\``,
        consolidated([[0, 1], [7]]), // the one merge window: chunks 1-3
        consolidated([]), // the title
      ]),
    );

    expect(report.extracted).toBe(1);
    const [entry] = await spooled();
    expect(entry?.meeting).toMatchObject({
      machine: "test-mac",
      path: "Users/me/Movies/2026-10-08 13-00-08.mkv.json",
      sha256: "meet",
      title: "Design sync",
      startedAt: "2026-10-08 13:00",
      durationSeconds: 110,
      callAudio: "silent",
    });
    // Two real items, merged into the earliest, its quote untouched, both names kept.
    expect(entry?.meeting.items).toEqual([
      {
        action: "Send Chad the sequence diagram",
        kind: "commitment",
        accountable: "Chad",
        accountableInferred: false,
        selfAssigned: true,
        due: "before Friday",
        saidAtSeconds: 0,
        quote: "I will send Chad the sequence diagram before Friday",
        updates: [],
      },
    ]);

    const [run] = db.runs();
    expect(run).toMatchObject({
      chunks: 2,
      rawItems: 4,
      hallucinated: 1,
      malformed: 1,
      items: 1,
      error: null,
    });
    expect(run?.entryId).toBe(entry?.id ?? "");
    // The raw answers sit beside the result, so the dropped invention is still visible.
    const files = (await readdir(run?.rawDir ?? "")).sort();
    expect(files).toEqual(["chunk-01.json", "chunk-02.json", "consolidation.json", "entry.json"]);
    const kept = await readFile(join(run?.rawDir ?? "", "chunk-01.json"), "utf8");
    expect(kept).toContain("can everybody see my scream now");
    expect(kept).toContain("quote-not-found");
    const calls: unknown = JSON.parse(
      await readFile(join(run?.rawDir ?? "", "consolidation.json"), "utf8"),
    );
    expect(calls).toMatchObject({
      title: "Design sync",
      calls: [{ call: "merge chunks 1-3" }, { call: "title" }],
    });
  });

  test("Given an item called off two chunks later, When extracted, Then it is kept as is, with the reversal under it as a quote and time", async () => {
    await record("2026-10-08 13-00-08", "thread", [
      LINE_A,
      "Unrelated chatter about the weather and the coffee machine on the third floor today.",
      "Actually let's not bother sending Chad the diagram, he already has a copy of it.",
      "Oh and the budget review moved, it is now going to happen on Monday instead.",
    ]);
    const update = (change: string, quote: string, extra: object = {}): object => ({
      change,
      note: "something changed",
      accountable: null,
      due: null,
      saidAtSeconds: 1,
      quote,
      ...extra,
    });
    const answers = [
      JSON.stringify({
        topic: "diagram",
        items: [
          {
            action: "Send Chad the sequence diagram",
            kind: "commitment",
            accountable: "Chad",
            accountableInferred: true,
            selfAssigned: true,
            due: "before Friday",
            saidAtSeconds: 0,
            quote: "I will send Chad the sequence diagram before Friday",
          },
        ],
        updates: [],
      }),
      nothing,
      JSON.stringify({
        topic: "diagram",
        items: [],
        updates: [
          // The chunk can't see the item, so it calls this a detail; the link call corrects it.
          update("detail", "let's not bother sending Chad the diagram"),
          update("done", "Chad already got it last week"), // never said
        ],
      }),
      JSON.stringify({
        topic: "budget",
        items: [],
        updates: [
          update("moved", "the budget review moved, it is now going to happen on Monday", {
            due: "Monday",
          }),
        ],
      }),
      JSON.stringify({ title: "Sync", meetings: [] }),
      // Each update is asked about on its own: the call-off is about item 0; the budget is not.
      JSON.stringify({ item: "I0", change: "called-off" }),
      JSON.stringify({ item: null }),
    ];

    await runOnce(await deps(answers));

    const [entry] = await spooled();
    expect(entry?.meeting.items).toHaveLength(1);
    expect(entry?.meeting.items[0]).toMatchObject({
      action: "Send Chad the sequence diagram",
      accountableInferred: true,
      saidAtSeconds: 0,
      updates: [{ change: "called-off", saidAtSeconds: 120 }],
    });
    // Not linked to any item, so it is posted on its own rather than lost.
    expect(entry?.meeting.unlinked).toMatchObject([
      { change: "moved", due: "Monday", saidAtSeconds: 180 },
    ]);
    const [run] = db.runs();
    expect(run).toMatchObject({ rawItems: 1, rawUpdates: 3, hallucinated: 1, items: 1 });
  });

  test("Given a recording with no action items, When extracted, Then it is still posted and recorded", async () => {
    await record("2026-10-07 09-31-00", "solo", [LINE_A]);

    await runOnce(await deps([nothing, consolidated([], "Solo work")]));

    const [entry] = await spooled();
    expect(entry?.meeting.items).toEqual([]);
    expect(entry?.meeting.title).toBe("Solo work");
    expect(entry?.meeting.callAudio).toBeNull();
    const [run] = db.runs();
    expect(run).toMatchObject({ items: 0, rawItems: 0, chunks: 1, error: null });
    expect(existsSync(join(run?.rawDir ?? "", "chunk-01.json"))).toBe(true);
  });

  test("Given the model answers nonsense, When extracted, Then it is still posted, with nothing invented", async () => {
    await record("2026-10-07 09-31-00", "junk", [LINE_A]);

    await runOnce(await deps(["I cannot help with that."]));

    const [entry] = await spooled();
    expect(entry?.meeting).toMatchObject({ items: [], title: null });
  });

  test("Given Ollama is down, When a tick runs, Then the run is recorded as failed and the next tick retries", async () => {
    await record("2026-10-08 13-00-08", "later", [LINE_A]);

    const down = await runOnce(await deps([nothing], { host: "http://127.0.0.1:9" }));
    expect(down.failed).toBe(1);
    expect(db.runs()[0]?.error).not.toBeNull();
    expect(await spooled()).toHaveLength(0);

    ollama?.stop();
    const back = await runOnce(await deps([nothing, consolidated([])]));
    expect(back.extracted).toBe(1);
  });
});

describe("the lock", () => {
  test("Given one run holds the lock, When a second tries, Then it is refused until the first lets go", () => {
    const path = join(root, "clerk.lock");
    const release = acquireLock(path);
    expect(release).not.toBeNull();
    expect(acquireLock(path)).toBeNull();
    release?.();
    expect(acquireLock(path)).not.toBeNull();
  });

  test("Given a lock left by a process that died, When a run starts, Then it takes the lock over", async () => {
    const path = join(root, "clerk.lock");
    await writeFile(path, "999999\n");
    expect(acquireLock(path)).not.toBeNull();
  });

  // The real entry point, as launchd runs it: a tick that fires mid-run exits at once.
  test("Given a run in progress, When launchd starts another tick, Then it exits without touching anything", async () => {
    const lock = join(root, "held.lock");
    await writeFile(lock, `${String(process.pid)}\n`); // this test process: certainly alive
    const tick = spawnSync(process.execPath, [join(import.meta.dirname, "main.ts")], {
      env: {
        ...process.env,
        CLERK_LOCK: lock,
        CLERK_DB: join(root, "tick.sqlite"),
        PHOENIX_OTLP_ENDPOINT: "",
      },
      encoding: "utf8",
    });
    expect(tick.error).toBeUndefined();
    expect(tick.status).toBe(0);
    expect(tick.stdout).toContain('"event":"clerk.locked"');
    expect(existsSync(join(root, "tick.sqlite"))).toBe(false);
  });
});

test("startedAt reads OBS's file name, and nothing else", () => {
  expect(startedAt("Users/me/Movies/2026-10-08 13-00-08.mkv.json")).toBe("2026-10-08 13:00");
  expect(startedAt("Users/me/Desktop/notes.m4a.json")).toBeNull();
});
