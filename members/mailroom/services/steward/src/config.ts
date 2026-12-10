/**
 * Everything the service needs, all of it overridable by environment.
 *
 * There is no `--replay` flag anywhere in this codebase. Replaying old mail is done by deleting
 * rows from `decisions` and pointing `QUEUE_ROOT` and `STEWARD_DB` at a scratch workspace — same
 * binary, same code path, different directory. A replay branch would be a second path to test and
 * a second path to drift.
 */
export interface StewardConfig {
  queueRoot: string;
  databasePath: string;
  /**
   * One refresh token per mailbox, in `GOOGLE_REFRESH_TOKEN_<n>` order.
   *
   * Tokens are the *only* thing config says about a mailbox. Its address is asked of Gmail, so
   * nothing here can name a mailbox the token does not actually open — the mistake the deleted
   * `GMAIL_WEB_ACCOUNT` made possible, and which `.env.example` used to warn about instead of
   * preventing.
   */
  refreshTokens: string[];
  /**
   * When each Gmail mailbox may take a turn, as a cron expression — `GOOGLE_POLL_CRON_<n>`, read
   * from the same slot `<n>` as the token it belongs to. Undefined is every cycle, which is the
   * default and what a mailbox worth watching by the minute wants.
   *
   * Same length and order as {@link StewardConfig.refreshTokens}, built from it so the two cannot
   * drift. This is the one thing besides a token that config now says about a Gmail mailbox, and it
   * is still not a name: a rate is a decision about a slot, not a claim about which account the
   * slot opens. The address is asked of Gmail, as it always was.
   */
  gmailPollCrons: (string | undefined)[];
  /**
   * One Outlook Web App mailbox per URL, in `OWA_URL_<n>` order.
   *
   * Discovered by prefix exactly as the refresh tokens are, and says as little about the mailbox:
   * the address is read off the folder tree in the browser, never configured. What opens it is the
   * session already signed in to Chrome, so there is no credential here to name.
   */
  owaUrls: string[];
  /**
   * When a browser source may be polled, as a cron expression. Every half hour by default.
   *
   * A browser driven at Gmail's sixty seconds is both wasteful and conspicuous — it is a visible tab
   * opening in front of whoever is using the machine. It is also a coverage decision, not only a
   * politeness one: OWA can only see unread mail, so anything read by hand inside the window is
   * never classified at all.
   *
   * One expression for every browser mailbox rather than one each, because the constraint being
   * expressed is the browser's and there is one browser.
   */
  owaPollCron: string;
  /**
   * Where classifier prompts live: `<type>.md` is the default and `<source>.md` overrides it
   * whole. Re-read per classification, so editing one lands on the next message rather than on the
   * next restart.
   */
  promptDir: string;
  ollamaHost: string;
  model: string;
  pollIntervalMs: number;
  /** Ceiling on messages examined in one cycle, so a resync cannot run unbounded. */
  maxMessagesPerCycle: number;
  /**
   * How far back a full resync reaches when the history cursor is dead. Gmail 404s `historyId`s
   * older than 7 days, so a service that has been off for a week has no usable cursor and must
   * fall back to a bounded scan.
   */
  resyncDays: number;
  /** Where the Gmail API is rooted. Overridden in tests to point at a local fake. */
  gmailRootUrl: string | undefined;
  /**
   * Phoenix's OTLP collector. Undefined means classifications are not traced anywhere.
   *
   * Optional on purpose: the review surface is a separate container with its own uptime, and it
   * going down must not stop mail being announced. Nothing here is the operational record.
   */
  otlpEndpoint: string | undefined;
  /**
   * The Phoenix project traces land in.
   *
   * One project per service, because annotation configs attach to a project and nothing finer:
   * a single project offers `wording` on every classification and `correct bucket` on every
   * composition, which is a control that is always wrong half the time. Correlating the two is
   * still possible — both services put `mail.gmail_id` on their spans.
   */
  traceProject: string;
}

function number(name: string, fallback: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw === "") return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value)) throw new Error(`${name} must be a number, got ${raw}`);
  return value;
}

/**
 * An empty variable means absent, not present-and-blank.
 *
 * `PHOENIX_OTLP_ENDPOINT=` in a `.env` is how anyone would read "turn tracing off", and it is what
 * `.env.example` describes — but an empty string is not `undefined`, so it used to reach the OTLP
 * exporter and kill the service at boot with a URL parse error. `number` above has always treated
 * `""` as absent; this makes the rest agree.
 */
function optional(name: string): string | undefined {
  const value = process.env[name];
  return value === undefined || value === "" ? undefined : value;
}

/**
 * Every `<prefix>_<n>`, in numeric order, each still carrying the slot it was found in.
 *
 * Discovered rather than listed, so adding a mailbox is one line in `.env` and nothing else. The
 * number is a slot, not a name — a mailbox's name is its address, and that is asked of the mailbox
 * itself. Both kinds of source are configured this way, which is the whole of what config knows
 * about either: a Gmail token, or an Outlook URL.
 *
 * The slot comes back out rather than being dropped because a second setting can now hang off it:
 * `GOOGLE_POLL_CRON_3` belongs to `GOOGLE_REFRESH_TOKEN_3` whether or not slots 1 and 2 exist, and
 * pairing them by position in the compacted list would quietly hand a mailbox someone else's rate.
 */
function numbered(prefix: string): { slot: number; value: string }[] {
  const pattern = new RegExp(`^${prefix}_(\\d+)$`);
  return Object.entries(process.env)
    .flatMap(([key, value]) => {
      const slot = pattern.exec(key)?.[1];
      return slot === undefined || value === undefined || value === ""
        ? []
        : [{ slot: Number(slot), value }];
    })
    .sort((a, b) => a.slot - b.slot);
}

export function loadConfig(): StewardConfig {
  const gmailSlots = numbered("GOOGLE_REFRESH_TOKEN");
  return {
    queueRoot: process.env.QUEUE_ROOT ?? "queue",
    databasePath: process.env.STEWARD_DB ?? "data/steward.sqlite",
    refreshTokens: gmailSlots.map((entry) => entry.value),
    gmailPollCrons: gmailSlots.map((entry) => optional(`GOOGLE_POLL_CRON_${String(entry.slot)}`)),
    owaUrls: numbered("OWA_URL").map((entry) => entry.value),
    owaPollCron: optional("OWA_POLL_CRON") ?? "*/30 * * * *",
    promptDir: process.env.PROMPT_DIR ?? "services/steward/prompts",
    ollamaHost: process.env.OLLAMA_HOST ?? "http://127.0.0.1:11434",
    model: process.env.CLASSIFIER_MODEL ?? "gemma4:12b",
    pollIntervalMs: number("POLL_INTERVAL_MS", 60_000),
    maxMessagesPerCycle: number("MAX_MESSAGES_PER_CYCLE", 50),
    // 1, not 7. A truncated resync is the one lossy path here, and 7 days of a real inbox does not
    // fit one cycle's message cap — so the safe default is the small window, and widening it is a
    // decision someone makes after measuring rather than one they inherit.
    resyncDays: number("RESYNC_DAYS", 1),
    gmailRootUrl: optional("GMAIL_ROOT_URL"),
    otlpEndpoint: optional("PHOENIX_OTLP_ENDPOINT"),
    traceProject: process.env.PHOENIX_PROJECT ?? "steward",
  };
}
