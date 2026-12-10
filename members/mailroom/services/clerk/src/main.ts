import { hostname } from "node:os";
import { join } from "node:path";
import { ensureSpool } from "@r2/contracts/spool";
import { noopTracing, startTracing } from "@r2/observability";
import { ClerkDb } from "./db.ts";
import { Extractor } from "./extract.ts";
import { log } from "./log.ts";
import { acquireLock, rerun, runOnce } from "./run.ts";

/**
 * One tick, then exit; or, given `--rerun <record>`, extract and post that one steno record again.
 * launchd's `StartInterval` is the loop; a lock keeps an 11-minute run from overlapping the next
 * tick, and a rerun from overlapping either. A script rather than a service: nothing else non-mail is planned, and
 * promoting this to a long-running process is cheap if a second watcher ever arrives.
 */

/** Blank reads as absent, as in the other services' config: `X=` in `.env` means "off". */
function env(name: string): string | undefined {
  const value = process.env[name]?.trim();
  return value === undefined || value === "" ? undefined : value;
}

// steno keys records by this: Python's `platform.node().split(".")[0].lower()`.
const machine = env("STENO_MACHINE") ?? hostname().split(".")[0]?.toLowerCase() ?? "unknown";

const flag = process.argv.indexOf("--rerun");
const rerunPath = flag === -1 ? null : process.argv[flag + 1];
if (rerunPath === undefined) {
  console.error(
    'usage: node --env-file=.env services/clerk/src/main.ts [--rerun "<steno record path>"]',
  );
  process.exit(2);
}

const release = acquireLock(env("CLERK_LOCK") ?? "data/clerk.lock");
if (release === null) {
  // A rerun asked for by hand says why it did nothing; launchd's tick just steps aside.
  if (rerunPath !== null) console.error("clerk is mid-run; try again when it finishes");
  log.info("clerk.locked");
  process.exit(rerunPath === null ? 0 : 1);
}

const tracing =
  env("PHOENIX_OTLP_ENDPOINT") === undefined
    ? noopTracing()
    : startTracing({
        serviceName: "clerk",
        endpoint: env("PHOENIX_OTLP_ENDPOINT") ?? "",
        projectName: env("PHOENIX_PROJECT") ?? "clerk",
      });
const db = new ClerkDb(env("CLERK_DB") ?? "data/clerk.sqlite");
const queueRoot = env("QUEUE_ROOT") ?? "queue";

try {
  await ensureSpool(queueRoot);
  const deps = {
    recordsRoot:
      env("STENO_RECORDS") ??
      join(env("STENO_DATA") ?? join(process.env.HOME ?? "", "steno-data"), "records", machine),
    machine,
    queueRoot,
    rawRoot: env("CLERK_RAW") ?? "data/clerk",
    db,
    extractor: new Extractor({
      host: env("OLLAMA_HOST") ?? "http://127.0.0.1:11434",
      // Whichever the 2026-10-11 re-measure found best; see docs/NEXT.md §S.
      model: env("CLERK_MODEL") ?? "gemma4:12b",
      tracer: tracing.tracer,
    }),
    tracer: tracing.tracer,
  };
  if (rerunPath !== null) {
    const ok = await rerun(deps, rerunPath);
    log.info("clerk.rerun", { path: rerunPath, ok });
    process.exitCode = ok ? 0 : 1;
  } else {
    const report = await runOnce(deps);
    if (report.seeded + report.extracted + report.failed > 0) log.info("clerk.tick", { ...report });
  }
} finally {
  await tracing.shutdown();
  db.close();
  release();
}
