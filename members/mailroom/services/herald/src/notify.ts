import { randomUUID } from "node:crypto";
import { REST } from "@discordjs/rest";
import type { QueueBucket } from "@r2/contracts";
import { MessageFlags, Routes } from "discord-api-types/v10";
import { log } from "./log.ts";

/** The one thing `herald` does with the outside world. Slack becomes a second implementation. */
export interface Notifier {
  /** `bucket` is the pile the text came from, for a destination that can say how urgent it is. */
  send(text: string, bucket: QueueBucket): Promise<void>;
}

/** Raised when the notification could not be delivered. The entry must survive this. */
export class NotifyError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "NotifyError";
  }
}

/**
 * Discord's hard ceiling on a message.
 *
 * Exported because it is the only real bound on how much a digest can say at once, so composing
 * has to know it too. This is its one home; nothing else may restate it.
 */
export const MAX_DISCORD_CHARS = 2000;

export interface DiscordOptions {
  token: string;
  ownerId: string;
  /** Base API url. Overridden in tests to point at a local fake. */
  api?: string | undefined;
}

/**
 * DMs one person.
 *
 * `@discordjs/rest` rather than raw `fetch`: it owns Discord's rate-limit buckets and retries, and
 * a hand-rolled client is exactly where the previous project's sharpest bugs lived.
 */
export class DiscordNotifier implements Notifier {
  private readonly rest: REST;
  /** DM channels are stable per recipient, so the id is resolved once and kept. */
  private channelId: string | null = null;

  private readonly options: DiscordOptions;

  constructor(options: DiscordOptions) {
    this.options = options;
    this.rest = new REST({
      version: "10",
      ...(options.api === undefined ? {} : { api: options.api }),
    }).setToken(options.token);
  }

  private async dmChannel(): Promise<string> {
    if (this.channelId !== null) return this.channelId;
    const channel = (await this.rest.post(Routes.userChannels(), {
      body: { recipient_id: this.options.ownerId },
    })) as { id?: unknown };
    if (typeof channel.id !== "string") {
      throw new NotifyError("Discord returned no DM channel id");
    }
    this.channelId = channel.id;
    return channel.id;
  }

  async send(text: string): Promise<void> {
    try {
      const channelId = await this.dmChannel();
      await this.rest.post(Routes.channelMessages(channelId), {
        body: {
          content: text.slice(0, MAX_DISCORD_CHARS),
          // Every announcement carries a Gmail deep link, and Discord unfurls a bare link into a
          // rich embed several times taller than the line itself — for a mail client that means a
          // login page preview, saying nothing the sentence above it did not already say. The
          // link stays clickable; only the unfurl is suppressed.
          flags: MessageFlags.SuppressEmbeds,
        },
      });
    } catch (error) {
      if (error instanceof NotifyError) throw error;
      // The channel id may have gone stale; drop it so the next attempt re-resolves.
      this.channelId = null;
      throw new NotifyError(`Discord send failed: ${(error as Error).message}`, { cause: error });
    }
  }
}

export interface NtfyOptions {
  /** The server, e.g. `https://ntfy.example.ts.net:8444`. No trailing slash. */
  url: string;
  topic: string;
  /** Publishes. Write-only on `topic`, so it can say things but never read them back. */
  token: string;
  /**
   * Rides inside every notification's Acknowledge button, so it lands on every device that
   * subscribes. Kept separate from `token` so it can be revoked without silencing herald.
   */
  ackToken: string;
}

/**
 * Publishes to one ntfy topic, with an Acknowledge button that clears the notification on every
 * device at once. Swiping one away only clears that device; ntfy syncs a clear, not a swipe.
 *
 * Plain `fetch`: publishing is one POST, and there is no client library worth the name.
 */
export class NtfyNotifier implements Notifier {
  private readonly options: NtfyOptions;

  constructor(options: NtfyOptions) {
    this.options = options;
  }

  async send(text: string, bucket: QueueBucket): Promise<void> {
    const { url, topic, token, ackToken } = this.options;
    // Chosen up front so the button can name the notification it clears before it exists.
    const sequenceId = randomUUID();
    let response: Response;
    try {
      response = await fetch(`${url}/${topic}`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "X-Sequence-ID": sequenceId,
          // The owner's call: `now` cuts through, every scheduled pile arrives like any message.
          Priority: bucket === "now" ? "high" : "default",
          // Announcements are Discord markdown: bold mailbox headings and `[↗](link)`.
          Markdown: "yes",
          Actions: `http, Acknowledge, ${url}/${topic}/${sequenceId}/clear, method=PUT, headers.Authorization=Bearer ${ackToken}`,
        },
        body: text,
      });
    } catch (error) {
      throw new NotifyError(`ntfy send failed: ${(error as Error).message}`, { cause: error });
    }
    if (!response.ok) {
      throw new NotifyError(`ntfy send failed: HTTP ${String(response.status)}`);
    }
  }
}

/**
 * Discord, and a copy to a second destination while it earns its place.
 *
 * Discord stays the one that counts: its failure throws, so the entry is kept and re-sent, and read
 * state follows it alone (docs/NEXT.md K). The mirror is best effort — a failure is logged and
 * dropped, never retried, so it can neither block the queue nor re-send to Discord. Discord goes
 * first so a Discord failure does not leave the mirror holding a message that will be sent again.
 */
export class MirroredNotifier implements Notifier {
  private readonly primary: Notifier;
  private readonly mirror: Notifier;

  constructor(primary: Notifier, mirror: Notifier) {
    this.primary = primary;
    this.mirror = mirror;
  }

  async send(text: string, bucket: QueueBucket): Promise<void> {
    await this.primary.send(text, bucket);
    try {
      await this.mirror.send(text, bucket);
    } catch (error) {
      log.warn("mirror.failed", { reason: (error as Error).message });
    }
  }
}
