import type { QueueBucket } from "@r2/contracts";
import type { SourceLabels } from "./compose.ts";
import type { BucketPlan, WhenEmpty } from "./cycle.ts";
import type { NtfyOptions } from "./notify.ts";
import { parseSchedules } from "./schedule.ts";

/**
 * `herald` holds no Gmail credentials and never opens `steward.sqlite`. Everything it needs
 * arrives through the queue, which is what lets it be built and tested against hand-written JSON.
 */
export interface HeraldConfig {
  queueRoot: string;
  databasePath: string;
  ollamaHost: string;
  model: string;
  /**
   * How often the queue is checked. Every bucket is looked at on this beat; `now` drains whenever
   * it finds anything, the others only when one of their delivery times has passed.
   */
  pollIntervalMs: number;
  /** When each pile is delivered, and whether an empty pile is worth saying so about. */
  plans: Record<QueueBucket, BucketPlan>;
  discordToken: string;
  /** The owner's Discord user id. The bot DMs this one person and nobody else. */
  discordOwnerId: string;
  /**
   * What to call each mailbox out loud — `{"you@work.example": "work"}`. Display only.
   *
   * There used to be a `GMAIL_WEB_ACCOUNT` here naming the one account deep links opened in. It is
   * gone: every entry now carries the mailbox it came from, resolved from that mailbox's own token,
   * so a link cannot be built for the wrong account. A nickname is all that is left to configure,
   * and an unnamed mailbox simply shows its address.
   */
  sourceLabels: SourceLabels;
  /** Points the Discord client at a local fake in tests. */
  discordApi: string | undefined;
  /** A second destination every announcement is copied to. Undefined means Discord alone. */
  ntfy: NtfyOptions | undefined;
  /**
   * Phoenix's OTLP collector. Undefined means wordings are not traced anywhere.
   *
   * Optional for the same reason it is optional in `steward`: the review surface has its own
   * uptime, and losing it must not stop mail being announced.
   */
  otlpEndpoint: string | undefined;
  /** The Phoenix project traces land in. One per service — see `steward`'s config for why. */
  traceProject: string;
}

function number(name: string, fallback: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw === "") return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value)) throw new Error(`${name} must be a number, got ${raw}`);
  return value;
}

function required(name: string): string {
  const value = process.env[name];
  if (value === undefined || value === "") {
    throw new Error(`Missing ${name}. herald needs a Discord bot token and the owner's user id.`);
  }
  return value;
}

/**
 * An empty variable means absent, not present-and-blank.
 *
 * `PHOENIX_OTLP_ENDPOINT=` in a `.env` is how anyone would read "turn tracing off", and it is what
 * `.env.example` describes — but an empty string is not `undefined`, so it used to reach the OTLP
 * exporter and kill the service at boot with a URL parse error. The rest of this file has always
 * treated `""` as absent; this makes tracing agree.
 */
function optional(name: string): string | undefined {
  const value = process.env[name];
  return value === undefined || value === "" ? undefined : value;
}

/**
 * `NTFY_URL` switches the copy on; once it is set, a missing token is a mistake worth stopping for
 * rather than a mirror that quietly 403s on every send.
 */
function ntfy(): NtfyOptions | undefined {
  const url = optional("NTFY_URL");
  if (url === undefined) return undefined;
  const token = optional("NTFY_TOKEN");
  const ackToken = optional("NTFY_ACK_TOKEN");
  if (token === undefined || ackToken === undefined) {
    throw new Error("NTFY_URL is set, so herald needs NTFY_TOKEN and NTFY_ACK_TOKEN too.");
  }
  return {
    url: url.replace(/\/+$/, ""),
    topic: process.env.NTFY_TOPIC ?? "herald",
    token,
    ackToken,
  };
}

function whenEmpty(name: string): WhenEmpty {
  const value = process.env[name] ?? "quiet";
  if (value !== "quiet" && value !== "say") {
    throw new Error(`${name} must be "quiet" or "say", got ${value}`);
  }
  return value;
}

/**
 * `now` is given no schedules at all, which is what makes it drain on every poll. It is not a
 * special case in the cycle — it is the same drain with an empty timetable.
 */
function plans(): Record<QueueBucket, BucketPlan> {
  return {
    now: { schedules: [], whenEmpty: "quiet" },
    day: {
      schedules: parseSchedules(process.env.DIGEST_DAY_AT ?? "08:00, 17:00"),
      whenEmpty: whenEmpty("DIGEST_DAY_WHEN_EMPTY"),
    },
    week: {
      schedules: parseSchedules(process.env.DIGEST_WEEK_AT ?? "Mon 08:00, Fri 17:00"),
      whenEmpty: whenEmpty("DIGEST_WEEK_WHEN_EMPTY"),
    },
  };
}

/**
 * `SOURCE_LABELS=you@work.example=work, you@personal.example=personal`.
 *
 * Addresses are values here, never variable names, so nothing has to be mangled to fit an
 * environment. Unparseable pairs are skipped rather than fatal: a nickname is cosmetic, and a typo
 * in one must not stop mail being announced. The mailbox then shows its address, which is the
 * truth anyway.
 */
export function sourceLabels(raw: string | undefined): SourceLabels {
  if (raw === undefined || raw.trim() === "") return {};
  return Object.fromEntries(
    raw
      .split(",")
      .map((pair) => pair.split("=").map((part) => part.trim()))
      .filter(
        ([source, label]) =>
          source !== undefined && source !== "" && label !== undefined && label !== "",
      ),
  ) as SourceLabels;
}

export function loadConfig(): HeraldConfig {
  return {
    queueRoot: process.env.QUEUE_ROOT ?? "queue",
    databasePath: process.env.HERALD_DB ?? "data/herald.sqlite",
    ollamaHost: process.env.OLLAMA_HOST ?? "http://127.0.0.1:11434",
    model: process.env.COMPOSER_MODEL ?? "gemma4:12b",
    pollIntervalMs: number("HERALD_POLL_INTERVAL_MS", 60_000),
    plans: plans(),
    discordToken: required("DISCORD_BOT_TOKEN"),
    discordOwnerId: required("DISCORD_OWNER_ID"),
    sourceLabels: sourceLabels(process.env.SOURCE_LABELS),
    discordApi: optional("DISCORD_API"),
    ntfy: ntfy(),
    otlpEndpoint: optional("PHOENIX_OTLP_ENDPOINT"),
    traceProject: process.env.PHOENIX_PROJECT ?? "herald",
  };
}
