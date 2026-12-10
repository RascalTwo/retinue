import { auth, type gmail_v1, gmail as gmailApi } from "@googleapis/gmail";
import { gmailPermalink } from "@r2/contracts";
import PostalMime from "postal-mime";
import { type Beat, everyCycle } from "./beat.ts";

// The OAuth client comes from `@googleapis/gmail`'s own `auth` export rather than a direct
// `google-auth-library` dependency. The package pins that library to an exact version, so a
// separately installed copy is a *different* `OAuth2Client` type and nothing type-checks against it.
type OAuth2Client = InstanceType<typeof auth.OAuth2>;

/** One message, flattened to the fields a classifier and a queue entry need. */
export interface MailMessage {
  id: string;
  threadId: string;
  from: string;
  subject: string;
  /** Readable text, for the classifier. A convenience view of {@link MailMessage.raw}. */
  body: string;
  receivedAt: string;
  /**
   * The entire original message, RFC 822, base64url exactly as Gmail returned it.
   *
   * This is the lossless copy and the reason nothing downstream has to trust `steward`'s reading of
   * a message. `steward` is the only component that can reach Gmail, so anything it drops here is
   * gone for good — and the previous version dropped every `href` in the inbox by flattening HTML
   * before anyone else saw it.
   */
  raw: string;
}

export interface NewMail {
  ids: string[];
  /** The cursor to save once this batch is fully handled, or null if Gmail gave us none. */
  historyId: string | null;
  /** True when the saved cursor was dead and a bounded scan stood in for it. */
  resynced: boolean;
  /**
   * True when Gmail had more to give than the cycle limit allowed.
   *
   * On the incremental path this is harmless — the cursor is parked on the last record actually
   * consumed, so the remainder arrives next cycle. On a resync it means mail inside the window was
   * passed over for good, which is the one case that has to be said out loud rather than inferred
   * from a silent inbox.
   */
  truncated: boolean;
}

/**
 * What became of a mark-read request.
 *
 * Three outcomes rather than an exception, because two of the three are ordinary and only one of
 * them is worth stopping for:
 *
 * - `marked` — the `UNREAD` label is gone.
 * - `gone` — the message no longer exists, so no future attempt can ever succeed. The request is
 *   dropped rather than retried forever, which is precisely the loop r2-pa wedged itself in.
 * - `denied` — Gmail refused the write. Today that means the token still carries `gmail.readonly`
 *   and nothing has been re-consented; the request is kept, so the moment the scope arrives the
 *   backlog drains by itself.
 *
 * Anything else — pacing, a sick API — still throws, because those are worth backing off for.
 */
export type MarkReadOutcome = "marked" | "gone" | "denied";

/** The mailbox as `steward` needs it. A fake implementing this is all the cycle tests require. */
export interface Mailbox {
  /**
   * What to call this mailbox before anyone knows its address.
   *
   * Every alert about a mailbox wants to name it, and {@link Mailbox.source} is exactly what is
   * unavailable when the mailbox is broken enough to be worth alerting about. This is the standby:
   * fixed at construction, never resolved, never a network call.
   *
   * It replaces naming a mailbox by its index in the array, which stopped being stable the moment
   * sources gained their own poll intervals — a cycle now sees only the mailboxes that are due, so
   * an outage opened under "slot 3" could be closed under "slot 2" and the row would outlive the
   * problem, silently suppressing the next alert for that mailbox.
   */
  readonly label: string;
  /**
   * When this mailbox may take its next turn. See {@link Beat}.
   *
   * How a mailbox is reached sets the floor — a browser cannot be driven at Gmail's rate, being
   * both wasteful and conspicuous — but above that floor it is the owner's call, and the calls
   * differ per mailbox: the work inbox is worth a minute and the one that gets a newsletter a week
   * is not. So the beat is carried by the mailbox rather than read from configuration by the cycle,
   * and *which* beat is configuration. The cycle only asks whether it is due.
   */
  readonly beat: Beat;
  /**
   * The link a human presses to open this message where it actually lives.
   *
   * On the interface because only the source can build it: Gmail's is derivable from an address and
   * an id, Outlook's needs a mailbox URL that never leaves `steward`. Deriving it downstream is what
   * gave a corporate-tenant message a `mail.google.com` link.
   *
   * Takes the source rather than reading a resolved field, so it cannot quietly produce a link with
   * a blank account in it when called before {@link Mailbox.source} has ever succeeded.
   */
  permalink(source: string, id: string): string;
  /**
   * Which mailbox this is — the account's own address, as the credential reports it.
   *
   * Asked rather than configured, so it cannot disagree with what the token actually opens. Asked
   * *lazily* rather than at startup, because resolving it is a network call: deciding a mailbox is
   * dead the moment Google fails to answer would let a thirty-second blip at boot silence every
   * mailbox at once. A mailbox is only dead when Gmail actively refuses it.
   */
  source(): Promise<string>;
  listNew(cursor: string | null, limit: number): Promise<NewMail>;
  /** Returns null when the message is gone — and only when it is gone. */
  fetch(id: string): Promise<MailMessage | null>;
  /**
   * Removes the `UNREAD` label. The only write this system makes to the mailbox, anywhere.
   *
   * Read state follows *delivery*: this is reached only after `herald` has actually announced the
   * message, which is why a wrong verdict cannot mark unseen mail as read — `never` is never
   * queued, so it is never announced, so it never gets here.
   */
  markRead(id: string): Promise<MarkReadOutcome>;
}

/**
 * How a Gmail error should be treated. The distinctions here are the ones that cost r2-pa days.
 *
 * The dangerous confusion is between "this one message is gone" and "the API is unwell." Skipping
 * a 404 is correct and necessary; skipping a 429 or a 500 advances the cursor past real mail that
 * was never read.
 */
export type GmailFault =
  | { kind: "gone" }
  | { kind: "cursor-expired" }
  | { kind: "paced"; status: number; reason: string }
  | { kind: "unwell"; status: number; reason: string }
  | { kind: "fatal"; status: number; reason: string };

/** 403 reasons that mean "slow down". Gmail publishes no pacing header; it paces by refusing. */
const RATE_LIMIT_REASONS = new Set([
  "rateLimitExceeded",
  "userRateLimitExceeded",
  "dailyLimitExceeded",
  "quotaExceeded",
]);

interface GoogleErrorShape {
  code?: number;
  status?: number;
  errors?: { reason?: string }[];
  response?: { status?: number; data?: { error?: { errors?: { reason?: string }[] } } };
  message?: string;
}

export function classifyFault(error: unknown): GmailFault {
  const e = error as GoogleErrorShape;
  const status = e.code ?? e.status ?? e.response?.status ?? 0;
  const reason =
    e.errors?.[0]?.reason ?? e.response?.data?.error?.errors?.[0]?.reason ?? e.message ?? "unknown";

  if (status === 404) return { kind: "gone" };
  if (status === 429) return { kind: "paced", status, reason };
  // A 403 is only a pacing signal when it says so. A 403 for any other reason — revoked scope,
  // disabled API, insufficient permission — is a real failure and must not be retried as if it
  // were backpressure.
  if (status === 403) {
    return RATE_LIMIT_REASONS.has(reason)
      ? { kind: "paced", status, reason }
      : { kind: "fatal", status, reason };
  }
  if (status >= 500) return { kind: "unwell", status, reason };
  return { kind: "fatal", status, reason };
}

/** Thrown for everything the caller must not treat as "skip this one message". */
export class GmailError extends Error {
  readonly fault: GmailFault;

  constructor(fault: GmailFault) {
    super(`gmail ${fault.kind} (${"status" in fault ? String(fault.status) : "-"})`);
    this.fault = fault;
    this.name = "GmailError";
  }
}

/**
 * Labels that mean "the owner wrote this", which is never news to the owner.
 *
 * `history.list` takes a `labelId` and `INBOX` looks like it should be enough. It is not. Gmail
 * reports a draft living inside an inbox *thread* as a `messageAdded` under `labelId: INBOX`, even
 * though the message itself carries only `["DRAFT"]` and has no `INBOX` label at all — measured
 * against the live mailbox, where 42 of the 85 records the filter returned over two days were
 * exactly that.
 *
 * It matters far more than a stray record, because **Gmail mints a new message id on every draft
 * autosave**. One reply typed over ten minutes arrives as a dozen distinct "new messages", each
 * classified, queued and announced, and the older ids 404 by the time anyone looks. Seventeen of
 * them reached Discord on 2026-08-20 as the same half-written reply announced over and over.
 *
 * `SENT` is here for the plainer reason: mail already sent is not mail to be told about.
 *
 * Only the history path needs this. {@link GmailMailbox.resync} asks with `in:inbox`, which is
 * message-level and already excludes both — checked against the live mailbox rather than assumed,
 * because assuming it of `labelId` is what caused this.
 */
const OWN_HAND = new Set(["DRAFT", "SENT"]);

/** "Dana Whitfield <dana@example.com>" — the display name matters to a human and to the model. */
function formatSender(
  from: { name?: string | undefined; address?: string | undefined } | null,
): string {
  const address = from?.address ?? "";
  const name = from?.name ?? "";
  if (address === "") return "(unknown sender)";
  return name === "" ? address : `${name} <${address}>`;
}

/**
 * Strips HTML down to something a model can read, used only when there is no plain-text part.
 *
 * Shared with the browser source, which has no plain-text part *ever* — a rendered message is all it
 * can see. Dropping `<style>` and `<script>` bodies before the tags is the part that matters and the
 * part a one-line tag strip misses: Outlook inlines a stylesheet into every message, so without this
 * the classifier reads several hundred characters of CSS before reaching a word of the email.
 */
export function htmlToText(html: string): string {
  return html
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Always `me` — "whoever this token belongs to".
 *
 * There used to be a `GMAIL_USER` for this. One configured address is wrong the moment there are
 * two mailboxes, and it was only ever a second name for something the credential already knows.
 */
const ME = "me";

export interface GmailOptions {
  resyncDays: number;
  /** Points the client at a local fake in tests. Undefined uses the real Gmail endpoint. */
  rootUrl?: string | undefined;
  auth?: OAuth2Client | string | undefined;
  /** See {@link Mailbox.label} — the token slot, which is all config knows about a mailbox. */
  label: string;
  /** See {@link Mailbox.beat}. Every cycle unless the owner has said otherwise for this slot. */
  beat?: Beat | undefined;
}

/**
 * Read-only Gmail access. This is the only component in the system that holds Gmail credentials,
 * which is the property the two-service split exists to protect.
 */
export class GmailMailbox implements Mailbox {
  private readonly api: gmail_v1.Gmail;
  /** Resolved once and kept — an address does not change under a token. */
  private resolved: string | null = null;
  readonly label: string;
  /**
   * Every cycle unless configured otherwise. An API call at a minute's interval is what this
   * service was built around, and it stays the default: a mailbox says nothing about its rate until
   * someone decides that one is quiet enough to read less often.
   */
  readonly beat: Beat;

  permalink(source: string, id: string): string {
    return gmailPermalink(id, source);
  }

  private readonly options: GmailOptions;

  constructor(options: GmailOptions) {
    this.options = options;
    this.label = options.label;
    this.beat = options.beat ?? everyCycle;
    this.api = gmailApi({
      version: "v1",
      ...(options.auth === undefined ? {} : { auth: options.auth }),
      ...(options.rootUrl === undefined ? {} : { rootUrl: options.rootUrl }),
    });
  }

  /**
   * The address this token opens, from Gmail rather than from configuration.
   *
   * `getProfile` is the same call {@link GmailMailbox.resync} already makes for a history id, so
   * this costs nothing new. Failures throw as {@link GmailError} like any other Gmail call, which
   * is what lets the caller tell "Google did not answer" (retry next cycle) from "Google refused
   * this token" (the mailbox is dead until someone re-consents).
   */
  async source(): Promise<string> {
    if (this.resolved !== null) return this.resolved;
    let address: string | null | undefined;
    try {
      address = (await this.api.users.getProfile({ userId: ME })).data.emailAddress;
    } catch (error) {
      throw new GmailError(classifyFault(error));
    }
    if (address === null || address === undefined || address === "") {
      // Every id in the database keys on this. A blank one would silently merge two mailboxes into
      // one row-space, which is the failure the compound key exists to prevent.
      throw new Error("Gmail returned a profile with no email address");
    }
    this.resolved = address;
    return address;
  }

  async listNew(cursor: string | null, limit: number): Promise<NewMail> {
    if (cursor !== null) {
      try {
        return await this.listSinceCursor(cursor, limit);
      } catch (error) {
        const fault = classifyFault(error);
        // A `historyId` older than 7 days 404s. A service that has been off for a week always
        // lands here, so this is an expected path, not an error path.
        if (fault.kind === "gone") return { ...(await this.resync(limit)), resynced: true };
        throw new GmailError(fault);
      }
    }
    return { ...(await this.resync(limit)), resynced: false };
  }

  /**
   * Walks history forward from the saved cursor, stopping at the cycle limit.
   *
   * When it stops early the cursor is parked on the last history record it actually finished,
   * never on the head — otherwise a busy inbox would advance the cursor past mail the cycle had no
   * room to read, and a backlog would be skipped rather than worked through a batch at a time.
   */
  private async listSinceCursor(cursor: string, limit: number): Promise<NewMail> {
    const ids: string[] = [];
    let pageToken: string | undefined;
    let latest: string | null = null;
    /** The last record fully consumed, used as the cursor when we stop short. */
    let consumedThrough: string | null = null;
    let truncated = false;

    outer: do {
      const res: { data: gmail_v1.Schema$ListHistoryResponse } = await this.api.users.history.list({
        userId: ME,
        startHistoryId: cursor,
        historyTypes: ["messageAdded"],
        labelId: "INBOX",
        ...(pageToken === undefined ? {} : { pageToken }),
      });

      latest = res.data.historyId ?? latest;
      for (const record of res.data.history ?? []) {
        for (const added of record.messagesAdded ?? []) {
          const id = added.message?.id;
          // The history record carries the message's own labels, which is the only place the
          // owner's drafts can be told apart from mail that arrived — see {@link OWN_HAND}. A
          // record with no labels at all is treated as arriving: announcing something twice is a
          // nuisance, and silently dropping mail is the failure this service exists to prevent.
          if ((added.message?.labelIds ?? []).some((label) => OWN_HAND.has(label))) continue;
          if (typeof id === "string" && !ids.includes(id)) ids.push(id);
        }
        consumedThrough = record.id ?? consumedThrough;
        if (ids.length >= limit) {
          truncated = true;
          break outer;
        }
      }
      pageToken = res.data.nextPageToken ?? undefined;
    } while (pageToken !== undefined);

    return {
      ids: ids.slice(0, limit),
      historyId: truncated ? consumedThrough : latest,
      resynced: false,
      truncated,
    };
  }

  /**
   * The bounded scan that stands in for a dead cursor.
   *
   * The new cursor is read *before* the listing, so anything that arrives mid-scan is re-read next
   * cycle rather than skipped. A duplicate is caught by the dedup table; a gap is not caught by
   * anything.
   */
  private async resync(
    limit: number,
  ): Promise<{ ids: string[]; historyId: string | null; truncated: boolean }> {
    let historyId: string | null = null;
    try {
      const profile = await this.api.users.getProfile({ userId: ME });
      historyId = profile.data.historyId ?? null;
    } catch (error) {
      throw new GmailError(classifyFault(error));
    }

    try {
      const res = await this.api.users.messages.list({
        userId: ME,
        q: `in:inbox newer_than:${String(this.options.resyncDays)}d`,
        maxResults: limit,
      });
      const ids = (res.data.messages ?? [])
        .map((m) => m.id)
        .filter((id): id is string => typeof id === "string");
      // Gmail hands back the newest first, so a second page means older mail inside the window is
      // being passed over permanently — the cursor is about to jump to the head regardless.
      return { ids, historyId, truncated: res.data.nextPageToken != null };
    } catch (error) {
      throw new GmailError(classifyFault(error));
    }
  }

  async fetch(id: string): Promise<MailMessage | null> {
    let message: gmail_v1.Schema$Message;
    try {
      // `raw` rather than `full`: it is the whole original message, so nothing is lost on the way
      // into the queue and no downstream service has to re-ask Gmail for what was thrown away.
      const res = await this.api.users.messages.get({
        userId: ME,
        id,
        format: "raw",
      });
      message = res.data;
    } catch (error) {
      const fault = classifyFault(error);
      // Skip a 404 — the message was deleted between listing and fetching, and retrying it forever
      // is what wedged r2-pa's poll loop for three days. Skip *only* a 404.
      if (fault.kind === "gone") return null;
      throw new GmailError(fault);
    }

    const raw = message.raw ?? "";
    // A real MIME parser rather than a hand-rolled one: the previous project's sharpest bugs lived
    // in exactly this code, and multipart email has more edge cases than it looks.
    const parsed = await PostalMime.parse(Buffer.from(raw, "base64url"));

    const internal = message.internalDate;
    const text = parsed.text?.trim();
    return {
      id: message.id ?? id,
      threadId: message.threadId ?? id,
      from: formatSender(parsed.from ?? null),
      subject: parsed.subject ?? "",
      body:
        text !== undefined && text !== ""
          ? text
          : htmlToText(parsed.html ?? "") || (message.snippet ?? ""),
      receivedAt: new Date(
        typeof internal === "string" ? Number(internal) : Date.now(),
      ).toISOString(),
      raw,
    };
  }

  /**
   * The one write. `modify` with `removeLabelIds` rather than anything wholesale — it touches the
   * single label named and leaves every other label, and the message itself, alone.
   */
  async markRead(id: string): Promise<MarkReadOutcome> {
    try {
      await this.api.users.messages.modify({
        userId: ME,
        id,
        requestBody: { removeLabelIds: ["UNREAD"] },
      });
      return "marked";
    } catch (error) {
      const fault = classifyFault(error);
      if (fault.kind === "gone") return "gone";
      // A 403 that is not Gmail pacing us is Gmail refusing the write — a missing `gmail.modify`
      // scope, most likely, since that is the state this shipped in. It must not be fatal: exiting
      // here would put `launchd` into a restart loop that stops mail being *classified* over a
      // failure to mark something read, which trades the whole system for its last inch.
      if (fault.kind === "fatal" && fault.status === 403) return "denied";
      throw new GmailError(fault);
    }
  }
}

/** Builds the OAuth client from environment. Only called when talking to the real Gmail. */
/**
 * One OAuth client per refresh token, sharing the one app's id and secret.
 *
 * Every mailbox is consented through the same OAuth app, so only the token differs — which is why
 * config names tokens and nothing else. The address each one opens is asked for, not declared; see
 * {@link Mailbox.source}.
 */
export function authsFromEnv(refreshTokens: readonly string[]): OAuth2Client[] {
  // No tokens is no Gmail mailboxes, which stopped being an error the moment a mailbox could be
  // something other than Gmail. It used to throw, and that made a steward configured with only an
  // Outlook mailbox refuse to start at all — found by running exactly that. Whether the service has
  // *any* source is main's question to ask, because only main can see both kinds.
  if (refreshTokens.length === 0) return [];
  const clientId = process.env.GOOGLE_CLIENT_ID;
  const clientSecret = process.env.GOOGLE_CLIENT_SECRET;
  if (
    clientId === undefined ||
    clientSecret === undefined ||
    clientId === "" ||
    clientSecret === ""
  ) {
    throw new Error(
      "Missing Gmail credentials. Set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and at least one " +
        "GOOGLE_REFRESH_TOKEN_<n>. The OAuth consent screen must be 'In production' — an app left " +
        "in 'Testing' issues refresh tokens that expire every 7 days.",
    );
  }
  return refreshTokens.map((refreshToken) => {
    const client = new auth.OAuth2({ clientId, clientSecret });
    client.setCredentials({ refresh_token: refreshToken });
    return client;
  });
}
