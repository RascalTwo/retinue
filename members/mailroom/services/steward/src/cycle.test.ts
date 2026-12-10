import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gmailPermalink, QueueEntry, type Verdict } from "@r2/contracts";
import { ensureSpool, listEntries, spoolPath } from "@r2/contracts/spool";
import { beforeEach, describe, expect, test } from "vitest";
import { type Beat, beatFor, everyCycle } from "./beat.ts";
import type { Classification, Classifier } from "./classify.ts";
import { howLong, mailboxesDue, runCycle, runCycleSafely } from "./cycle.ts";
import { StewardDb } from "./db.ts";
import {
  GmailError,
  type Mailbox,
  type MailMessage,
  type MarkReadOutcome,
  type NewMail,
} from "./gmail.ts";
import { McpError } from "./mcp.ts";

// The mailbox and the model are faked here; the queue and the database are real. What is under
// test is the ordering — what gets written, in what order, and when the cursor moves — so the
// things that record those facts are the real ones.

/** The mailbox every fake speaks for unless it says otherwise. */
const SOURCE = "personal@example.com";
/** A second one, for the tests that exist only because there can be more than one. */
const OTHER = "work@example.com";

function message(id: string, overrides: Partial<MailMessage> = {}): MailMessage {
  return {
    id,
    threadId: `t-${id}`,
    from: "A Human <human@example.com>",
    subject: `Subject ${id}`,
    body: `Body of ${id}`,
    raw: "",
    receivedAt: "2026-08-08T09:00:00.000Z",
    ...overrides,
  };
}

interface FakeMailboxOptions {
  messages: MailMessage[];
  historyId?: string | null;
  /** Ids that 404 on fetch — deleted between listing and fetching. */
  gone?: string[];
  /** Raised by `fetch` for this id, standing in for an unhealthy API. */
  failOn?: { id: string; error: GmailError };
  /** What the mailbox says when asked to mark something read. Defaults to doing it. */
  markReadOutcome?: MarkReadOutcome;
  /** Raised by `markRead`, standing in for pacing or a sick API. */
  markReadThrows?: GmailError;
  /** Which mailbox this is. Defaults to {@link SOURCE}. */
  source?: string;
  /** Raised when asked which mailbox this is — a token Gmail will not resolve. */
  sourceThrows?: GmailError;
  /** Raised by `listNew`, standing in for a mailbox that fails once its turn starts. */
  listThrows?: GmailError;
  /** What this mailbox is called before its address is known. */
  label?: string;
  /** When it may take a turn. Every cycle by default, which is Gmail's. */
  beat?: Beat;
  /** Stands in for a source that links to itself somewhere other than Gmail. */
  permalink?: (source: string, id: string) => string;
}

function fakeMailbox(
  options: FakeMailboxOptions,
): Mailbox & { fetched: string[]; marked: string[] } {
  const fetched: string[] = [];
  const marked: string[] = [];
  return {
    fetched,
    marked,
    label: options.label ?? "a test mailbox",
    beat: options.beat ?? everyCycle,
    permalink(source: string, id: string): string {
      return options.permalink === undefined
        ? gmailPermalink(id, source)
        : options.permalink(source, id);
    },
    source(): Promise<string> {
      if (options.sourceThrows !== undefined) return Promise.reject(options.sourceThrows);
      return Promise.resolve(options.source ?? SOURCE);
    },
    markRead(id: string): Promise<MarkReadOutcome> {
      if (options.markReadThrows !== undefined) return Promise.reject(options.markReadThrows);
      marked.push(id);
      return Promise.resolve(options.markReadOutcome ?? "marked");
    },
    listNew(): Promise<NewMail> {
      if (options.listThrows !== undefined) return Promise.reject(options.listThrows);
      return Promise.resolve({
        ids: options.messages.map((m) => m.id),
        historyId: options.historyId === undefined ? "9999" : options.historyId,
        resynced: false,
        truncated: false,
      });
    },
    fetch(id: string): Promise<MailMessage | null> {
      fetched.push(id);
      if (options.failOn?.id === id) return Promise.reject(options.failOn.error);
      if (options.gone?.includes(id) === true) return Promise.resolve(null);
      return Promise.resolve(options.messages.find((m) => m.id === id) ?? null);
    },
  };
}

interface FakeClassifier extends Classifier {
  calls: string[];
  /** How many times the cycle asked whether the model is back. */
  probes: number;
}

/**
 * @param options.failWith what every classification throws — a model that will not answer.
 * @param options.reachable what the recovery probe says, defaulting to whether it is failing.
 */
function fakeClassifier(
  verdicts: Record<string, Verdict>,
  options: { failWith?: Error; reachable?: boolean } = {},
): FakeClassifier {
  const fake: FakeClassifier = {
    calls: [],
    probes: 0,
    classify(source: string, m: MailMessage): Promise<Classification> {
      fake.calls.push(`${source}:${m.id}`);
      if (options.failWith !== undefined) return Promise.reject(options.failWith);
      return Promise.resolve({
        verdict: verdicts[m.id] ?? "never",
        reason: `because of ${m.id}`,
        model: "fake-model",
      });
    },
    reachable(): Promise<boolean> {
      fake.probes += 1;
      return Promise.resolve(options.reachable ?? options.failWith === undefined);
    },
  };
  return fake;
}

let queueRoot: string;
let db: StewardDb;

beforeEach(async () => {
  queueRoot = await mkdtemp(join(tmpdir(), "r2-queue-"));
  await ensureSpool(queueRoot);
  db = new StewardDb(":memory:");
});

async function entriesIn(
  bucket: "now" | "day" | "week" | "mark-read" | "rejected",
): Promise<string[]> {
  return listEntries(spoolPath(queueRoot, bucket));
}

describe("classifying and spooling", () => {
  test("Given mail the model calls now, When a cycle runs, Then it is spooled to now and the decision records the entry", async () => {
    const mailbox = fakeMailbox({ messages: [message("m1")] });
    const report = await runCycle({
      mailboxes: [mailbox],
      classifier: fakeClassifier({ m1: "now" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.spooled.now).toBe(1);
    const spooled = await entriesIn("now");
    expect(spooled).toHaveLength(1);

    const written = QueueEntry.parse(JSON.parse(await readFile(spooled[0] ?? "", "utf8")));
    if (written.type !== "gmail") throw new Error("a mail entry should have been spooled");
    expect(written.gmail.id).toBe("m1");
    // The bucket is the directory the entry landed in, not a field inside it.
    expect(spooled[0]).toContain("/now/");

    expect(db.decisionsFor(SOURCE, "m1")?.entryId).toBe(written.id);
  });

  // `never` still gets a row. A system that logs only what it acted on cannot show you what it
  // wrongly ignored, and those are the mistakes worth finding.
  test("Given mail the model calls never, When a cycle runs, Then it is recorded but nothing is spooled", async () => {
    const report = await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("junk")] })],
      classifier: fakeClassifier({ junk: "never" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.never).toBe(1);
    expect(await entriesIn("now")).toHaveLength(0);
    expect(await entriesIn("day")).toHaveLength(0);
    expect(await entriesIn("week")).toHaveLength(0);

    const decision = db.decisionsFor(SOURCE, "junk");
    expect(decision?.verdict).toBe("never");
    expect(decision?.entryId).toBeNull();
  });

  // Slice 1 deliberately lets these pile up unsent, so the owner can read what it *would* have
  // said before it is allowed to say it.
  test("Given mail bound for day and week, When a cycle runs, Then it accumulates unsent in its own bucket", async () => {
    const report = await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("d1"), message("w1")] })],
      classifier: fakeClassifier({ d1: "day", w1: "week" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.spooled).toEqual({ now: 0, day: 1, week: 1 });
    expect(await entriesIn("day")).toHaveLength(1);
    expect(await entriesIn("week")).toHaveLength(1);
    expect(await entriesIn("now")).toHaveLength(0);
  });

  test("Given mail already decided in an earlier cycle, When a cycle runs again, Then it is not classified twice", async () => {
    const mailbox = fakeMailbox({ messages: [message("m1")] });
    const classifier = fakeClassifier({ m1: "now" });
    const deps = { mailboxes: [mailbox], classifier, db, queueRoot, maxMessagesPerCycle: 50 };

    await runCycle(deps);
    const second = await runCycle(deps);

    expect(classifier.calls).toEqual([`${SOURCE}:m1`]);
    expect(second.alreadySeen).toBe(1);
    expect(await entriesIn("now")).toHaveLength(1);
  });
});

describe("mail that disappears mid-cycle", () => {
  test("Given a message deleted since it was listed, When a cycle runs, Then it is skipped and the rest are still classified", async () => {
    const mailbox = fakeMailbox({ messages: [message("m1"), message("m2")], gone: ["m1"] });
    const classifier = fakeClassifier({ m2: "now" });

    const report = await runCycle({
      mailboxes: [mailbox],
      classifier,
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.gone).toBe(1);
    expect(classifier.calls).toEqual([`${SOURCE}:m2`]);
    expect(await entriesIn("now")).toHaveLength(1);
    expect(report.cursorAdvanced).toBe(true);
  });
});

describe("the cursor", () => {
  test("Given a cycle that handles everything, When it finishes, Then the cursor advances", async () => {
    await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("m1")], historyId: "12345" })],
      classifier: fakeClassifier({ m1: "day" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(db.getCursor(SOURCE)).toBe("12345");
  });

  // Skipping a 404 is correct; skipping a 429 or a 500 advances the cursor past real mail. This is
  // the distinction that cost r2-pa three days.
  test("Given Gmail turns unwell mid-cycle, When the cycle aborts, Then the cursor does not move and the loop is told to back off", async () => {
    db.setCursor(SOURCE, "start", new Date());
    const mailbox = fakeMailbox({
      messages: [message("m1"), message("m2")],
      historyId: "99999",
      failOn: {
        id: "m2",
        error: new GmailError({ kind: "unwell", status: 503, reason: "backendError" }),
      },
    });

    const outcome = await runCycleSafely({
      mailboxes: [mailbox],
      classifier: fakeClassifier({ m1: "now", m2: "now" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    if ("fatal" in outcome) throw new Error("pacing is not fatal");
    expect(outcome.report.paced).toBe(true);
    expect(db.getCursor(SOURCE)).toBe("start");
  });

  // This used to stop the process. With more than one mailbox it must not: a refused token is
  // permanent until someone re-consents, and exiting would mean an expired work token silently
  // stopping personal mail from being classified at all.
  test("Given Gmail refuses one mailbox outright, When the cycle runs, Then that mailbox is announced dead and the process is not stopped", async () => {
    const outcome = await runCycleSafely({
      mailboxes: [
        fakeMailbox({
          messages: [message("m1")],
          failOn: {
            id: "m1",
            error: new GmailError({
              kind: "fatal",
              status: 403,
              reason: "insufficientPermissions",
            }),
          },
        }),
      ],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    if ("fatal" in outcome) throw new Error("a refused mailbox must not stop the process");
    expect(outcome.report.dead).toBe(1);
    expect(db.outageSince("source", SOURCE)).not.toBeNull();

    // The owner is told, and told which mailbox, or a held inbox is indistinguishable from a quiet
    // one — which is exactly how r2-pa went blind for three days.
    const alerts = await entriesIn("now");
    expect(alerts).toHaveLength(1);
    const alert = QueueEntry.parse(JSON.parse(await readFile(alerts[0] ?? "", "utf8")));
    if (alert.type !== "alert") throw new Error("an alert should have been spooled");
    expect(alert.alert.about).toBe("source");
    expect(alert.alert.text).toContain(SOURCE);
  });
});

describe("draining herald's mark-read requests", () => {
  test("Given a mark-read request from herald, When a cycle runs, Then it is recorded and the request is cleared", async () => {
    const request = {
      id: "0199f1a0-0000-7000-8000-00000000000a",
      type: "gmail",
      source: SOURCE,
      gmailId: "m1",
      entryId: "0199f1a0-0000-7000-8000-00000000000b",
      requestedAt: "2026-08-08T09:20:00.000Z",
    };
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), "1754645000000-req.json"),
      JSON.stringify(request),
      "utf8",
    );

    const mailbox = fakeMailbox({ messages: [] });
    const report = await runCycle({
      mailboxes: [mailbox],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    // The mailbox was actually asked. Until slice 4 this test passed with nothing calling Google at
    // all, which is exactly the gap that made "recorded" and "marked read" two different things.
    expect(mailbox.marked).toEqual(["m1"]);
    expect(report.markReadDrained).toBe(1);
    expect(db.wasMarkedRead(SOURCE, "m1")).toBe(true);
    expect(await entriesIn("mark-read")).toHaveLength(0);
  });

  // Shipped while the token still carried `gmail.readonly`, so this is the state it lives in until
  // the consent screen is walked through — and it must be survivable, not fatal.
  test("Given Gmail refuses the write, When a cycle runs, Then the service carries on and the request is kept", async () => {
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), "1754645000000-denied.json"),
      JSON.stringify({
        id: "0199f1a0-0000-7000-8000-00000000000c",
        type: "gmail",
        source: SOURCE,
        gmailId: "m9",
        entryId: "0199f1a0-0000-7000-8000-00000000000d",
        requestedAt: "2026-08-08T09:20:00.000Z",
      }),
      "utf8",
    );

    const outcome = await runCycleSafely({
      mailboxes: [fakeMailbox({ messages: [], markReadOutcome: "denied" })],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    // Not fatal: exiting here would have launchd restart the service forever and stop mail being
    // classified, trading the whole system for its last inch.
    if (!("report" in outcome)) throw new Error("a refused write must not end the cycle");
    expect(outcome.report.markReadDenied).toBe(1);
    expect(db.wasMarkedRead(SOURCE, "m9")).toBe(false);
    // Kept, so the backlog drains by itself once the scope is granted.
    expect(await entriesIn("mark-read")).toHaveLength(1);
  });

  test("Given the message was deleted before it could be marked, When a cycle runs, Then the request is dropped rather than retried forever", async () => {
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), "1754645000000-gone.json"),
      JSON.stringify({
        id: "0199f1a0-0000-7000-8000-00000000000e",
        type: "gmail",
        source: SOURCE,
        gmailId: "m8",
        entryId: "0199f1a0-0000-7000-8000-00000000000f",
        requestedAt: "2026-08-08T09:20:00.000Z",
      }),
      "utf8",
    );

    const report = await runCycle({
      mailboxes: [fakeMailbox({ messages: [], markReadOutcome: "gone" })],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(await entriesIn("mark-read")).toHaveLength(0);
    // Nothing was marked, so nothing is recorded as marked.
    expect(db.wasMarkedRead(SOURCE, "m8")).toBe(false);
    expect(report.markReadDrained).toBe(0);
  });

  // Pacing is the one case where the request must survive *and* the cycle must stop: the mailbox is
  // unwell, and hammering it with the rest of the queue is how that gets worse.
  test("Given Gmail is pacing us, When a cycle runs, Then it backs off and the request is kept", async () => {
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), "1754645000000-paced.json"),
      JSON.stringify({
        id: "0199f1a0-0000-7000-8000-000000000010",
        type: "gmail",
        source: SOURCE,
        gmailId: "m7",
        entryId: "0199f1a0-0000-7000-8000-000000000011",
        requestedAt: "2026-08-08T09:20:00.000Z",
      }),
      "utf8",
    );

    const outcome = await runCycleSafely({
      mailboxes: [
        fakeMailbox({
          messages: [],
          markReadThrows: new GmailError({
            kind: "paced",
            status: 429,
            reason: "rateLimitExceeded",
          }),
        }),
      ],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    if ("fatal" in outcome) throw new Error("pacing is not fatal");
    expect(outcome.report.paced).toBe(true);
    expect(await entriesIn("mark-read")).toHaveLength(1);
    expect(db.wasMarkedRead(SOURCE, "m7")).toBe(false);
  });

  // r2-pa lost three days to one unparseable item wedging its loop while everything behind it went
  // unseen. A bad entry must move aside, not block the queue.
  test("Given an unreadable request ahead of a good one, When a cycle runs, Then the bad one is rejected and the good one still drains", async () => {
    const dir = spoolPath(queueRoot, "mark-read");
    await writeFile(join(dir, "1754645000000-bad.json"), "{ this is not json", "utf8");
    await writeFile(
      join(dir, "1754645000001-good.json"),
      JSON.stringify({
        id: "0199f1a0-0000-7000-8000-00000000000c",
        type: "gmail",
        source: SOURCE,
        gmailId: "m2",
        entryId: "0199f1a0-0000-7000-8000-00000000000d",
        requestedAt: "2026-08-08T09:20:00.000Z",
      }),
      "utf8",
    );

    const report = await runCycle({
      mailboxes: [fakeMailbox({ messages: [] })],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.rejected).toBe(1);
    expect(report.markReadDrained).toBe(1);
    expect(db.wasMarkedRead(SOURCE, "m2")).toBe(true);
    expect(await entriesIn("rejected")).toHaveLength(1);
    expect(await entriesIn("mark-read")).toHaveLength(0);
  });

  test("Given a request written by an older build missing a field, When a cycle runs, Then it is rejected rather than recorded", async () => {
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), "1754645000000-skew.json"),
      JSON.stringify({ id: "0199f1a0-0000-7000-8000-00000000000e", gmailId: "m3" }),
      "utf8",
    );

    const report = await runCycle({
      mailboxes: [fakeMailbox({ messages: [] })],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.rejected).toBe(1);
    expect(db.wasMarkedRead(SOURCE, "m3")).toBe(false);
  });
});

// The failure this exists for: an Ollama outage looks exactly like a quiet inbox. Mail is delayed
// rather than lost — the cursor never moves — so what the owner loses is *knowing*, and `steward`
// is the only service in a position to notice.
describe("saying the model is down", () => {
  const down = new Error("fetch failed");

  async function alertsSpooled(): Promise<string[]> {
    const paths = await entriesIn("now");
    const texts: string[] = [];
    for (const path of paths) {
      const entry = QueueEntry.parse(JSON.parse(await readFile(path, "utf8")));
      if (entry.type === "alert") texts.push(entry.alert.text);
    }
    return texts;
  }

  test("Given the model will not answer, When a cycle runs, Then the owner is told and the mail is held rather than lost", async () => {
    const mailbox = fakeMailbox({ messages: [message("m1")], historyId: "h-99" });

    await runCycle({
      mailboxes: [mailbox],
      classifier: fakeClassifier({}, { failWith: down }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(await alertsSpooled()).toHaveLength(1);
    // Held, not lost: no decision recorded, so the message is not "seen", and the cursor never
    // advanced — so the very next cycle reads exactly this mail again.
    expect(db.hasSeen(SOURCE, "m1")).toBe(false);
    expect(db.getCursor(SOURCE)).toBeNull();
  });

  test("Given the outage has already been announced, When it continues, Then nothing further is said", async () => {
    const classifier = fakeClassifier({}, { failWith: down });
    const deps = {
      mailboxes: [fakeMailbox({ messages: [message("m1")] })],
      classifier,
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    };

    await runCycle(deps);
    await runCycle(deps);
    await runCycle(deps);

    // Three failed cycles, one alert. At a sixty-second poll the alternative is 1440 a day.
    expect(await alertsSpooled()).toHaveLength(1);
  });

  test("Given the model answers again, When a cycle runs, Then the owner is told it is back", async () => {
    await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("m1")] })],
      classifier: fakeClassifier({}, { failWith: down }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });
    expect(db.outageSince("model", "")).not.toBeNull();

    await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("m1")] })],
      classifier: fakeClassifier({ m1: "now" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    const said = await alertsSpooled();
    expect(said).toHaveLength(2);
    // By content rather than by position: two entries written in the same millisecond are ordered
    // by the uuid in their filename. Real alerts are cycles apart, so this only bites here.
    expect(said.join("\n")).toContain("answering again");
    expect(db.outageSince("model", "")).toBeNull();
  });

  // The all-clear cannot wait for mail to prove the model is back: an outage that ends during a
  // quiet night would otherwise go unannounced until something happened to arrive.
  test("Given an outage and an empty mailbox, When the model becomes reachable, Then the all-clear still arrives", async () => {
    await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("m1")] })],
      classifier: fakeClassifier({}, { failWith: down }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    await runCycle({
      mailboxes: [fakeMailbox({ messages: [] })],
      classifier: fakeClassifier({}, { failWith: down, reachable: true }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect((await alertsSpooled()).join("\n")).toContain("answering again");
  });

  // The probe is only for deciding whether an outage has ended. Asking on every ordinary cycle
  // would be a request a minute, forever, to answer a question nobody asked.
  test("Given nothing is wrong, When a cycle runs, Then the model is not asked whether it is back", async () => {
    const classifier = fakeClassifier({ m1: "never" });

    await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("m1")] })],
      classifier,
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(classifier.probes).toBe(0);
  });
});

// "after 1 minutes" shipped in the first live run of this. The wording is the whole product here —
// an alert nobody can read cleanly is an alert that gets ignored — and it is not otherwise covered,
// because a test cannot easily hold an outage open for an hour.
describe("how long an outage lasted, in words", () => {
  const at = (ms: number): Date => new Date(Date.UTC(2026, 7, 9, 0, 0, 0) + ms);

  test("Given durations either side of each boundary, When they are worded, Then each reads as English", () => {
    const since = at(0);
    expect(howLong(since, at(20_000))).toBe("less than a minute");
    expect(howLong(since, at(60_000))).toBe("a minute");
    expect(howLong(since, at(14 * 60_000))).toBe("14 minutes");
    expect(howLong(since, at(60 * 60_000))).toBe("an hour");
    expect(howLong(since, at(5 * 60 * 60_000))).toBe("5 hours");
  });
});

// Everything below exists because there can be more than one mailbox. The failures they pin are all
// silent ones — nothing here crashes when it goes wrong, it just quietly stops doing its job.
describe("watching more than one mailbox", () => {
  test("Given two mailboxes holding the same Gmail message id, When a cycle runs, Then each is judged and recorded separately", async () => {
    // A Gmail message id is a millisecond timestamp with 20 random bits under it, so it carries no
    // mailbox identity at all. Keyed on the id alone, the second mailbox's message would read as
    // already seen and never be classified — a silent drop rather than a duplicate.
    const classifier = fakeClassifier({ shared: "now" });
    const report = await runCycle({
      mailboxes: [
        fakeMailbox({ messages: [message("shared")] }),
        fakeMailbox({ messages: [message("shared")], source: OTHER }),
      ],
      classifier,
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.polled).toBe(2);
    expect(report.alreadySeen).toBe(0);
    expect(classifier.calls).toEqual([`${SOURCE}:shared`, `${OTHER}:shared`]);
    expect(db.decisionsFor(SOURCE, "shared")).not.toBeNull();
    expect(db.decisionsFor(OTHER, "shared")).not.toBeNull();
    expect(await entriesIn("now")).toHaveLength(2);
  });

  test("Given each mailbox has its own history, When a cycle runs, Then each cursor moves on its own", async () => {
    await runCycle({
      mailboxes: [
        fakeMailbox({ messages: [], historyId: "111" }),
        fakeMailbox({ messages: [], historyId: "222", source: OTHER }),
      ],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(db.getCursor(SOURCE)).toBe("111");
    expect(db.getCursor(OTHER)).toBe("222");
  });

  // The failure this whole shape was chosen to avoid: one sick mailbox freezing the others.
  test("Given the classifier fails for the first mailbox, When a cycle runs, Then the second is still classified and only the first's cursor is held", async () => {
    db.setCursor(SOURCE, "held", new Date());
    const failing = fakeClassifier({ m1: "now" }, { failWith: new Error("ollama is not running") });
    // The model is shared, so a real outage stops both. What is under test is that the *loop* does
    // not stop: the second mailbox gets its turn rather than being skipped because the first threw.
    const report = await runCycle({
      mailboxes: [
        fakeMailbox({ messages: [message("m1")], historyId: "999" }),
        fakeMailbox({ messages: [message("m2")], historyId: "888", source: OTHER }),
      ],
      classifier: failing,
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.polled).toBe(2);
    expect(failing.calls).toEqual([`${SOURCE}:m1`, `${OTHER}:m2`]);
    // Neither cursor advanced, because neither mailbox got through its batch — that is "delayed,
    // never lost". The point is that the second was *attempted*.
    expect(db.getCursor(SOURCE)).toBe("held");
    expect(db.getCursor(OTHER)).toBeNull();
  });

  test("Given one mailbox is refused and another is fine, When a cycle runs, Then the healthy one is still polled", async () => {
    const healthy = fakeMailbox({ messages: [message("m2")], source: OTHER });
    const report = await runCycle({
      mailboxes: [
        fakeMailbox({
          messages: [],
          sourceThrows: new GmailError({ kind: "fatal", status: 401, reason: "invalidGrant" }),
        }),
        healthy,
      ],
      classifier: fakeClassifier({ m2: "now" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.dead).toBe(1);
    expect(report.polled).toBe(1);
    expect(db.decisionsFor(OTHER, "m2")).not.toBeNull();
  });

  // A mailbox that has never resolved cannot be named by its address, so the alert falls back to
  // its label. Saying nothing at all would be the one outcome worse than an imprecise name.
  test("Given a mailbox whose token has never worked, When cycles run, Then it is announced once under its label", async () => {
    const deps = {
      mailboxes: [
        fakeMailbox({
          messages: [],
          label: "the mailbox in slot 1",
          sourceThrows: new GmailError({ kind: "fatal", status: 401, reason: "invalidGrant" }),
        }),
      ],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    };

    await runCycle(deps);
    await runCycle(deps);

    // Once, not once per cycle — the same dedup task H built for the model outage.
    const alerts = await entriesIn("now");
    expect(alerts).toHaveLength(1);
    const alert = QueueEntry.parse(JSON.parse(await readFile(alerts[0] ?? "", "utf8")));
    if (alert.type !== "alert") throw new Error("an alert should have been spooled");
    expect(alert.alert.about).toBe("source");
    expect(alert.alert.text).toContain("slot 1");
  });

  // Google failing to answer is not Google refusing. Announcing a blip as a dead mailbox would stop
  // it being polled until someone noticed, over a fault that fixes itself in seconds.
  test("Given Gmail is briefly unwell, When a cycle runs, Then no mailbox is declared dead and it is retried", async () => {
    const report = await runCycle({
      mailboxes: [
        fakeMailbox({
          messages: [],
          sourceThrows: new GmailError({ kind: "unwell", status: 503, reason: "backendError" }),
        }),
      ],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.dead).toBe(0);
    expect(report.paced).toBe(true);
    expect(await entriesIn("now")).toHaveLength(0);
    expect(db.outageSince("source", "the mailbox in slot 1")).toBeNull();
  });

  test("Given a mailbox is readable again, When a cycle runs, Then the recovery is announced", async () => {
    db.openOutage("source", SOURCE, new Date("2026-08-09T09:00:00.000Z"), "invalidGrant");

    await runCycle({
      mailboxes: [fakeMailbox({ messages: [] })],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
      now: () => new Date("2026-08-09T09:30:00.000Z"),
    });

    expect(db.outageSince("source", SOURCE)).toBeNull();
    const alerts = await entriesIn("now");
    expect(alerts).toHaveLength(1);
    const alert = QueueEntry.parse(JSON.parse(await readFile(alerts[0] ?? "", "utf8")));
    if (alert.type !== "alert") throw new Error("an alert should have been spooled");
    expect(alert.alert.text).toContain(SOURCE);
    expect(alert.alert.text).toContain("30 minutes");
  });
});

// A browser fails differently from an API, and the difference decides whether the owner hears about
// it. Getting this wrong in either direction is bad: a DM every time the laptop shuts trains them to
// ignore the channel, and silence when Outlook is signed out means a mailbox goes unread for weeks.
describe("a source reached through a browser", () => {
  function browserMailbox(throws: McpError): Mailbox {
    return {
      ...fakeMailbox({ messages: [] }),
      label: "the Outlook mailbox at https://outlook.example/mail/",
      source: () => Promise.reject(throws),
    };
  }

  test("Given Chrome is closed, When a cycle runs, Then nothing is announced and it is counted", async () => {
    // A shut laptop is not news. It is still counted, so a source that is quietly unreachable for
    // days is visible in the log rather than invisible everywhere.
    const report = await runCycle({
      mailboxes: [browserMailbox(new McpError("npx exited (1) — is Chrome running?"))],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.unreachable).toBe(1);
    expect(report.dead).toBe(0);
    expect(await entriesIn("now")).toHaveLength(0);
  });

  test("Given Outlook is signed out, When cycles run, Then it is announced once like any dead mailbox", async () => {
    // The browser answered; the mailbox was wrong. Nobody knows but this machine.
    const deps = {
      mailboxes: [browserMailbox(new McpError("could not read the mailbox address", "broken"))],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    };

    const report = await runCycle(deps);
    await runCycle(deps);

    expect(report.dead).toBe(1);
    expect(report.unreachable).toBe(0);
    const alerts = await entriesIn("now");
    expect(alerts).toHaveLength(1);
    const alert = QueueEntry.parse(JSON.parse(await readFile(alerts[0] ?? "", "utf8")));
    if (alert.type !== "alert") throw new Error("an alert should have been spooled");
    expect(alert.alert.text).toContain("could not read the mailbox address");
    // The sentence has to work for a browser too — it used to say "Gmail refused its credentials"
    // whatever had happened, which would be a lie half the time now.
    expect(alert.alert.text).not.toContain("Gmail");
  });

  test("Given a source that links to itself elsewhere, When mail is spooled, Then the entry carries that link", async () => {
    // The bug this closes: herald built every link as `mail.google.com/?authuser=<address>`, so an
    // corporate-tenant message opened Gmail's "account temporarily unavailable" page instead of the message.
    await runCycle({
      mailboxes: [
        fakeMailbox({
          messages: [message("m1")],
          source: "you@corp.example",
          permalink: (_source, id) => `https://outlook.example/mail/inbox/id/${id}`,
        }),
      ],
      classifier: fakeClassifier({ m1: "now" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    const spooled = await entriesIn("now");
    const entry = QueueEntry.parse(JSON.parse(await readFile(spooled[0] ?? "", "utf8")));
    expect(entry.type).toBe("gmail");
    if (entry.type !== "gmail") throw new Error("mail should have been spooled");
    expect(entry.permalink).toBe("https://outlook.example/mail/inbox/id/m1");
  });

  test("Given a Gmail mailbox, When mail is spooled, Then the link is the Gmail one it always was", async () => {
    await runCycle({
      mailboxes: [fakeMailbox({ messages: [message("m1")] })],
      classifier: fakeClassifier({ m1: "now" }),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    const spooled = await entriesIn("now");
    const entry = QueueEntry.parse(JSON.parse(await readFile(spooled[0] ?? "", "utf8")));
    if (entry.type !== "gmail") throw new Error("mail should have been spooled");
    expect(entry.permalink).toBe(gmailPermalink("m1", SOURCE));
  });
});

// Sources no longer share one beat: Gmail is an API call every minute, a browser is driven every
// half hour. Whose turn it is has to be decidable without asking a mailbox anything, because asking
// is the expensive part.
describe("whose turn it is", () => {
  const gmail = (): Mailbox => fakeMailbox({ messages: [] });
  const browser = (): Mailbox =>
    fakeMailbox({ messages: [], beat: beatFor("*/30 * * * *", "a browser") });

  test("Given nothing has been polled yet, When a cycle comes round, Then every source takes a turn", () => {
    // Including after a restart, which is when you most want to know the browser path still works.
    const mailboxes = [gmail(), browser()];

    const due = mailboxesDue(mailboxes, new Map(), new Date("2026-08-09T09:00:00.000Z"));

    expect(due).toHaveLength(2);
  });

  test("Given a browser was polled a minute ago, When the next cycle comes round, Then only Gmail takes a turn", () => {
    const mailboxes = [gmail(), browser()];
    const lastPolled = new Map<Mailbox, Date>();
    mailboxesDue(mailboxes, lastPolled, new Date("2026-08-09T09:00:00.000Z"));

    const due = mailboxesDue(mailboxes, lastPolled, new Date("2026-08-09T09:01:00.000Z"));

    expect(due).toEqual([mailboxes[0] as Mailbox]);
  });

  test("Given a browser's interval has passed, When the next cycle comes round, Then it takes a turn again", () => {
    const mailboxes = [gmail(), browser()];
    const lastPolled = new Map<Mailbox, Date>();
    mailboxesDue(mailboxes, lastPolled, new Date("2026-08-09T09:00:00.000Z"));

    const due = mailboxesDue(mailboxes, lastPolled, new Date("2026-08-09T09:31:00.000Z"));

    expect(due).toHaveLength(2);
  });

  test("Given a source is not due, When the cycle runs, Then its mark-read requests are left alone rather than dropped", async () => {
    // The consequence of skipping a source entirely, and it has to be the safe one: marking read is
    // a browser action and waits for the browser's beat. Handing the request to nobody — or worse,
    // to another mailbox — is how read state gets lost with nothing said.
    const theirs = fakeMailbox({
      messages: [],
      source: OTHER,
      beat: beatFor("*/30 * * * *", "a browser"),
    });
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), "1754645000000-owed.json"),
      JSON.stringify({
        id: "0199f1a0-0000-7000-8000-0000000000f1",
        type: "gmail",
        source: OTHER,
        gmailId: "m9",
        entryId: "0199f1a0-0000-7000-8000-0000000000f2",
        requestedAt: "2026-08-09T09:20:00.000Z",
      }),
      "utf8",
    );

    const report = await runCycle({
      mailboxes: mailboxesDue([theirs], new Map([[theirs, new Date()]]), new Date()),
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.markReadForeign).toBe(1);
    expect(report.markReadDrained).toBe(0);
    expect(theirs.marked).toEqual([]);
    expect(await listEntries(spoolPath(queueRoot, "mark-read"))).toHaveLength(1);
  });
});

// The silent one. Handing a message id to the wrong account's token 404s, which `markRead` reports
// as `gone`, which drops the request as "deleted since it was announced". Read state lost, nothing
// said, nothing logged as wrong.
describe("mark-read requests belong to one mailbox", () => {
  async function requestFor(source: string, gmailId: string, name: string): Promise<void> {
    await writeFile(
      join(spoolPath(queueRoot, "mark-read"), name),
      JSON.stringify({
        id: "0199f1a0-0000-7000-8000-0000000000f1",
        type: "gmail",
        source,
        gmailId,
        entryId: "0199f1a0-0000-7000-8000-0000000000f2",
        requestedAt: "2026-08-09T09:20:00.000Z",
      }),
      "utf8",
    );
  }

  test("Given a request for a mailbox this cycle does not hold, When the drain runs, Then it is left in place and never marked", async () => {
    await requestFor(OTHER, "m9", "1754645000000-foreign.json");
    const mailbox = fakeMailbox({ messages: [] });

    const report = await runCycle({
      mailboxes: [mailbox],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.markReadForeign).toBe(1);
    expect(report.markReadDrained).toBe(0);
    // The wrong token was never asked. That is the whole point: asking would have looked like success.
    expect(mailbox.marked).toEqual([]);
    expect(await entriesIn("mark-read")).toHaveLength(1);
    expect(db.wasMarkedRead(OTHER, "m9")).toBe(false);
  });

  test("Given requests for two mailboxes, When both are held, Then each is marked by its own", async () => {
    await requestFor(SOURCE, "m1", "1754645000000-a.json");
    await requestFor(OTHER, "m2", "1754645000001-b.json");
    const mine = fakeMailbox({ messages: [] });
    const theirs = fakeMailbox({ messages: [], source: OTHER });

    const report = await runCycle({
      mailboxes: [mine, theirs],
      classifier: fakeClassifier({}),
      db,
      queueRoot,
      maxMessagesPerCycle: 50,
    });

    expect(report.markReadDrained).toBe(2);
    expect(mine.marked).toEqual(["m1"]);
    expect(theirs.marked).toEqual(["m2"]);
    expect(await entriesIn("mark-read")).toHaveLength(0);
  });
});
