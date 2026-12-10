import type { Beat } from "./beat.ts";
import {
  htmlToText,
  type Mailbox,
  type MailMessage,
  type MarkReadOutcome,
  type NewMail,
} from "./gmail.ts";
import { log } from "./log.ts";
import { type McpClient, McpError } from "./mcp.ts";

/**
 * Outlook Web App, driven through a browser that is already signed in.
 *
 * This is the second {@link Mailbox}, and it exists because the mailbox it opens has no API we are
 * allowed to use. The tenant will not grant an app registration, and Exchange Online retired Basic auth,
 * so IMAP and EWS are shut too. What is left is the session in the owner's own browser.
 *
 * **Why the DOM rather than OWA's own JSON endpoints.** OWA authenticates to `service.svc` with a
 * bearer token, not cookies — so using them would mean lifting an OAuth token out of a live session
 * and replaying it. That is behaviourally indistinguishable from token theft and would look exactly
 * like it to any endpoint security product, however legitimate the intent. Driving the UI is slower
 * and more brittle and is the honest thing: it is a person using Outlook.
 *
 * **Selectors are ARIA, never CSS.** OWA's class names are hashed per build (`jGG6V gDC9O`), so a
 * class selector is a guarantee of breakage. Roles, `aria-label` and stable id prefixes survive
 * redesigns because assistive technology depends on them.
 */
export interface OwaOptions {
  /** Where the mailbox lives, e.g. `https://outlook.cloud.microsoft/mail/`. */
  url: string;
  /**
   * Opens a browser session. A factory rather than a live client, because the session lasts one
   * cycle: {@link OwaMailbox.disconnect} ends it and the next turn opens a fresh one.
   *
   * Injected so every page behaviour below can be tested against deliberately wrong pages with no
   * browser anywhere near it — which is not a formality here. Six bugs came out of this file in one
   * afternoon and every one was silent: plausible wrong data, never an exception.
   */
  connect: () => Promise<McpClient>;
  /** See {@link Mailbox.beat}. Every half hour in production, unless `OWA_POLL_CRON` says otherwise. */
  beat: Beat;
  /**
   * How long to wait for a page to render before giving up. 25 seconds unless told otherwise.
   *
   * Overridable only so the tests below can assert on the giving-up path without spending 25 real
   * seconds doing it — nothing in production sets it.
   */
  pageTimeoutMs?: number;
}

/** What one row in the message list tells us, before the body is fetched. */
interface Row {
  id: string;
  unread: boolean;
  from: string;
  subject: string;
  receivedAt: string | null;
}

/**
 * Reads one list row, in the page. Shared by listing and fetching so they cannot disagree.
 *
 * Every field is found by what it *is* rather than where it sits: the sender is the span whose
 * `title` holds an address, the date is the span whose `title` looks like a date. An earlier version
 * took document-order headings instead and put a timestamp in the `From:` line, because the list's
 * own headings come before the reading pane's. Position is not a property of the data.
 */
const ROW_READER = `(el) => {
  const label = el.getAttribute('aria-label') || '';
  const titled = Array.from(el.querySelectorAll('span[title]'));
  const senderEl = titled.find(s => (s.getAttribute('title') || '').includes('@')) || null;
  const dateEl = titled.find(s => /\\d{1,2}\\/\\d{1,2}\\/\\d{2,4}/.test(s.getAttribute('title') || '')) || null;
  const senderName = senderEl ? (senderEl.textContent || '').trim() : '';
  const address = senderEl ? senderEl.getAttribute('title') : '';
  // A row holds two untitled spans: the subject and a preview of the body. They are told apart by
  // where they sit relative to the *date*, which is identifiable on its own — subject before it,
  // preview after. Picking the longer one instead reads the preview, and on external mail that is
  // a 223-character security banner, which then becomes the subject of everything from outside.
  const leaves = Array.from(el.querySelectorAll('span')).filter(s => s.children.length === 0 && (s.textContent || '').trim() !== '');
  const senderAt = senderEl ? leaves.indexOf(senderEl) : -1;
  const dateAt = dateEl ? leaves.indexOf(dateEl) : leaves.length;
  const subject = leaves
    .slice(senderAt + 1, dateAt)
    .filter(s => !s.hasAttribute('title'))
    .map(s => (s.textContent || '').trim())
    .join(' ');
  return {
    id: el.getAttribute('data-convid') || '',
    unread: label.startsWith('Unread'),
    from: senderEl ? (senderName ? senderName + ' <' + address + '>' : address) : '(unknown sender)',
    subject,
    receivedAt: dateEl ? dateEl.getAttribute('title') : null
  };
}`;

/**
 * `browser_evaluate` answers with a human-readable block, not JSON, so the payload has to be dug
 * out of it. Fail loudly rather than returning a default: a silently empty inbox reads exactly like
 * a quiet one, which is the failure this whole system exists to prevent.
 */
function resultOf(text: string): unknown {
  const marker = text.indexOf("### Result");
  if (marker === -1)
    throw new McpError(`no result in tool output: ${text.slice(0, 200)}`, "broken");
  // Strictly the span between this heading and the next. Hunting for the first `[` or `{` instead
  // reaches straight past a plain-string result into the echoed Playwright source below it, and
  // then tries to parse the *script* — which fails looking as though the page misbehaved.
  const body = text.slice(marker + "### Result".length);
  const end = body.indexOf("###");
  const slice = (end === -1 ? body : body.slice(0, end)).trim();
  if (slice === "") throw new McpError("empty result from the page", "broken");
  try {
    return JSON.parse(slice);
  } catch {
    // A bare string comes back unquoted. Not valid JSON, and not an error.
    return slice;
  }
}

/**
 * An RFC 822 message assembled from what the page shows.
 *
 * A **reconstruction**, not the bytes Exchange holds — ADR 0003 asks the queue to carry the
 * original so nothing downstream has to trust `steward`'s reading, and this cannot fully honour
 * that. What it does honour is the part that ADR was written about: the HTML body goes across
 * untouched, so every link survives and `herald` still parses its own message rather than being
 * handed a summary. Downloading the real `.eml` is possible and costs a file dance through the
 * browser's download directory; if that is ever worth it, nothing downstream changes.
 */
function synthesiseRfc822(row: Row, html: string, receivedAt: Date): string {
  const headers = [
    `From: ${row.from}`,
    `Subject: ${row.subject}`,
    `Date: ${receivedAt.toUTCString()}`,
    "MIME-Version: 1.0",
    'Content-Type: text/html; charset="utf-8"',
    "X-R2-Reconstructed: outlook-web-app",
  ];
  return Buffer.from(`${headers.join("\r\n")}\r\n\r\n${html}`, "utf8").toString("base64url");
}

export class OwaMailbox implements Mailbox {
  private resolved: string | null = null;
  private tabOpened = false;
  private client: McpClient | null = null;
  readonly label: string;
  readonly beat: Beat;

  private readonly options: OwaOptions;

  constructor(options: OwaOptions) {
    this.options = options;
    // Its URL, because its address is exactly what is unknown until the browser answers — and a
    // mailbox is most worth naming in the alert that says it could not be read.
    this.label = `the Outlook mailbox at ${options.url}`;
    this.beat = options.beat;
  }

  /** Where a message lives, for navigating to and for pressing. One builder so they cannot differ. */
  private messageUrl(id: string): string {
    return `${this.options.url.replace(/\/$/, "")}/inbox/id/${encodeURIComponent(id)}`;
  }

  /** The same URL this class navigates to, which is what makes the link in Discord verifiable. */
  permalink(_source: string, id: string): string {
    return this.messageUrl(id);
  }

  /**
   * The browser session for this turn, opened on first use.
   *
   * Lazy rather than opened at construction: a mailbox that is not due this cycle must not start a
   * browser, and `steward` must start cleanly with Chrome closed.
   */
  private async session(): Promise<McpClient> {
    this.client ??= await this.options.connect();
    return this.client;
  }

  /**
   * Ends this turn's browser session, leaving Chrome as it was found.
   *
   * Tabs first and the connection second, because killing the server does not close the tabs — the
   * extension is driving the owner's own browser, and this service is a guest in it.
   *
   * **Two tabs, not one.** Ours is the Outlook tab. The other is the extension's own relay page,
   * which it opens to carry the connection and then leaves behind still reading "steward connected"
   * long after steward has gone. It is reused rather than duplicated on the next connection, so it
   * was never going to accumulate — but a stale green tick claiming a connection that is not there
   * is worse than clutter, so it goes too. Closing it severs the transport, which is exactly why it
   * is closed last; the call still returns before the connection drops.
   *
   * Only ever a tab this identified as the relay, never whichever tab happens to be current. The
   * extension exposes only the tabs it manages, but closing something because of where it sits in a
   * list is the habit that put a security banner in a subject line.
   *
   * Best effort throughout: this runs precisely when the browser may already have gone away, and a
   * tab that cannot be closed because Chrome is closed is not a problem to report. The resolved
   * address survives — an address does not change because a session ended.
   */
  async disconnect(): Promise<void> {
    const client = this.client;
    if (client === null) return;
    this.client = null;
    const hadTab = this.tabOpened;
    this.tabOpened = false;
    try {
      if (hadTab) await client.call("browser_tabs", { action: "close" });
      const listing = await client.call("browser_tabs", { action: "list" });
      const current = listing.split("\n").find((line) => line.includes("(current)"));
      // `connect.html` under a `chrome-extension://` origin is the relay and nothing else is.
      if (current?.includes("connect.html") === true) {
        await client.call("browser_tabs", { action: "close" });
      }
    } catch {
      // Chrome went away first. Nothing to close, and nothing worth saying.
    }
    client.close();
  }

  private async goto(url: string): Promise<void> {
    const client = await this.session();
    // A tab of our own, once per connection. Without this the extension hands over its own relay
    // page and every read runs against that instead — which does not error, it just never finds
    // anything, so it looks exactly like a mailbox that will not load.
    if (!this.tabOpened) {
      await client.call("browser_tabs", { action: "new" });
      this.tabOpened = true;
    }
    await client.call("browser_navigate", { url });
  }

  private async evaluate<T>(fn: string): Promise<T> {
    const client = await this.session();
    return resultOf(await client.call("browser_evaluate", { function: fn })) as T;
  }

  /**
   * Polls *inside the page* until the probe returns something, or gives up.
   *
   * Not a fixed sleep. OWA's shell renders before its folder tree and message list do, and how long
   * that takes depends on the mailbox, the network and whether the tab is fresh — so any constant
   * is either too short on a bad day or wasted on every good one. Polling in the page also costs
   * one round trip instead of one per attempt.
   *
   * Returns null on timeout, which the callers turn into "this mailbox is not usable right now"
   * rather than "this mailbox is empty". Those must never be confused: a silent inbox is precisely
   * what this system exists to notice.
   */
  private async waitFor<T>(probeBody: string): Promise<T | null> {
    const ms = this.options.pageTimeoutMs ?? 25_000;
    return this.evaluate<T | null>(`async () => {
      const probe = ${probeBody};
      const deadline = Date.now() + ${String(ms)};
      for (;;) {
        const value = await probe();
        if (value !== null && value !== undefined) return value;
        if (Date.now() > deadline) return null;
        // A quarter-second-ish beat in production, and proportionally brisker when the deadline is
        // short — otherwise a test asserting the giving-up path waits a full beat to reach it.
        await new Promise(r => setTimeout(r, Math.min(400, ${String(ms)} / 4)));
      }
    }`);
  }

  /**
   * Which mailbox this is, read off the folder tree rather than from configuration.
   *
   * `[id^="primaryMailboxRoot"]` specifically, and not the first email-shaped `aria-label` on the
   * page — sender addresses appear in labels too, so a scan picks whichever message happens to be
   * on screen. That would have keyed the whole database on a stranger's address.
   */
  async source(): Promise<string> {
    if (this.resolved !== null) return this.resolved;
    await this.goto(this.options.url);
    // `title`, not `aria-label`. Measured: the folder-tree root carries the address in `title` and
    // in its text, and has no `aria-label` at all. Worth stating because the message rows next door
    // do the opposite — theirs is in `aria-label` — so neither convention can be assumed.
    const address = await this.waitFor<string>(
      `() => {
        const el = document.querySelector('[id^="primaryMailboxRoot"]');
        if (!el) return null;
        const value = el.getAttribute('title') ?? (el.textContent || '').trim();
        return value.includes('@') ? value : null;
      }`,
    );
    if (address === null || !address.includes("@")) {
      throw new McpError(
        "could not read the mailbox address — is the session still signed in?",
        "broken",
      );
    }
    this.resolved = address;
    return address;
  }

  /**
   * Everything unread that the list is showing.
   *
   * There is no history cursor here and nothing like one to build: OWA offers no "changed since"
   * and the list is virtualised, so this reports the visible window rather than a complete history.
   * That is why it returns only *unread* mail — read state is the working set. `steward` marks a
   * message read once `herald` has announced it, so the list drains itself and stays short.
   *
   * The cursor is returned unchanged. Nothing advances, because there is nothing to advance past;
   * `decisions` is what stops a message being classified twice, and it always was.
   */
  async listNew(cursor: string | null, limit: number): Promise<NewMail> {
    await this.goto(this.options.url);
    // How long the list is given to stop *growing* before it is read. Nothing to do with deciding a
    // mailbox is empty — that is the outer deadline's job, below.
    // A second, not the whole deadline: this only needs to catch a list still growing, and anything
    // longer eats into the retries that decide whether the mailbox is empty at all.
    const settleMs = Math.min(1_000, this.options.pageTimeoutMs ?? 25_000);
    // **An empty list and a list that has not rendered yet are the same picture.** Waiting only for
    // the listbox was wrong and wrong in the silent direction: OWA is a single-page app, so
    // navigating to a mailbox it is already showing leaves the old listbox in the DOM while the rows
    // are replaced. Reading at that instant reports an empty inbox, which is indistinguishable from
    // a quiet one and is the failure this whole system exists to prevent. Caught by running it: a
    // real cycle reported `examined: 0` against a mailbox holding nine unread.
    //
    // So the count has to stop moving before it is believed. A non-zero count that repeats is
    // settled; zero is only accepted once the window has expired, which is what keeps a genuinely
    // empty inbox a valid answer rather than a timeout.
    const rows = await this.waitFor<Row[]>(`async () => {
      if (!document.querySelector('[role="listbox"]')) return null;
      const readRow = ${ROW_READER};
      const rows = () => Array.from(document.querySelectorAll('[role="option"]'))
        .map(readRow)
        .filter(r => r.id !== '');
      let previous = -1;
      const settleBy = Date.now() + ${String(settleMs)};
      for (;;) {
        const count = rows().length;
        if (count > 0 && count === previous) break;
        if (Date.now() > settleBy) break;
        previous = count;
        await new Promise(r => setTimeout(r, Math.min(250, ${String(settleMs)} / 4)));
      }
      const settled = rows();
      // Null means "not ready", which is the only thing this probe is allowed to conclude — it runs
      // inside waitFor's retry loop and gets asked again until the real deadline. Deciding that an
      // empty list *is* an empty mailbox from in here was the first fix's mistake: it bounded the
      // wait at three seconds and then believed the answer, so a cold tab that took longer to render
      // reported nine unread as none all over again.
      return settled.length === 0 ? null : settled.filter(r => r.unread);
    }`);
    if (rows === null) {
      // Two ways to arrive here and they are not the same: a list that never appeared, and a list
      // that appeared and stayed empty for the whole deadline. The mailbox shell tells them apart —
      // the same question `fetch` asks before calling a message gone, for the same reason.
      const shellUp = await this.evaluate<boolean>(
        `() => !!document.querySelector('[role="listbox"]')`,
      );
      if (!shellUp) {
        throw new McpError(
          "the message list never appeared — the mailbox may not be reachable",
          "broken",
        );
      }
      // Genuinely nothing unread — or so it looks. Say what was actually on the page when that
      // conclusion was reached, because "the mailbox is empty" is the one answer from this source
      // that is indistinguishable from failure, and it has been wrong twice already. A live cycle
      // reported an empty mailbox holding eight unread and left nothing behind to explain itself;
      // these counts are what that cycle should have logged.
      const seen = await this.evaluate<{ options: number; withId: number; unread: number }>(
        `() => {
          const rows = Array.from(document.querySelectorAll('[role="option"]'));
          return {
            options: rows.length,
            withId: rows.filter(r => r.getAttribute('data-convid')).length,
            unread: rows.filter(r => (r.getAttribute('aria-label') || '').startsWith('Unread')).length,
          };
        }`,
      );
      log.info("owa.empty", {
        url: this.options.url,
        ...seen,
        note:
          seen.options > 0
            ? "rows were on the page but none survived the id/unread filter — this is a bug, not an empty mailbox"
            : "no rows on the page after the full deadline",
      });
      return { ids: [], historyId: cursor, resynced: false, truncated: false };
    }

    return {
      ids: rows.slice(0, limit).map((r) => r.id),
      // Unchanged on purpose — see above. Returning a cursor would imply a completeness this
      // source cannot offer.
      historyId: cursor,
      resynced: false,
      truncated: rows.length > limit,
    };
  }

  /**
   * One message, by the id the list gave us.
   *
   * `data-convid` is byte-identical to the id in the address bar — measured, not assumed — so this
   * is a direct navigation rather than hunting for a row in a virtualised list and clicking it.
   *
   * The list stays on screen beside the reading pane, so the row is read for its metadata and the
   * pane for its body. Falling back to the pane's own headings when the row has scrolled out of the
   * rendered window.
   */
  async fetch(id: string): Promise<MailMessage | null> {
    await this.goto(this.messageUrl(id));
    // Returns null until the body exists, so `waitFor` actually waits rather than seizing on the
    // first empty render.
    // One probe, used twice — see the retry below.
    const readMessage = `() => {
        const body = document.querySelector('[id^="UniqueMessageBody"]');
        if (!body) return null;
        // The row is the good source, so wait for it rather than reading whatever is on screen the
        // instant the body lands. The list re-renders alongside the reading pane and is usually a
        // moment behind it, so "read it if it happens to be there" got the row on a warm tab and
        // missed it on every cold one — which is how eight live messages came to be recorded as
        // being from (unknown sender). Returning null here lets waitFor keep asking; a row that is
        // genuinely scrolled out of the virtualised list is handled after the deadline, below.
        if (!document.querySelector('[data-convid="${id.replace(/"/g, '\\"')}"]')) return null;
        const readRow = ${ROW_READER};
        const el = document.querySelector('[data-convid="${id.replace(/"/g, '\\"')}"]');
        // Headings *outside* the list. The rows carry level-3 headings of their own, and taking
        // them in document order reads the list before the message it is meant to describe.
        const headings = Array.from(document.querySelectorAll('[role="heading"][aria-level="3"]'))
          .filter(h => !h.closest('[role="option"]'))
          .map(h => (h.textContent || '').trim()).filter(t => t !== '');
        return { row: el ? readRow(el) : null, html: body.innerHTML, headings };
      }`;
    let best = await this.waitFor<{ row: Row | null; html: string; headings: string[] }>(
      readMessage,
    );

    if (best === null) {
      // **Navigate again before giving up on the row.** Measured against the real mailbox: reading
      // eight messages in one sitting, the first four found their row and the last four did not,
      // and every one of those four was recorded as being from `(unknown sender)` — yet fetching the
      // same four on a fresh session read `Dana Whitfield <Dana.Whitfield@corp.example>` from the row every
      // time. The parse was never wrong; the list simply had not re-rendered around the message
      // within the deadline. A second navigation costs a couple of seconds on the rare path and is
      // the difference between a real sender and a silent shrug.
      await this.goto(this.messageUrl(id));
      best = await this.waitFor<{ row: Row | null; html: string; headings: string[] }>(readMessage);
    }
    if (best === null) {
      // Body and row did not both arrive. Three causes and they could not be more different, so
      // each is asked about rather than inferred: the message is open but its row is scrolled out of
      // the virtualised list; the message is genuinely gone; or Outlook never loaded at all.
      // `CLAUDE.md` is emphatic that conflating the last two is how a cursor walks past mail nobody
      // read.
      const after = await this.evaluate<{
        html: string | null;
        headings: string[];
        shell: boolean;
      }>(
        `() => {
          const body = document.querySelector('[id^="UniqueMessageBody"]');
          const headings = Array.from(document.querySelectorAll('[role="heading"][aria-level="3"]'))
            .filter(h => !h.closest('[role="option"]'))
            .map(h => (h.textContent || '').trim()).filter(t => t !== '');
          return {
            html: body ? body.innerHTML : null,
            headings,
            shell: !!document.querySelector('[role="listbox"]'),
          };
        }`,
      );
      if (after.html !== null) {
        // Open, readable, but no row to read its metadata from.
        best = { row: null, html: after.html, headings: after.headings };
      } else {
        if (!after.shell) {
          throw new McpError("Outlook did not load — not treating this message as gone", "broken");
        }
        return null;
      }
    }

    // The row is the good source — every field found by what it is. The reading pane is the fallback
    // for a message scrolled out of the virtualised window, and it supplies the subject only.
    //
    // **It used to supply the sender too, by document order, and that was wrong.** Found against the
    // real mailbox: three calendar invitations were recorded as being from
    // `Fri 8/28/2026 10:30 AM - 11:15 AM` and `Occurs every fourth Friday…`, because an event's
    // reading pane puts its recurrence where a message's puts its sender. Second-heading-is-the-
    // sender is the same position-based inference that put a security banner in a subject line, and
    // it fails the same silent way: plausible text in the wrong field, on into the classifier and
    // the database.
    //
    // So an unidentifiable sender says so. There is no structural handle for the sender in the pane
    // yet — the row has one, its `title` is an address — and inventing an answer from layout is
    // worse than admitting there is none.
    // ponytail: `(unknown sender)` for a pane-only fetch. Find the pane's address-bearing element
    // and read it the way the row is read, if calendar invitations turn out to matter.
    const [paneSubject = ""] = best.headings;
    const row: Row = best.row ?? {
      id,
      unread: true,
      from: "(unknown sender)",
      subject: paneSubject,
      receivedAt: null,
    };
    const html = best.html;
    const parsed = row.receivedAt === null ? null : new Date(row.receivedAt);
    // An unparseable date is not a reason to drop a message, but it must not become a header that
    // reads `Date: Invalid Date` either — which is exactly what the first version shipped.
    const receivedAt = parsed !== null && !Number.isNaN(parsed.getTime()) ? parsed : new Date();

    return {
      id,
      // A conversation id *is* the thread here, so these are legitimately the same value.
      threadId: id,
      from: row.from,
      subject: row.subject,
      // The same stripper Gmail uses for HTML-only mail, rather than a tag strip of its own. A
      // rendered Outlook message inlines a stylesheet, and a bare tag strip leaves its *contents*
      // behind — measured live, 3.8k of body beginning with several hundred characters of CSS
      // before the first word of the email. The classifier reads every one of them.
      body: htmlToText(html),
      receivedAt: receivedAt.toISOString(),
      raw: synthesiseRfc822(row, html, receivedAt),
    };
  }

  /**
   * Marks a message read by pressing the button a person would press.
   *
   * Verified rather than assumed: the click is followed by a re-read of the row, because a toolbar
   * button that silently did nothing would look exactly like success and lose read state — the
   * failure `MarkReadRequest.source` was added to prevent, arriving by a different door.
   */
  async markRead(id: string): Promise<MarkReadOutcome> {
    await this.goto(this.messageUrl(id));
    const outcome = await this.evaluate<"marked" | "gone" | "denied">(`async () => {
      const sel = '[data-convid="${id.replace(/"/g, '\\"')}"]';
      const row = () => document.querySelector(sel);
      if (!row() && !document.querySelector('[id^="UniqueMessageBody"]')) return 'gone';
      const before = (row()?.getAttribute('aria-label') || '');
      if (row() && !before.startsWith('Unread')) return 'marked';
      const toggle = Array.from(document.querySelectorAll('[role="button"],button'))
        .find(b => (b.getAttribute('aria-label') || '').trim() === 'Read / Unread');
      if (!toggle) return 'denied';
      toggle.click();
      // Waits for the row to actually change rather than sleeping a flat two seconds and hoping.
      // Same reasoning as waitFor: a constant is either too short on a bad day or wasted on every
      // good one, and here the good case is instant. Giving up says 'denied', which keeps the
      // request queued for the next turn — never 'marked', which would lose the read state.
      const deadline = Date.now() + 3000;
      for (;;) {
        const after = (row()?.getAttribute('aria-label') || '');
        if (!after.startsWith('Unread')) return 'marked';
        if (Date.now() > deadline) return 'denied';
        await new Promise(r => setTimeout(r, 100));
      }
    }`);
    return outcome;
  }
}
