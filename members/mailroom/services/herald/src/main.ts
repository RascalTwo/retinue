import { mkdirSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { setTimeout } from "node:timers/promises";
import { ensureSpool } from "@r2/contracts/spool";
import { noopTracing, startTracing } from "@r2/observability";
import { OllamaComposer } from "./compose.ts";
import { loadConfig } from "./config.ts";
import { runCycleSafely } from "./cycle.ts";
import { HeraldDb } from "./db.ts";
import { log } from "./log.ts";
import { DiscordNotifier, MirroredNotifier, NtfyNotifier } from "./notify.ts";

const MAX_BACKOFF_MS = 15 * 60_000;

/** Where `newsyslog` looks to find this process. See `deployment/newsyslog/`. */
const PID_FILE = process.env.PID_FILE ?? "data/herald.pid";

/**
 * Publishes this process's pid, so its log can be rotated. The reasoning is the same as
 * `steward`'s, and is written out in full there: `launchd` holds the log's descriptor, a descriptor
 * follows the inode, so a rotation has to end the process rather than move the file.
 */
function claimPidFile(path: string): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${String(process.pid)}\n`);

  process.on("exit", () => {
    try {
      unlinkSync(path);
      // A stale pid file outlives the process, pids get reused, and `newsyslog` runs as root.
    } catch {
      // Already gone.
    }
  });

  process.on("SIGTERM", () => {
    process.exit(0);
  });
}

async function main(): Promise<void> {
  const config = loadConfig();
  claimPidFile(PID_FILE);
  await ensureSpool(config.queueRoot);

  const db = new HeraldDb(config.databasePath);
  const tracing =
    config.otlpEndpoint === undefined
      ? noopTracing()
      : startTracing({
          serviceName: "herald",
          endpoint: config.otlpEndpoint,
          projectName: config.traceProject,
        });
  const composer = new OllamaComposer({
    host: config.ollamaHost,
    model: config.model,
    tracer: tracing.tracer,
  });
  const discord = new DiscordNotifier({
    token: config.discordToken,
    ownerId: config.discordOwnerId,
    api: config.discordApi,
  });
  const notifier =
    config.ntfy === undefined
      ? discord
      : new MirroredNotifier(discord, new NtfyNotifier(config.ntfy));

  log.info("herald.start", {
    queueRoot: config.queueRoot,
    database: config.databasePath,
    model: config.model,
    pollIntervalMs: config.pollIntervalMs,
    day: process.env.DIGEST_DAY_AT ?? "08:00, 17:00",
    week: process.env.DIGEST_WEEK_AT ?? "Mon 08:00, Fri 17:00",
    tracing: config.otlpEndpoint ?? "off",
    ntfy: config.ntfy === undefined ? "off" : `${config.ntfy.url}/${config.ntfy.topic}`,
  });

  let backoffMs = config.pollIntervalMs;

  for (;;) {
    const outcome = await runCycleSafely({
      composer,
      notifier,
      db,
      queueRoot: config.queueRoot,
      sourceLabels: config.sourceLabels,
      plans: config.plans,
    });

    if ("fatal" in outcome) {
      log.error("herald.fatal", { message: outcome.fatal.message });
      // Flush before exiting; a batch processor otherwise drops whatever it was still holding.
      await tracing.shutdown();
      db.close();
      process.exit(1);
    }

    let waitMs = config.pollIntervalMs;
    if ("backOff" in outcome) {
      backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
      waitMs = backoffMs;
      log.warn("herald.backoff", { waitMs });
    } else {
      backoffMs = config.pollIntervalMs;
      // `messages` and `deferred` too, not just `sent` — a digest that said "nothing in the day
      // pile" sent no entries, and a cycle the model could not compose sent nothing at all. Both
      // are things that happened, and a log that only records deliveries cannot show either.
      const { sent, messages, deferred, rejectedWaiting } = outcome.report;
      if (sent > 0 || messages > 0 || deferred > 0 || rejectedWaiting > 0) {
        log.info("herald.cycle", { ...outcome.report });
      }
    }

    await setTimeout(waitMs);
  }
}

await main();
