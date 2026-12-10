import { Window } from "happy-dom";
import { describe, expect, test } from "vitest";

/**
 * happy-dom's document, not the global one. This project has no `lib.dom` and should not gain one:
 * nothing in `steward` runs in a browser. The page code below reaches the DOM through `new
 * Function`, which does not need the types at all — only this file's own helpers do.
 */
type Doc = Window["document"];

import { everyCycle } from "./beat.ts";
import type { McpClient } from "./mcp.ts";
import { McpError } from "./mcp.ts";
import { OwaMailbox } from "./owa.ts";

/**
 * Rung 2 of the fidelity ladder, with a twist the other fakes do not need.
 *
 * A fake that returned canned *results* would test nothing here, because none of this file's logic
 * runs in this process — it is JavaScript sent into a page as a string. So the fake runs it, against
 * a real DOM built from deliberately wrong HTML. The selectors, `ROW_READER`, the polling and the
 * disambiguation are all genuinely exercised; only Chrome is missing.
 *
 * That is worth the dependency because of what this source is like. Six bugs came out of `owa.ts` in
 * one afternoon and **every one was silent** — no exception, no status code, just plausible wrong
 * data or an empty page. The worst put an external-sender security banner in the `subject` field,
 * which would have passed every check and been announced as though it were real. They shared one
 * cause: inferring meaning from position or size instead of structure. These tests are that cause,
 * written down.
 */

/** The address the folder tree reports. Note it is in `title`, which is the point of one test. */
const ADDRESS = "you@corp.example";
const URL = "https://outlook.cloud.microsoft/mail/";
/** The extension's own relay page, verbatim in shape from a live `browser_tabs list`. */
const RELAY =
  "chrome-extension://mmlmfjhmonkocbjadbfplnigmagldckm/connect.html?mcpRelayUrl=ws%3A%2F%2F%5B%3A%3A1%5D%3A50189&client=%7B%22name%22%3A%22steward%22%7D";

/** What the corporate tenant staples to the top of every message from outside. It is 223 characters and it is bait. */
const BANNER =
  "CAUTION: This email originated from outside of the organization. Do not click links or open " +
  "attachments unless you recognize the sender and know the content is safe. Report suspicious " +
  "mail to the service desk immediately.";

interface Page {
  html: string;
  /** Wires up behaviour a static string cannot express, e.g. a toolbar button that works. */
  behaviour?: (document: Doc) => void;
}

interface FakeBrowser extends McpClient {
  /** Every tool call in order, so a test can assert the tab was opened and closed. */
  calls: string[];
  navigated: string[];
  closed: boolean;
  /** What is still open in Chrome. Starts with the extension's relay page, as the real one does. */
  tabs: string[];
}

/**
 * A browser that is really there, showing whatever page the test says it is showing.
 *
 * `browser_evaluate` is the interesting one: it compiles the function string and runs it against the
 * window, exactly as the extension would, then wraps the value the way the real tool reports it —
 * a `### Result` heading, another heading after it, and strings returned unquoted rather than as
 * JSON. `resultOf` has to dig its payload out of that, so the fake reproduces it rather than
 * handing back tidy JSON the real thing never sends.
 */
function fakeBrowser(lookup: (url: string) => Page): FakeBrowser {
  const window = new Window({ url: URL });
  const document = window.document;
  const calls: string[] = [];
  const navigated: string[] = [];
  // The relay page the extension opens to carry the connection, and leaves behind. Present before
  // anything else, exactly as the live listing shows it.
  const tabs = [RELAY];
  const browser: FakeBrowser = {
    calls,
    navigated,
    closed: false,
    tabs,
    async call(tool, args) {
      calls.push(tool);
      if (tool === "browser_tabs") {
        if (args.action === "new") tabs.push("about:blank");
        if (args.action === "close") tabs.pop();
        if (tabs.length === 0) return "### Result\nNo open tabs. Navigate to a URL to create one.";
        // The real tool answers in prose, numbered, marking one tab `(current)` — the last one.
        const lines = tabs.map(
          (url, i) =>
            `- ${String(i)}: ${i === tabs.length - 1 ? "(current) " : ""}[Welcome](${url})`,
        );
        return `### Result\n${lines.join("\n")}`;
      }
      if (tool === "browser_navigate") {
        const url = String(args.url);
        navigated.push(url);
        const page = lookup(url);
        document.body.innerHTML = page.html;
        page.behaviour?.(document);
        return `navigated to ${url}`;
      }
      if (tool !== "browser_evaluate") throw new McpError(`unexpected tool ${tool}`);
      const source = String(args.function);
      // Compiling a string into a function is the entire point of this fake, and the reason it can
      // catch what canned results cannot: none of the logic under test runs in this process, it is
      // JavaScript sent into a page. The string comes from `owa.ts` itself, never from a test input.
      // eslint-disable-next-line @typescript-eslint/no-implied-eval -- see above; this is the page
      const factory = new Function("document", "window", `return (${source});`) as (
        d: Doc,
        w: unknown,
      ) => () => unknown;
      const value = await factory(document, window)();
      const rendered = typeof value === "string" ? value : JSON.stringify(value);
      return `### Result\n${rendered}\n\n### Ran Playwright code\n\`\`\`js\n${source}\n\`\`\``;
    },
    close() {
      browser.closed = true;
    },
  };
  return browser;
}

function mailboxShowing(lookup: (url: string) => Page): {
  box: OwaMailbox;
  browser: FakeBrowser;
} {
  const browser = fakeBrowser(lookup);
  return {
    browser,
    box: new OwaMailbox({
      url: URL,
      beat: everyCycle,
      // Short, so the giving-up paths below cost milliseconds rather than 25 seconds each.
      pageTimeoutMs: 60,
      connect: () => Promise.resolve(browser),
    }),
  };
}

/** The same page whatever is navigated to — most tests only care about one. */
function mailbox(page: Page): { box: OwaMailbox; browser: FakeBrowser } {
  return mailboxShowing(() => page);
}

/** A different page per URL, for the tests that navigate from the list to a message. */
function mailboxAt(pages: Record<string, Page>): { box: OwaMailbox; browser: FakeBrowser } {
  return mailboxShowing((url) => pages[url] ?? { html: "" });
}

/** One message-list row, built the way OWA builds them. */
function row(options: {
  id: string;
  unread?: boolean;
  name?: string;
  address?: string;
  subject: string;
  date?: string;
  /** Text OWA puts *after* the date. On external mail this is the banner. */
  preview?: string;
}): string {
  const label = `${options.unread === false ? "Read" : "Unread"} message from ${options.name ?? ""}`;
  const preview = options.preview === undefined ? "" : `<span>${options.preview}</span>`;
  return `<div role="option" data-convid="${options.id}" aria-label="${label}">
    <span title="${options.address ?? "dana@corp.example"}">${options.name ?? "Dana Whitfield"}</span>
    <span>${options.subject}</span>
    <span title="${options.date ?? "8/9/2026 9:00 AM"}">Aug 9</span>
    ${preview}
  </div>`;
}

/** The mailbox as it looks when everything is working. */
function inbox(rows: string): string {
  return `<div id="primaryMailboxRoot-0" title="${ADDRESS}">${ADDRESS}</div>
    <div role="listbox">${rows}</div>`;
}

/**
 * The refusal a call produced, failing loudly when it did not refuse at all.
 *
 * Same shape as `faultFrom` in `gmail.test.ts`, and for the same reason: a test that asserts on a
 * rejection has to fail when nothing is rejected, or it passes for the wrong reason forever.
 */
async function refusal(action: Promise<unknown>): Promise<McpError> {
  try {
    await action;
  } catch (error) {
    if (error instanceof McpError) return error;
    throw error;
  }
  throw new Error("expected this to be refused, and it was not");
}

describe("reading a mailbox through a browser", () => {
  test("Given the extension's own relay page, When the address is read, Then it says so rather than inventing one", async () => {
    // The failure this guards is not a crash. Without its own tab the extension hands over its relay
    // page, every selector finds nothing, and the mailbox looks empty rather than absent.
    const { box } = mailbox({ html: "<h1>Playwright MCP Extension</h1><p>Connected.</p>" });

    expect((await refusal(box.source())).fault).toBe("broken");
  });

  test("Given the relay page, When the mailbox is listed, Then it refuses rather than reporting an empty inbox", async () => {
    const { box } = mailbox({ html: "<h1>Playwright MCP Extension</h1>" });

    expect((await refusal(box.listNew(null, 50))).message).toContain("never appeared");
  });

  test("Given a genuinely empty inbox, When it is listed, Then it is empty and not an error", async () => {
    // The other half of the pair above, and the one that must not be conflated with it: the shell
    // rendered, the listbox exists, there is simply nothing in it.
    const { box } = mailbox({ html: inbox("") });

    const listed = await box.listNew(null, 50);

    expect(listed.ids).toEqual([]);
    expect(listed.truncated).toBe(false);
  });

  test("Given the rows arrive after the listbox does, When it is listed, Then it waits rather than reporting an empty inbox", async () => {
    // Found by running it against the real mailbox: a cycle reported `examined: 0` where there were
    // nine unread. OWA is a single-page app, so navigating to a mailbox it already shows leaves the
    // listbox in the DOM while the rows are swapped — and an empty list read at that instant is
    // indistinguishable from a quiet inbox. Silent, and in the worst direction.
    const { box } = mailboxShowing(() => ({
      html: inbox(""),
      behaviour: (document) => {
        setTimeout(() => {
          const list = document.querySelector('[role="listbox"]');
          if (list !== null) list.innerHTML = row({ id: "late", subject: "Arrived late" });
        }, 20);
      },
    }));

    expect((await box.listNew(null, 50)).ids).toEqual(["late"]);
  });

  test("Given a cold tab slower than the settle window, When it is listed, Then it keeps waiting instead of calling it empty", async () => {
    // The first attempt at the fix above was incomplete and the live run caught it: it waited a
    // bounded moment for the list to settle and then *believed* an empty one, so a cold tab that
    // took longer to render reported nine unread as none all over again. Deciding a mailbox is empty
    // is the outer deadline's job, and only after the shell has been confirmed present.
    const browser = fakeBrowser(() => ({
      html: inbox(""),
      behaviour: (document) => {
        setTimeout(() => {
          const list = document.querySelector('[role="listbox"]');
          if (list !== null) list.innerHTML = row({ id: "slow", subject: "Rendered late" });
        }, 1200);
      },
    }));
    const box = new OwaMailbox({
      url: URL,
      beat: everyCycle,
      pageTimeoutMs: 3000,
      connect: () => Promise.resolve(browser),
    });

    expect((await box.listNew(null, 50)).ids).toEqual(["slow"]);
  });

  test("Given the address is in `title` and not `aria-label`, When the mailbox is asked what it is, Then it reads the address", async () => {
    // Three runs went on this. The folder-tree root carries the address in `title` and has no
    // `aria-label` at all; the message rows next door do exactly the opposite. Neither convention
    // can be assumed from the other.
    const { box } = mailbox({ html: inbox(row({ id: "a1", subject: "Hello" })) });

    expect(await box.source()).toBe(ADDRESS);
  });

  test("Given a sender's address is on the page, When the mailbox is asked what it is, Then it is not mistaken for the account", async () => {
    // No folder tree — just a message from someone whose address is email-shaped. A scan for the
    // first address-looking label would key the entire database on a stranger.
    const { box } = mailbox({
      html: `<div role="listbox">${row({ id: "a1", address: "stranger@elsewhere.example", subject: "Hi" })}</div>`,
    });

    expect((await refusal(box.source())).message).toContain("could not read the mailbox address");
  });

  test("Given read state lives in `aria-label`, When rows are listed, Then only the unread ones come back", async () => {
    const { box } = mailbox({
      html: inbox(
        row({ id: "unread-1", subject: "New" }) +
          row({ id: "read-1", unread: false, subject: "Old" }),
      ),
    });

    expect((await box.listNew(null, 50)).ids).toEqual(["unread-1"]);
  });

  test("Given more unread mail than the cycle allows, When it is listed, Then it is capped and says it was", async () => {
    const { box } = mailbox({
      html: inbox(
        [1, 2, 3].map((n) => row({ id: `m${String(n)}`, subject: `S${String(n)}` })).join(""),
      ),
    });

    const listed = await box.listNew(null, 2);

    expect(listed.ids).toEqual(["m1", "m2"]);
    expect(listed.truncated).toBe(true);
  });

  test("Given a cursor, When the mailbox is listed, Then it is handed back untouched", async () => {
    // There is no "changed since" in OWA and the list is virtualised, so there is nothing honest to
    // advance. Returning a cursor would imply a completeness this source cannot offer.
    const { box } = mailbox({ html: inbox(row({ id: "a1", subject: "Hello" })) });

    const listed = await box.listNew("a-cursor-from-somewhere", 50);

    expect(listed.historyId).toBe("a-cursor-from-somewhere");
    expect(listed.resynced).toBe(false);
  });
});

describe("reading one message", () => {
  const body =
    '<div id="UniqueMessageBody-1"><p>Are we still on for <a href="https://x.test">4pm</a>?</p></div>';

  function pageFor(rows: string, extra = ""): Record<string, Page> {
    return {
      [URL]: { html: inbox(rows) },
      [`${URL.replace(/\/$/, "")}/inbox/id/m1`]: { html: inbox(rows) + body + extra },
    };
  }

  test("Given an external sender's row, When the message is fetched, Then the subject is the subject and not the security banner", async () => {
    // This is the one that would have shipped. The banner sits in a span *after* the date and is by
    // far the longest text in the row, so "take the longest string" — which is what the code did —
    // made every external message's subject 223 characters of boilerplate. Identical for every
    // sender, so it would have read as a formatting quirk rather than as lost data.
    const { box } = mailboxAt(
      pageFor(row({ id: "m1", subject: "Invoice 4419 is ready", preview: BANNER })),
    );

    const message = await box.fetch("m1");

    expect(message?.subject).toBe("Invoice 4419 is ready");
    expect(message?.subject).not.toContain("CAUTION");
  });

  test("Given an internal sender's row with no preview at all, When the message is fetched, Then the subject is still right", async () => {
    // The other side of the same coin: internal mail has no banner and often no preview, so the row
    // has one fewer span. Anything that counted spans rather than locating the date would read the
    // two shapes differently.
    const { box } = mailboxAt(pageFor(row({ id: "m1", subject: "Standup moved to 9:15" })));

    const message = await box.fetch("m1");

    expect(message?.subject).toBe("Standup moved to 9:15");
    expect(message?.from).toBe("Dana Whitfield <dana@corp.example>");
  });

  test("Given a message, When it is fetched, Then the body keeps its links for herald to find", async () => {
    // ADR 0003's whole point: the queue carries the original so nothing downstream has to trust
    // steward's reading. An earlier system flattened HTML before spooling and lost every link.
    const { box } = mailboxAt(pageFor(row({ id: "m1", subject: "Lunch" })));

    const message = await box.fetch("m1");
    const raw = Buffer.from(message?.raw ?? "", "base64url").toString("utf8");

    expect(raw).toContain('href="https://x.test"');
    expect(raw).toContain("Subject: Lunch");
    expect(raw).toContain("X-R2-Reconstructed: outlook-web-app");
  });

  test("Given Outlook's inlined stylesheet, When the message is fetched, Then the classifier is not handed CSS", async () => {
    // Found on the first live read against the real mailbox: a 3.8k body that opened with several
    // hundred characters of `.rps_d5d6 #x_outlook a {padding:0}`. Stripping tags leaves the
    // *contents* of a <style> block behind, and every Outlook message inlines one.
    const styled = `<div id="UniqueMessageBody-1">
      <style>.rps_d5d6 #x_outlook a {padding:0} .rps_d5d6 table {border-spacing:0}</style>
      <p>Are we still on for 4pm?</p>
    </div>`;
    const { box } = mailboxAt({
      [`${URL.replace(/\/$/, "")}/inbox/id/m1`]: {
        html: inbox(row({ id: "m1", subject: "4pm" })) + styled,
      },
    });

    const message = await box.fetch("m1");

    expect(message?.body).toBe("Are we still on for 4pm?");
    expect(message?.body).not.toContain("padding");
  });

  test("Given the list re-renders a moment after the body, When the message is fetched, Then it waits for the row", async () => {
    // Eight live messages were recorded as being from "(unknown sender)" because `fetch` read the
    // row the instant the body landed, and the list is usually a moment behind the reading pane. The
    // row is the good source — every field found by what it is — so it is worth waiting for.
    const messageUrl = `${URL.replace(/\/$/, "")}/inbox/id/m1`;
    const browser = fakeBrowser(() => ({
      html: `<div role="listbox"></div><div id="UniqueMessageBody-1">Body here</div>`,
      behaviour: (document) => {
        setTimeout(() => {
          const list = document.querySelector('[role="listbox"]');
          if (list !== null) list.innerHTML = row({ id: "m1", subject: "Arrived with the row" });
        }, 1200);
      },
    }));
    const box = new OwaMailbox({
      url: URL,
      beat: everyCycle,
      pageTimeoutMs: 3000,
      connect: () => Promise.resolve(browser),
    });
    expect(messageUrl).toContain("m1");

    const message = await box.fetch("m1");

    expect(message?.from).toBe("Dana Whitfield <dana@corp.example>");
    expect(message?.subject).toBe("Arrived with the row");
  });

  test("Given the list does not render the row the first time, When the message is fetched, Then it navigates again rather than shrugging", async () => {
    // Measured live: reading eight messages in one sitting, the first four found their row and the
    // last four did not — and all four were recorded as being from "(unknown sender)", though
    // fetching the same four fresh read the sender off the row every time. The parse was never
    // wrong. A second navigation is the difference between a real sender and a silent shrug.
    let navigations = 0;
    const browser = fakeBrowser(() => {
      navigations += 1;
      return {
        html:
          navigations > 1
            ? inbox(row({ id: "m1", subject: "Bot Banter Fridays" })) +
              '<div id="UniqueMessageBody-1">See you there.</div>'
            : '<div role="listbox"></div><div id="UniqueMessageBody-1">See you there.</div>',
      };
    });
    const box = new OwaMailbox({
      url: URL,
      beat: everyCycle,
      pageTimeoutMs: 120,
      connect: () => Promise.resolve(browser),
    });

    const message = await box.fetch("m1");

    expect(navigations).toBeGreaterThan(1);
    expect(message?.from).toBe("Dana Whitfield <dana@corp.example>");
    expect(message?.subject).toBe("Bot Banter Fridays");
  });

  test("Given the row has scrolled out of view, When the message is fetched, Then no sender is invented from the layout", async () => {
    // Found against the real mailbox: three calendar invitations recorded as being from
    // "Fri 8/28/2026 10:30 AM - 11:15 AM". An event's reading pane puts its recurrence exactly where
    // a message's puts its sender, so taking the second heading reads one as the other — plausible
    // text in the wrong field, straight into the classifier and the database.
    const pane = `<div role="heading" aria-level="3">Bot Banter Fridays</div>
      <div role="heading" aria-level="3">Occurs every fourth Friday from 10:30 AM to 11:15 AM</div>
      <div id="UniqueMessageBody-1">Join us in the usual room.</div>`;
    const { box } = mailboxAt({
      // No row for this id anywhere — the list is virtualised and it is not in the window.
      [`${URL.replace(/\/$/, "")}/inbox/id/m1`]: {
        html: inbox(row({ id: "someone-else", subject: "Other" })) + pane,
      },
    });

    const message = await box.fetch("m1");

    expect(message?.subject).toBe("Bot Banter Fridays");
    expect(message?.from).toBe("(unknown sender)");
    expect(message?.from).not.toContain("Friday");
  });

  test("Given a message that is not there, When it is fetched, Then it is gone rather than an error", async () => {
    // The mailbox shell rendered, so Outlook is working and this message simply is not in it.
    const { box } = mailbox({ html: inbox(row({ id: "other", subject: "Something else" })) });

    expect(await box.fetch("m1")).toBeNull();
  });

  test("Given Outlook did not load, When a message is fetched, Then it refuses to call it gone", async () => {
    // The distinction the whole source turns on. A browser reports nothing — no status code, just an
    // empty page — so absence has to be disambiguated explicitly or a message nobody read gets
    // skipped as deleted.
    const { box } = mailbox({ html: "<div>loading…</div>" });

    expect((await refusal(box.fetch("m1"))).message).toContain("did not load");
  });
});

describe("marking a message read", () => {
  const messageUrl = `${URL.replace(/\/$/, "")}/inbox/id/m1`;
  const body = '<div id="UniqueMessageBody-1">hello</div>';

  /** A toolbar whose button works, the way OWA's does. */
  function workingToolbar(document: Doc): void {
    const toggle = document.querySelector('[aria-label="Read / Unread"]');
    toggle?.addEventListener("click", () => {
      document.querySelector('[data-convid="m1"]')?.setAttribute("aria-label", "Read message");
    });
  }

  const toolbar = '<button role="button" aria-label="Read / Unread">Read / Unread</button>';

  test("Given the toolbar button works, When a message is marked read, Then it reports marked", async () => {
    const { box } = mailboxAt({
      [messageUrl]: {
        html: inbox(row({ id: "m1", subject: "Hi" })) + body + toolbar,
        behaviour: workingToolbar,
      },
    });

    expect(await box.markRead("m1")).toBe("marked");
  });

  test("Given the button silently does nothing, When a message is marked read, Then it reports denied rather than marked", async () => {
    // A toolbar button that does nothing looks exactly like success. Reporting `marked` would delete
    // the request and lose the read state with nothing said, which is why the click is verified by
    // re-reading the row rather than trusted.
    const { box } = mailboxAt({
      [messageUrl]: { html: inbox(row({ id: "m1", subject: "Hi" })) + body + toolbar },
    });

    expect(await box.markRead("m1")).toBe("denied");
  });

  test("Given the message is already read, When it is marked read, Then nothing is pressed", async () => {
    const { box } = mailboxAt({
      [messageUrl]: {
        html: inbox(row({ id: "m1", unread: false, subject: "Hi" })) + body + toolbar,
      },
    });

    expect(await box.markRead("m1")).toBe("marked");
  });

  test("Given the message is gone, When it is marked read, Then the request is dropped rather than retried forever", async () => {
    const { box } = mailboxAt({ [messageUrl]: { html: '<div role="listbox"></div>' } });

    expect(await box.markRead("m1")).toBe("gone");
  });
});

describe("borrowing the browser", () => {
  test("Given a turn is over, When the session ends, Then nothing it opened is left in Chrome", async () => {
    // The browser is the owner's own and this service is a guest in it. Both tabs go: the Outlook
    // one this opened, and the extension's relay page, which otherwise sits there still claiming
    // "steward connected" long after steward has gone.
    const { box, browser } = mailbox({ html: inbox("") });

    await box.listNew(null, 50);
    await box.disconnect();

    expect(browser.tabs).toEqual([]);
    expect(browser.closed).toBe(true);
  });

  test("Given nothing ever needed the browser, When the session ends, Then none was opened", async () => {
    // A mailbox that is not due this cycle must not start a browser, and steward must boot cleanly
    // with Chrome closed.
    const { box, browser } = mailbox({ html: inbox("") });

    await box.disconnect();

    expect(browser.calls).toEqual([]);
    expect(browser.tabs).toEqual([RELAY]);
    expect(browser.closed).toBe(false);
  });

  test("Given Chrome is closed, When the mailbox is polled, Then it reports the browser unreachable rather than the mailbox broken", async () => {
    // The distinction that decides whether the owner is told. A shut laptop is not news; a mailbox
    // that will not load is.
    const box = new OwaMailbox({
      url: URL,
      beat: everyCycle,
      connect: () => Promise.reject(new McpError("npx exited (1) — is Chrome running?")),
    });

    expect((await refusal(box.listNew(null, 50))).fault).toBe("unreachable");
  });

  test("Given the browser answers with the wrong page, When the mailbox is polled, Then it reports the mailbox broken", async () => {
    const { box } = mailbox({ html: "<h1>Playwright MCP Extension</h1>" });

    expect((await refusal(box.listNew(null, 50))).fault).toBe("broken");
  });

  test("Given a message, When herald is given a link to it, Then it is the same URL the mailbox navigates to", async () => {
    // The link in Discord has to open the message. Building it from the same function that navigates
    // is what keeps that true — a corporate-tenant message given a mail.google.com link opens Gmail's "account
    // temporarily unavailable" page instead.
    const { box, browser } = mailbox({ html: inbox(row({ id: "m1", subject: "Hi" })) });

    await box.fetch("m1");

    expect(browser.navigated.at(-1) ?? "").toBe(box.permalink(ADDRESS, "m1"));
    expect(box.permalink(ADDRESS, "m1")).toBe(`${URL}inbox/id/m1`);
  });
});
