import { mkdirSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { setTimeout } from "node:timers/promises";
import { ensureSpool } from "@r2/contracts/spool";
import { noopTracing, startTracing } from "@r2/observability";
import { beatFor } from "./beat.ts";
import { OllamaClassifier } from "./classify.ts";
import { loadConfig } from "./config.ts";
import { mailboxesDue, runCycleSafely } from "./cycle.ts";
import { StewardDb } from "./db.ts";
import { authsFromEnv, GmailMailbox, type Mailbox } from "./gmail.ts";
import { log } from "./log.ts";
import { connectMcp } from "./mcp.ts";
import { OwaMailbox } from "./owa.ts";

const MAX_BACKOFF_MS = 15 * 60_000;

/** Where `newsyslog` looks to find this process. See `deployment/newsyslog/`. */
const PID_FILE = process.env.PID_FILE ?? "data/steward.pid";

/**
 * Publishes this process's pid, which is the whole reason log rotation can work here.
 *
 * `launchd` opens `StandardOutPath` itself and hands the descriptor down, and a descriptor follows
 * the *inode* — so renaming the log out from under a running service leaves it happily writing into
 * the renamed file while the live path sits at zero bytes looking healthy. Measured, not assumed.
 * The fix is for the rotation to `SIGTERM` the service: `KeepAlive` brings it straight back and
 * `launchd` opens the new file. That needs a pid, and a pid needs somewhere to be written down.
 */
function claimPidFile(path: string, onSignal: () => Promise<void>): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${String(process.pid)}\n`);

  process.on("exit", () => {
    try {
      unlinkSync(path);
      // Removing it on the way out matters more than writing it: a stale pid file outlives the
      // process, pids get reused, and `newsyslog` runs as root — so the failure mode is signalling
      // something else entirely.
    } catch {
      // Already gone. Nothing to do, and nothing worth saying.
    }
  });

  // SIGTERM otherwise terminates without running the handlers above — and SIGTERM is precisely how
  // a rotation ends this process, so that is the one path that must not leave anything behind.
  //
  // It has real work to do now, not just a file to remove. A browser source is holding tabs in the
  // owner's own Chrome, and `process.on("exit")` cannot await anything, so handing them back has to
  // happen here. Without it every log rotation orphans a pair of tabs that no later run can reach —
  // the extension only exposes tabs belonging to the connection that is live now, so a leaked tab is
  // leaked for good. Measured the hard way, in the owner's browser.
  for (const signal of ["SIGTERM", "SIGINT"] as const) {
    process.on(signal, () => {
      void onSignal().finally(() => {
        process.exit(0);
      });
    });
  }
}

async function main(): Promise<void> {
  const config = loadConfig();
  await ensureSpool(config.queueRoot);

  const db = new StewardDb(config.databasePath);
  // One mailbox per refresh token. Which address each opens is asked of Gmail on the first cycle,
  // not declared here — see `Mailbox.source`.
  const gmailboxes = authsFromEnv(config.refreshTokens).map((auth, index) => {
    const label = `the mailbox in slot ${String(index + 1)}`;
    return new GmailMailbox({
      resyncDays: config.resyncDays,
      auth,
      rootUrl: config.gmailRootUrl,
      label,
      // Built here rather than in `loadConfig` so an unreadable expression throws where a human is
      // already watching — at boot, by name — instead of at whatever hour it would first have run.
      beat: beatFor(config.gmailPollCrons[index], label),
    });
  });
  // The second kind of source, and the cycle cannot tell the difference — that is the point of
  // `Mailbox`. What is different is the beat: a browser is driven every half hour, not every
  // minute, and its session is opened and closed around each turn it takes.
  const outlooks = config.owaUrls.map(
    (url) =>
      new OwaMailbox({
        url,
        beat: beatFor(config.owaPollCron, `the Outlook mailbox at ${url}`),
        connect: () =>
          connectMcp({
            command: "npx",
            // The extension, not a browser Playwright launched: Chrome 136+ refuses
            // `--remote-debugging-port` on a signed-in profile, so the only way to the owner's own
            // Outlook session is through Microsoft's extension. `PLAYWRIGHT_MCP_EXTENSION_TOKEN` is
            // read from the environment by the server itself, which the child inherits — without it
            // every connection waits for a human to click approve.
            args: ["@playwright/mcp@latest", "--extension"],
          }),
      }),
  );
  const mailboxes = [...gmailboxes, ...outlooks];
  // Asked here because this is the only place that can see both kinds. A watcher with nothing to
  // watch would otherwise poll an empty list forever, looking healthy in the log while reading no
  // mail at all — the silent failure this whole service exists to prevent, in its purest form.
  if (mailboxes.length === 0) {
    throw new Error(
      "No mailboxes configured. Set at least one GOOGLE_REFRESH_TOKEN_<n> or OWA_URL_<n>.",
    );
  }
  /**
   * Hands the browser back: closes the tabs this service opened, and ends the session.
   *
   * Called after every cycle and again on the way out, because those are the two ways a turn can
   * end and a tab left behind by either is a tab nobody can ever close — the extension only exposes
   * tabs belonging to the connection that is live now.
   */
  const releaseBrowsers = async (): Promise<void> => {
    for (const outlook of outlooks) await outlook.disconnect();
  };
  claimPidFile(PID_FILE, releaseBrowsers);

  /** Whose turn it is. See `mailboxesDue` — in memory, so a restart gives everyone a turn. */
  const lastPolled = new Map<Mailbox, Date>();
  const tracing =
    config.otlpEndpoint === undefined
      ? noopTracing()
      : startTracing({
          serviceName: "steward",
          endpoint: config.otlpEndpoint,
          projectName: config.traceProject,
        });
  const classifier = new OllamaClassifier({
    host: config.ollamaHost,
    model: config.model,
    promptDir: config.promptDir,
    tracer: tracing.tracer,
  });

  log.info("steward.start", {
    queueRoot: config.queueRoot,
    database: config.databasePath,
    // A count, not addresses: nothing here has asked Gmail yet, and printing a guess is how a
    // configured name comes to be believed over the token it belongs to.
    mailboxes: gmailboxes.length,
    outlookMailboxes: outlooks.length,
    // The schedules, not just their count: a mailbox quietly reading once a day because a cron was
    // mistyped into the wrong slot looks exactly like a quiet mailbox, and this is the one line
    // that would show it. Slot order, `every cycle` where nothing was configured.
    gmailPollCrons: config.gmailPollCrons.map((cron) => cron ?? "every cycle"),
    owaPollCron: config.owaPollCron,
    model: config.model,
    promptDir: config.promptDir,
    pollIntervalMs: config.pollIntervalMs,
    tracing: config.otlpEndpoint ?? "off",
  });

  let backoffMs = config.pollIntervalMs;

  for (;;) {
    const outcome = await runCycleSafely({
      // Only the mailboxes whose beat has come round — each one's own, from `GOOGLE_POLL_CRON_<n>`
      // and `OWA_POLL_CRON`, defaulting to every cycle and every half hour respectively.
      mailboxes: mailboxesDue(mailboxes, lastPolled, new Date()),
      classifier,
      db,
      queueRoot: config.queueRoot,
      maxMessagesPerCycle: config.maxMessagesPerCycle,
    });

    // The browser is borrowed, not owned — it is the owner's own Chrome — so every turn hands it
    // back. Unconditional, including after a fatal, because leaving a tab per cycle is forty-eight
    // a day and none of them can be reclaimed later.
    await releaseBrowsers();

    if ("fatal" in outcome) {
      log.error("steward.fatal", { message: outcome.fatal.message });
      // Flush before exiting: the batch processor holds spans, and the classifications leading up
      // to a fatal are the ones most worth being able to look at afterwards.
      await tracing.shutdown();
      db.close();
      process.exit(1);
    }

    // Logged either way. A paced cycle can still have done real work for the mailboxes that were
    // not paced, and a report that vanished whenever one of them was throttled would make a
    // partially-working system look like a stopped one.
    log.info("steward.cycle", { ...outcome.report });

    let waitMs = config.pollIntervalMs;
    if (outcome.report.paced) {
      // Gmail publishes no pacing header — it paces by refusing — so backing off is the only
      // signal we can act on. No cursor moved for whoever paced, so nothing is lost by waiting.
      backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
      waitMs = backoffMs;
      log.warn("steward.backoff", { waitMs });
    } else {
      backoffMs = config.pollIntervalMs;
    }

    await setTimeout(waitMs);
  }
}

await main();
