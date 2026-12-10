import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { type GmailEntry, MarkReadRequest, type QueueBucket } from "@r2/contracts";
import { ensureSpool, entryName, listEntries, spoolPath, writeEntry } from "@r2/contracts/spool";
import { MessageFlags } from "discord-api-types/v10";
import { beforeEach, describe, expect, test } from "vitest";
import type { Composer, Composition, SourceLabels } from "./compose.ts";
import { type BucketPlan, runCycle, runCycleSafely } from "./cycle.ts";
import { HeraldDb } from "./db.ts";
import { startFakeDiscord } from "./fake-discord.ts";
import { DiscordNotifier, type Notifier, NotifyError } from "./notify.ts";

// This is the payoff of splitting the two services: everything below runs against hand-written
// JSON, with no Gmail, no credentials and no `steward` database anywhere in sight.

const ACCOUNT = "someone@example.com";
/** Nicknames are display-only, so most tests pass an empty map and see the address. */
const LABELS: SourceLabels = {};

/** A real RFC 822 message, encoded the way `steward` spools it. */
function rawOf(from: string, subject: string, body: string): string {
  const eml = [`From: ${from}`, `Subject: ${subject}`, "Content-Type: text/plain", "", body].join(
    "\r\n",
  );
  return Buffer.from(eml, "utf8").toString("base64url");
}

function entry(overrides: Partial<GmailEntry> = {}): GmailEntry {
  return {
    id: "0199f1a0-0000-7000-8000-000000000001",
    type: "gmail",
    source: ACCOUNT,
    receivedAt: "2026-08-08T09:00:00.000Z",
    gmail: {
      id: "m1",
      raw: rawOf(
        "Dana Whitfield <dana@example.com>",
        "Re: room for the 4pm",
        "Did the booking for the 4pm hold?",
      ),
    },
    ...overrides,
  };
}

/** The real timetable: day twice a day, week twice a week, silent when there is nothing to say. */
function plans(
  overrides: Partial<Record<QueueBucket, Partial<BucketPlan>>> = {},
): Record<QueueBucket, BucketPlan> {
  return {
    now: { schedules: [], whenEmpty: "quiet", ...overrides.now },
    day: {
      schedules: [
        { hour: 8, minute: 0 },
        { hour: 17, minute: 0 },
      ],
      whenEmpty: "quiet",
      ...overrides.day,
    },
    week: {
      schedules: [{ hour: 8, minute: 0, weekday: 1 }],
      whenEmpty: "quiet",
      ...overrides.week,
    },
  };
}

/** Composes each entry into its own line, so a batch of one reads exactly as it always has. */
function fakeComposer(
  text: (entry: GmailEntry, index: number) => string = (): string =>
    "Dana is asking whether the 4pm room booking held.",
  header = "",
): Composer {
  return {
    compose: (entries: GmailEntry[]): Promise<Composition> =>
      Promise.resolve({
        header,
        items: entries.map((one, index) => ({
          entry: one,
          text: text(one, index),
          actionUrl: null,
        })),
        model: "fake-model",
      }),
  };
}

const brokenComposer: Composer = {
  compose: (): Promise<Composition> => Promise.reject(new Error("ollama is not running")),
};

function collectingNotifier(): Notifier & { sent: string[] } {
  const sent: string[] = [];
  return {
    sent,
    send: (text: string): Promise<void> => {
      sent.push(text);
      return Promise.resolve();
    },
  };
}

let queueRoot: string;
let db: HeraldDb;

beforeEach(async () => {
  queueRoot = await mkdtemp(join(tmpdir(), "r2-herald-"));
  await ensureSpool(queueRoot);
  db = new HeraldDb(":memory:");
});

async function spool(value: unknown, name = "1754645000000-e1"): Promise<void> {
  await writeEntry(spoolPath(queueRoot, "now"), name, value);
}

async function spoolTo(bucket: QueueBucket, value: unknown, name: string): Promise<void> {
  await writeEntry(spoolPath(queueRoot, bucket), name, value);
}

async function pathsIn(dir: QueueBucket | "mark-read" | "rejected"): Promise<string[]> {
  return listEntries(spoolPath(queueRoot, dir));
}

describe("announcing a now entry", () => {
  test("Given one entry in now, When a cycle runs, Then it is sent, a mark-read is requested, and the entry is cleared", async () => {
    await spool(entry());
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.sent).toBe(1);
    expect(notifier.sent[0]?.split("\n")[1]).toMatch(
      /^📧 Dana is asking whether the 4pm room booking held\./,
    );

    const requests = await pathsIn("mark-read");
    expect(requests).toHaveLength(1);
    const request = MarkReadRequest.parse(JSON.parse(await readFile(requests[0] ?? "", "utf8")));
    expect(request.gmailId).toBe("m1");
    expect(request.entryId).toBe(entry().id);

    expect(await pathsIn("now")).toHaveLength(0);
  });

  test("Given a sent entry, When a cycle finishes, Then what was written is recorded verbatim", async () => {
    await spool(entry());

    await runCycle({
      composer: fakeComposer(() => "Dana wants the 4pm room."),
      notifier: collectingNotifier(),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    const recorded = db.announcementsFor(entry().id);
    expect(recorded).toHaveLength(1);
    expect(recorded[0]?.message.split("\n")[1]).toMatch(/^📧 Dana wants the 4pm room\./);
    expect(recorded[0]?.gmailId).toBe("m1");
    expect(recorded[0]?.bucket).toBe("now");
  });

  test("Given several entries, When a cycle runs, Then they are announced oldest first", async () => {
    await spool(
      entry({ id: "0199f1a0-0000-7000-8000-00000000000b", gmail: { id: "older", raw: "" } }),
      "1754645000000-a",
    );
    await spool(
      entry({ id: "0199f1a0-0000-7000-8000-00000000000c", gmail: { id: "newer", raw: "" } }),
      "1754645999999-b",
    );

    const notifier = collectingNotifier();
    const composer = fakeComposer((one, index) => `${String(index + 1)}:${one.gmail.id}`);

    await runCycle({
      composer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    // `now` is a pile like any other, so a quiet minute that happens to hold two of them says both
    // in one message — the ordering within it is still oldest first.
    // Dropping the mailbox heading: what is under test is the order of the items beneath it.
    const lines = (notifier.sent[0] ?? "").split("\n").filter((line) => line.startsWith("📧"));
    expect(lines.map((line) => line.split(" ")[1])).toEqual(["1:older", "2:newer"]);
  });
});

describe("entries that cannot be understood", () => {
  // Version skew: the file on disk was written by a different build. Types cannot catch that,
  // which is why the read side validates at all.
  test("Given an entry from an older build missing a field, When a cycle runs, Then it is rejected and nothing is sent", async () => {
    const { receivedAt: _dropped, ...olderBuild } = entry();
    await spool(olderBuild);
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.rejected).toBe(1);
    expect(report.rejectedWaiting).toBe(1);
    expect(notifier.sent).toHaveLength(0);
    expect(await pathsIn("rejected")).toHaveLength(1);
    expect(await pathsIn("now")).toHaveLength(0);
  });

  // r2-pa lost three days to one unparseable item wedging its loop while everything behind it went
  // unseen.
  test("Given an unreadable entry ahead of a good one, When a cycle runs, Then the good one is still announced", async () => {
    await writeFile(
      join(spoolPath(queueRoot, "now"), "1754645000000-bad.json"),
      "{ not json",
      "utf8",
    );
    await spool(entry(), "1754645000001-good");
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.rejected).toBe(1);
    expect(report.sent).toBe(1);
    expect(notifier.sent).toHaveLength(1);
  });
});

describe("when something is unavailable", () => {
  // There is no degraded wording any more. A model outage delays mail and never loses it, which is
  // the trade `plainFallback` used to hide: it only ever fired when `steward` had already composed
  // successfully against the same Ollama, so it guarded a window that barely existed.
  test("Given the model is unreachable, When a cycle runs, Then nothing is sent and the entry survives for the next attempt", async () => {
    await spool(entry());
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: brokenComposer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.sent).toBe(0);
    expect(report.deferred).toBe(1);
    expect(notifier.sent).toHaveLength(0);
    expect(await pathsIn("now")).toHaveLength(1);
    expect(await pathsIn("mark-read")).toHaveLength(0);
    expect(db.count()).toBe(0);
  });

  test("Given the model comes back, When the next cycle runs, Then the waiting entry is announced properly", async () => {
    await spool(entry());
    await runCycle({
      composer: brokenComposer,
      notifier: collectingNotifier(),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    const notifier = collectingNotifier();
    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.sent).toBe(1);
    expect(await pathsIn("now")).toHaveLength(0);
  });

  // Clearing on delivered, not on read: a crash between picking an entry up and sending it must
  // re-send, not drop.
  test("Given Discord is unreachable, When a cycle runs, Then the entry survives and nothing is marked read", async () => {
    await spool(entry());
    const notifier: Notifier = {
      send: (): Promise<void> => Promise.reject(new NotifyError("discord is down")),
    };

    const outcome = await runCycleSafely({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(outcome).toEqual({ backOff: true });
    expect(await pathsIn("now")).toHaveLength(1);
    expect(await pathsIn("mark-read")).toHaveLength(0);
    expect(db.count()).toBe(0);
  });

  test("Given Discord recovers, When the next cycle runs, Then the surviving entry is announced", async () => {
    await spool(entry());
    const failing: Notifier = {
      send: (): Promise<void> => Promise.reject(new NotifyError("discord is down")),
    };
    await runCycleSafely({
      composer: fakeComposer(),
      notifier: failing,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    const notifier = collectingNotifier();
    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.sent).toBe(1);
    expect(notifier.sent).toHaveLength(1);
    expect(await pathsIn("now")).toHaveLength(0);
  });
});

// Slice 2. `day` and `week` used to pile up unsent, which meant two of the four piles `SPEC.md`
// promises did nothing.
describe("digests", () => {
  /** A day pile of three, spooled in a known order. */
  async function spoolDayPile(): Promise<void> {
    for (const [index, gmailId] of ["d1", "d2", "d3"].entries()) {
      await spoolTo(
        "day",
        entry({
          id: `0199f1a0-0000-7000-8000-00000000010${String(index)}`,
          gmail: { id: gmailId, raw: rawOf("Sender", `Subject ${gmailId}`, "Body") },
        }),
        `175464500000${String(index)}-${gmailId}`,
      );
    }
  }

  test("Given a day pile and a boundary that has passed, When a cycle runs, Then one message covers the whole pile", async () => {
    await spoolDayPile();
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer((one) => `About ${one.gmail.id}.`, "Three things want an answer."),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    expect(report.sent).toBe(3);
    expect(notifier.sent).toHaveLength(1);
    expect(notifier.sent[0]).toContain("Three things want an answer.");
    for (const gmailId of ["d1", "d2", "d3"])
      expect(notifier.sent[0]).toContain(`About ${gmailId}.`);

    expect(await pathsIn("day")).toHaveLength(0);
    expect(await pathsIn("mark-read")).toHaveLength(3);
  });

  // herald wakes every sixty seconds; at 09:01 it has to know the 08:00 delivery already went.
  test("Given the day pile was already delivered for this boundary, When another cycle runs a minute later, Then nothing is sent again", async () => {
    await spoolDayPile();
    const first = collectingNotifier();
    const deps = {
      composer: fakeComposer(),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
      now: (): Date => new Date("2026-08-08T09:00:00"),
    };

    await runCycle({ ...deps, notifier: first });

    await spoolTo(
      "day",
      entry({ id: "0199f1a0-0000-7000-8000-000000000199", gmail: { id: "late", raw: "" } }),
      "1754645999999-late",
    );
    const second = collectingNotifier();
    const report = await runCycle({
      ...deps,
      notifier: second,
      now: () => new Date("2026-08-08T09:01:00"),
    });

    expect(second.sent).toHaveLength(0);
    expect(report.sent).toBe(0);
    // The late arrival waits for the next delivery rather than becoming an interruption.
    expect(await pathsIn("day")).toHaveLength(1);
  });

  test("Given a pile left waiting, When the next delivery time comes round, Then it goes out", async () => {
    await spoolDayPile();
    const deps = {
      composer: fakeComposer(),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    };

    await runCycle({
      ...deps,
      notifier: collectingNotifier(),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    await spoolTo(
      "day",
      entry({ id: "0199f1a0-0000-7000-8000-000000000199", gmail: { id: "late", raw: "" } }),
      "1754645999999-late",
    );

    const evening = collectingNotifier();
    const report = await runCycle({
      ...deps,
      notifier: evening,
      now: () => new Date("2026-08-08T17:30:00"),
    });

    expect(report.sent).toBe(1);
    expect(evening.sent).toHaveLength(1);
    expect(await pathsIn("day")).toHaveLength(0);
  });

  test("Given a day pile bigger than one Discord message, When a cycle runs, Then every entry is still announced and cleared", async () => {
    for (let i = 0; i < 30; i += 1) {
      await spoolTo(
        "day",
        entry({
          id: `0199f1a0-0000-7000-8000-0000000002${String(i).padStart(2, "0")}`,
          gmail: { id: `big${String(i)}`, raw: "" },
        }),
        `17546450${String(i).padStart(5, "0")}-big${String(i)}`,
      );
    }
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer(
        (one) => `A reasonably wordy sentence about ${one.gmail.id} that takes up room.`,
      ),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    expect(report.sent).toBe(30);
    expect(notifier.sent.length).toBeGreaterThan(1);
    for (const message of notifier.sent) expect(message.length).toBeLessThanOrEqual(2000);
    expect(await pathsIn("day")).toHaveLength(0);
    expect(await pathsIn("mark-read")).toHaveLength(30);
  });

  test("Given nothing in the day pile and a bucket set to stay quiet, When the boundary passes, Then nothing is said", async () => {
    const notifier = collectingNotifier();

    await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans({ day: { whenEmpty: "quiet" } }),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    expect(notifier.sent).toHaveLength(0);
  });

  test("Given nothing in the day pile and a bucket set to speak up, When the boundary passes, Then it says there is nothing", async () => {
    const notifier = collectingNotifier();

    await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans({ day: { whenEmpty: "say" } }),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    expect(notifier.sent).toHaveLength(1);
    expect(notifier.sent[0]).toContain("day");
  });

  // The boundary must not be marked delivered when the pile behind it did not go, or the digest
  // would wait for the next delivery time instead of the next poll.
  test("Given the model is unreachable at a boundary, When it comes back a minute later, Then the digest still goes out", async () => {
    await spoolDayPile();
    const deps = { db, queueRoot, sourceLabels: LABELS, plans: plans() };

    await runCycle({
      ...deps,
      composer: brokenComposer,
      notifier: collectingNotifier(),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    const notifier = collectingNotifier();
    const report = await runCycle({
      ...deps,
      composer: fakeComposer(),
      notifier,
      now: () => new Date("2026-08-08T09:01:00"),
    });

    expect(report.sent).toBe(3);
    expect(notifier.sent).toHaveLength(1);
  });

  test("Given a week pile, When only the day boundary has passed, Then the week pile is left alone", async () => {
    await spoolTo(
      "week",
      entry({ id: "0199f1a0-0000-7000-8000-000000000301", gmail: { id: "w1", raw: "" } }),
      "1754645000000-w1",
    );
    const notifier = collectingNotifier();

    // Saturday: the weekly Monday delivery has already been recorded as done.
    db.recordDeliveredBoundary("week", new Date("2026-08-03T08:00:00"));

    await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    expect(notifier.sent).toHaveLength(0);
    expect(await pathsIn("week")).toHaveLength(1);
  });

  // An entry the model silently skipped was never announced, so deleting it would lose it.
  test("Given the model leaves one email out, When the digest is sent, Then that entry stays queued for next time", async () => {
    await spoolDayPile();
    const partial: Composer = {
      compose: (entries: GmailEntry[]): Promise<Composition> =>
        Promise.resolve({
          header: "Two things.",
          items: entries.slice(0, 2).map((one) => ({
            entry: one,
            text: `About ${one.gmail.id}.`,
            actionUrl: null,
          })),
          model: "fake-model",
        }),
    };

    const report = await runCycle({
      composer: partial,
      notifier: collectingNotifier(),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
      now: () => new Date("2026-08-08T09:00:00"),
    });

    expect(report.sent).toBe(2);
    expect(await pathsIn("day")).toHaveLength(1);
    expect(await pathsIn("mark-read")).toHaveLength(2);
  });
});

// Rung 2 of the fidelity ladder — the real @discordjs/rest client against a served fake.
describe("the real Discord client", () => {
  test("Given an entry to announce, When it is sent, Then Discord receives the composed text in a DM", async () => {
    const discord = await startFakeDiscord();
    await spool(entry());

    const report = await runCycle({
      composer: fakeComposer(() => "Dana is asking about the 4pm room."),
      notifier: new DiscordNotifier({ token: "fake", ownerId: "999", api: discord.api }),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(report.sent).toBe(1);
    expect(discord.sent).toHaveLength(1);
    expect(discord.sent[0]?.channelId).toBe("dm-channel");
    expect(discord.sent[0]?.content).toBe(
      "**someone@example.com**\n📧 Dana is asking about the 4pm room. [↗](https://mail.google.com/mail/?authuser=someone@example.com#all/m1)",
    );
    discord.stop();
  });

  test("Given mail from Gmail, When it is announced, Then the source emoji leads the message", async () => {
    const discord = await startFakeDiscord();
    await spool(entry());

    await runCycle({
      composer: fakeComposer(() => "Dana is asking about the 4pm room."),
      notifier: new DiscordNotifier({ token: "fake", ownerId: "999", api: discord.api }),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    // Front of the *item*, not buried in it: the point is knowing what this is before reading it.
    // The mailbox heading sits above it — which mailbox and what kind of thing are two facts, and
    // the emoji still answers the second one at a glance.
    const lines = discord.sent[0]?.content.split("\n") ?? [];
    expect(lines[0]?.startsWith("**")).toBe(true);
    expect(lines[1]?.startsWith("📧")).toBe(true);
    discord.stop();
  });

  test("Given a message carrying a Gmail link, When it is sent, Then Discord is asked to suppress the embed", async () => {
    const discord = await startFakeDiscord();
    await spool(entry());

    await runCycle({
      composer: fakeComposer(),
      notifier: new DiscordNotifier({ token: "fake", ownerId: "999", api: discord.api }),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    // Without this flag Discord unfurls the deep link into a rich embed taller than the message.
    expect(discord.sent[0]?.flags).toBe(MessageFlags.SuppressEmbeds);
    discord.stop();
  });

  test("Given Discord refuses the send, When a cycle runs, Then the entry is left in place to retry", async () => {
    const discord = await startFakeDiscord();
    discord.failWith = 500;
    await spool(entry());

    const outcome = await runCycleSafely({
      composer: fakeComposer(),
      notifier: new DiscordNotifier({ token: "fake", ownerId: "999", api: discord.api }),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });
    discord.stop();

    expect(outcome).toEqual({ backOff: true });
    expect(await pathsIn("now")).toHaveLength(1);
    expect(await pathsIn("mark-read")).toHaveLength(0);
  });
});

describe("the queue as steward will read it", () => {
  test("Given herald has announced an entry, When steward reads the return queue, Then the request validates against the contract", async () => {
    await spool(entry());
    await runCycle({
      composer: fakeComposer(),
      notifier: collectingNotifier(),
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    const [path] = await pathsIn("mark-read");
    const parsed = MarkReadRequest.safeParse(JSON.parse(await readFile(path ?? "", "utf8")));

    expect(parsed.success).toBe(true);
  });

  test("Given an entry name, When it is built, Then it sorts oldest first", () => {
    const older = entryName("a", new Date("2026-08-08T09:00:00.000Z"));
    const newer = entryName("b", new Date("2026-08-08T10:00:00.000Z"));

    expect([newer, older].sort()).toEqual([older, newer]);
  });
});

// The other half of task H. `steward` can notice the model is down but cannot speak; `herald` can
// speak but would never notice, because a model that will not classify spools nothing for it to
// miss. So the noticing travels down the queue as an entry, and this is where it is said out loud.
describe("announcing an alert", () => {
  function alert(text = "The classifier stopped answering."): unknown {
    return {
      id: "0199f1a0-0000-7000-8000-0000000000a1",
      type: "alert",
      receivedAt: "2026-08-09T04:15:00.000Z",
      alert: { text, about: "model" },
    };
  }

  test("Given an alert in now, When a cycle runs, Then it is sent as written and cleared", async () => {
    await spool(alert());
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent).toEqual(["🔌 The classifier stopped answering."]);
    expect(report.sent).toBe(1);
    expect(await pathsIn("now")).toHaveLength(0);
    // There is no mail behind an alert, so there is nothing to mark read and nothing whose wording
    // is worth reviewing later.
    expect(await pathsIn("mark-read")).toHaveLength(0);
    expect(db.count()).toBe(0);
  });

  // The whole point. An alert is usually *about* the model being unreachable, so if announcing one
  // needed the model, it would be silent in precisely the case it exists for.
  test("Given the model is unreachable, When a cycle runs, Then the alert is still announced while the mail waits", async () => {
    await spool(alert(), "1754645000000-a1");
    await spool(entry(), "1754645000001-e1");
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: brokenComposer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent).toEqual(["🔌 The classifier stopped answering."]);
    // The mail is untouched and goes out when the model is back — delayed, never lost.
    expect(report.deferred).toBe(1);
    expect(await pathsIn("now")).toHaveLength(1);
  });

  // An alert that cannot be understood must not wedge the queue behind it, and must not be
  // swallowed either — the same rule every other entry follows.
  test("Given an alert written by a build with no wording, When a cycle runs, Then it is rejected rather than sent", async () => {
    await spool({ ...(alert() as object), alert: { about: "model" } });
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: fakeComposer(),
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent).toEqual([]);
    expect(report.rejected).toBe(1);
    expect(await pathsIn("rejected")).toHaveLength(1);
  });
});

describe("announcing a commute briefing", () => {
  test("Given a commute entry and no model, When a cycle runs, Then its text is sent verbatim and cleared", async () => {
    await spool({
      id: "0199f1a0-0000-7000-8000-0000000000d1",
      type: "commute",
      receivedAt: "2026-10-22T10:00:00.000Z",
      commute: { text: "To The Hall: leave by 7:00 AM." },
    });
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: brokenComposer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent).toEqual(["☀️ To The Hall: leave by 7:00 AM."]);
    expect(report.sent).toBe(1);
    expect(await pathsIn("now")).toHaveLength(0);
  });
});

describe("announcing a dream summary", () => {
  test("Given a dream entry and no model, When a cycle runs, Then its text is sent verbatim and cleared", async () => {
    await spool({
      id: "0199f1a0-0000-7000-8000-0000000000e1",
      type: "dream",
      receivedAt: "2026-10-25T08:30:00.000Z",
      dream: { text: "dream: 3 new proposals to review." },
    });
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: brokenComposer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent).toEqual(["🌙 dream: 3 new proposals to review."]);
    expect(report.sent).toBe(1);
    expect(await pathsIn("now")).toHaveLength(0);
  });
});

describe("announcing a meeting", () => {
  const meeting = (items: unknown[] = []): unknown => ({
    id: "0199f1a0-0000-7000-8000-0000000000c1",
    type: "meeting",
    receivedAt: "2026-10-08T19:31:00.000Z",
    meeting: {
      machine: "my-mac",
      path: "Users/me/Movies/2026-10-08 13-00-08.mkv.json",
      sha256: "abc",
      title: "Design sync",
      meetings: [],
      startedAt: "2026-10-08 13:00",
      durationSeconds: 4620,
      callAudio: "ok",
      items,
    },
  });

  // The model is broken here on purpose: a meeting's items are rendered, never composed, so it
  // must not matter.
  test("Given a meeting entry and no model, When a cycle runs, Then it is rendered, sent and cleared", async () => {
    await spool(meeting());
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: brokenComposer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent).toEqual([
      "📝 **Design sync** · 2026-10-08 13:00 · 77 min · no action items found",
    ]);
    expect(report.sent).toBe(1);
    expect(await pathsIn("now")).toHaveLength(0);
    expect(await pathsIn("mark-read")).toHaveLength(0);
  });

  test("Given a meeting too long for one Discord message, When a cycle runs, Then every message is sent", async () => {
    const quote = "I'll take care of that before the end of the week, no problem at all. ".repeat(
      6,
    );
    const items = Array.from({ length: 12 }, (_, i) => ({
      action: `Do thing ${String(i)}`,
      kind: "commitment",
      accountable: null,
      selfAssigned: true,
      due: null,
      saidAtSeconds: i * 60,
      quote,
    }));
    await spool(meeting(items));
    const notifier = collectingNotifier();

    const report = await runCycle({
      composer: brokenComposer,
      notifier,
      db,
      queueRoot,
      sourceLabels: LABELS,
      plans: plans(),
    });

    expect(notifier.sent.length).toBeGreaterThan(1);
    expect(report.messages).toBe(notifier.sent.length);
    expect(notifier.sent.join("\n").split("☐")).toHaveLength(13);
  });
});
