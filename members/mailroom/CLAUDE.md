# mailroom — working rules

Node 24+ TypeScript monorepo: Node runs the `.ts` files directly (type stripping, no build step), npm
workspaces, vitest. `npm test`, `node --env-file=.env <file>`, `npm install`, `npx`. Node reads `.env`
only when told to with `--env-file` — do not add dotenv.

[`SPEC.md`](SPEC.md) is what we are building and why it is shaped that way. This file is how to work
on it. Decisions already argued out live in [`docs/adr/`](docs/adr) — read them before reopening one.

## Where to start

**Everything `SPEC.md` describes is built** and running unattended against the real inbox
(2026-08-09): mail sorted into four piles, `now` announced immediately and `day`/`week` on a
schedule, announced mail marked read in Gmail, model outages spoken rather than only logged, and
every judgement reviewable. Credentials are in `.env` and all of it was verified live.

Read [`SPEC.md`](SPEC.md) for what this is, then [`docs/NEXT.md`](docs/NEXT.md) for what is left —
it is a pick-up list of lettered tasks with entry points and gotchas. **The next task is B**, judging
what the classifier decided, because there is no obvious next feature and **L** is blocked on finding
a disagreement.

`steward` watches **any number of mailboxes, of two different kinds** — five Gmail and one corporate
Outlook, as of M. One process, one database, one queue, one `herald`. A Gmail mailbox is a
`GOOGLE_REFRESH_TOKEN_<n>` in `.env` and nothing else; an Outlook one is an `OWA_URL_<n>` and the
session already signed in to the owner's Chrome. Neither names an address — that is asked of the
mailbox itself, so nothing can name a mailbox its credentials do not open.

**Every mailbox has its own beat, and it is a cron.** `GOOGLE_POLL_CRON_<n>` for a Gmail slot —
unset means every cycle, which is a minute — and `OWA_POLL_CRON` for the browser, default every half
hour. **Live, and every one of them is now windowed to waking hours** (the owner's call, 2026-08-17 —
mail found at 3am is mail nobody acts on): the work inbox still every cycle but only 05:00–19:59, one
personal account hourly 05:00–20:00, one four times a day, two once a day at 05:00, and **the
corporate mailbox four times on a weekday** — `0 7,11,15,18 * * 1-5`, the owner's call on
2026-08-17, because a corporate mailbox read twice an hour is a browser poll nobody was waiting for. It trades
coverage for quiet: any corporate mail read by hand inside a four-hour gap is never classified, which
is the browser source's standing limitation and not a new one. Read `docs/NEXT.md` **R** before
changing how a schedule is decided;
the two failure modes it designed out are both "a mailbox nobody reads, in a log that says healthy".

**Outlook is polled far less often than Gmail, and only sees unread mail.** It is driven through a
browser, so its beat is slower on purpose and its coverage is genuinely narrower: anything read by
hand between two polls is never classified. `docs/NEXT.md` task **M** opens with the four defects
that wiring it turned up — read them before touching browser-driven code.

**Both services run unattended** as `launchd` agents — `launchctl list | grep r2.mailroom` — and
Phoenix, the review surface, runs as a container from `deployment/phoenix/`. Reading what the
classifier decided — and judging it out loud rather than by clicking — is
[`docs/REVIEWING.md`](docs/REVIEWING.md). Credentials, and how to mint a new Gmail token, are
[`docs/CREDENTIALS.md`](docs/CREDENTIALS.md).

To run one by hand instead, `node --env-file=.env services/steward/src/main.ts`; both loop until
killed. Point `QUEUE_ROOT` and `STEWARD_DB` at a scratch directory when you do, or you are racing
the live service for the same queue and cursor.

Build against fakes: `node:http` fakes (on `@r2/contracts/serve`) for Gmail and Discord live beside
the code they test, and the classifier has a live test against the real model.

## Working on it

**Commit to `main`. No branches.** The owner's, 2026-08-09, after a task-branch was made and
immediately merged back. One developer, one machine, nothing to protect `main` from.

## Layout

```
contracts/            zod schemas + the spool protocol — the enforced seam between services
observability/        OpenTelemetry setup + the LLM span shape Phoenix reviews
services/steward/     owns every mailbox + steward.sqlite
  src/gmail.ts        Gmail via the official client — the first Mailbox
  src/owa.ts          Outlook Web App via a browser — the second, on the slowest beat
  src/beat.ts         when each mailbox may take a turn; a cron per mailbox
  src/mcp.ts          the MCP client owa.ts drives the browser through
services/herald/      owns Discord + herald.sqlite
services/clerk/       a script, not a service: steno transcripts → action items, clerk.sqlite
deployment/launchd/   plists + install script (macOS; windows/ sits beside it when needed)
deployment/phoenix/   compose file for the review surface, plus review.ts — judging by voice
deployment/newsyslog/ log rotation; the only part of the deployment needing root
deployment/oauth/     mints a Gmail refresh token; see docs/CREDENTIALS.md
app-scripts/          Google Apps Script — runs in Google's cloud, not here. See its README
queue/                runtime spool, gitignored
data/                 *.sqlite, gitignored
```

npm workspaces (`"workspaces": ["contracts", "observability", "services/*"]`), no Turbo. There is no build step to
orchestrate — Node runs TypeScript directly — so the tooling that exists to cache a build graph has
nothing to cache here.

## Rules that are load-bearing, not stylistic

- **Dependencies are welcome.** If a decent library does the job, use it rather than hand-rolling.
  This reverses the previous project's instinct and is deliberate: the hand-rolled Gmail client was
  where its sharpest bugs lived.
- **Only erasable TypeScript.** Node strips the types and runs what is left, so no enums, no
  namespaces and no constructor parameter properties; `erasableSyntaxOnly` in `tsconfig.json` makes
  `tsc` refuse them. Relative imports keep their `.ts` extension.
- **Validate on write *and* on read.** The read-side check exists for version skew, which types
  cannot catch: the file on disk was written by a different build.
- **A bad entry moves to `rejected/`; it never crashes the service and never blocks the queue.**
  r2-pa lost three days to one unparseable item wedging its loop while everything behind it went
  unseen. Whatever rejects must also announce that it rejected something, or the folder is a hole.
- **Clear the queue on delivered, not on read.** Re-sending is a nuisance; dropping is the failure
  the system exists to prevent.
- **Only `steward` touches Gmail.** `herald` asks via `queue/mark-read/`. One place holds mailbox
  write access, so there is one place to audit and one to revoke.
- **Anything naming a message must name its mailbox too.** The Gmail API is scoped by user, so
  asking one account's token about another account's id does not fail loudly — it 404s, which reads
  as "deleted", which drops the request. A watcher acts only on its own `source` and leaves the rest
  where they are. This is why `MarkReadRequest` carries one and why `decisions` is keyed on one.
- **A mailbox that breaks stops itself, not the process.** A refused token is announced once and set
  aside; every other mailbox carries on. Exiting instead would mean one expired work token silently
  stopping personal mail from being classified.
- **A new kind of source is a `Mailbox`, not a new service.** `steward`'s responsibilities do not
  change as sources are added — it polls, judges, records and spools, and how a mailbox is reached is
  behind that interface. Gmail is a library call; Outlook is a browser. The cycle cannot tell.
- **In a browser-driven source, find things by what they *are*, never by where they sit.** Every
  silent bug in `owa.ts` came from inferring meaning from position or size — document order, the
  longest string, the first match. The sender identifies itself (its `title` is an address), the date
  identifies itself (its `title` is a date), and everything else is located relative to those. And
  selectors are ARIA, never CSS: OWA's class names are hashed per build, so a class selector is a
  guarantee of breakage. **When nothing identifies itself, say so** — a reading pane with no
  address-bearing element yields `(unknown sender)`, because a plausible wrong sender travels further
  than an admitted gap.
- **A browser has no "ready". Never believe an absence read at a single instant.** This was three of
  the eight defects task **M** turned up, in three different places, and it is the one rule most
  worth internalising here. A single-page app navigating to a view it is already showing keeps the
  old container in the DOM while its contents are replaced — so "the listbox exists, therefore this
  count is final" reported a mailbox holding nine unread as empty, and "the body exists, therefore
  read the row" recorded every message as being from nobody.

  The shape that works: **a probe may only answer "here it is" or "not yet"** — never "there is
  nothing". It runs inside a retry loop until a real deadline, and only when that expires does
  anything conclude an absence, by asking a *different* question that distinguishes the causes (is
  the app shell up? then the mailbox is genuinely empty; if not, it never loaded). A probe that
  decides emptiness for itself will do it too early, and the failure is silent and looks like a quiet
  inbox.
- **The browser is borrowed. Hand back every tab, on every exit path.** It is the owner's own Chrome.
  The extension exposes only the tabs belonging to the connection that is live *now*, so a tab left
  behind by a dead connection can never be found or closed again by anything — it is litter until a
  human clears it. `OwaMailbox.disconnect` closes its own tab and then the extension's relay page,
  relay last because closing it severs the transport, and `main` calls it after every cycle **and on
  `SIGTERM`**, which is how `newsyslog` ends this process on every log rotation.
- **Record every decision, including the ones that go nowhere.** `never` still gets a row. A system
  that logs only what it acted on cannot show you what it wrongly ignored.
- **Prefer one code path over a flag.** Replaying old mail is done by deleting rows from the dedup
  table and pointing the service at a scratch queue and database via env — same binary, same path,
  different workspace. A `--replay` branch would be a second path to test and to drift.

## Testing

`npm run test:fast` while working (~17s at 223 tests), `npm test` before calling anything done (~62s
at 167, down from ~295s once the classifier stopped thinking — `docs/NEXT.md` task I). The fast loop
went from ~7s when the browser source gained tests: they build a real DOM, which is not free and is
the reason they are worth having. The difference between the two commands is entirely
`*.live.test.ts`, which drives the real model. `test:fast` excludes those files by name, so **a test
that does not need a model must not live in one**, or the fast loop silently stops covering it.

Behaviour-driven, Given/When/Then names, assert what was observably done — what the notifier was
handed, what is in the queue, what is in the database. Never assert on a prompt string.

Fidelity ladder, in order:

1. **Run the real thing.** Ollama is already local — test the classifier against the actual model.
2. **A fake that behaves like the service.** Not a mock: something that speaks real HTTP and returns
   real payloads, so the adapter under test does actual requests and parses actual JSON.
3. **Mocking**, only when neither is possible.

**The browser source needs a third thing at rung 2, and it is not optional.** None of `owa.ts`'s
logic runs in this process — it is JavaScript sent into a page as a string — so a fake returning
canned results would exercise none of it. `owa.test.ts`'s fake MCP client compiles that string and
runs it against a real DOM (`happy-dom`), so the selectors, the row reader and the polling are all
genuinely under test with no Chrome anywhere near them. Every bug that source has ever had would
have been caught there.

Two tools are in play for rung 2 elsewhere. **Microcks** serves mocks from a spec and checks conformance
against it, which a hand-written fake structurally cannot — a fake encodes our *belief* about an API
and keeps passing after the vendor changes. Discord publishes an official OpenAPI spec; Google
publishes a Discovery Document, which needs converting first. **Mock Service Worker** is the
alternative the owner has used and liked; it intercepts at the network layer. Either satisfies rung
2. Pick per boundary, and say which in the test file.

Static analysis is turned up as far as it goes: `strict`, plus `noUncheckedIndexedAccess`,
`exactOptionalPropertyTypes`, `noImplicitOverride`, `noFallthroughCasesInSwitch`,
`verbatimModuleSyntax`. typescript-eslint with type-aware rules — `no-floating-promises` above all,
because an unawaited promise in a service that deletes a queue entry on success is silent data loss.
Biome for formatting.

## External facts, learned the expensive way

True about the vendors regardless of how this is built. Each cost real time in r2-pa.

- **Gmail `historyId`s older than 7 days return 404.** A service that has been off for a week has a
  dead cursor and needs a bounded full resync. This will happen; handle it from day one.
- **Deleted messages 404 on fetch and will wedge a poll loop** that retries them forever. Skip a 404,
  but *only* a 404 — a 500 or 429 means the API is unwell, and skipping those advances the cursor
  past real mail.
- **An OAuth app left in "Testing" issues refresh tokens that expire every 7 days** when Gmail scopes
  are requested. The consent screen must be in production.
- **`claude auth status` and its equivalents can report healthy while the token is dead.** Verify
  with a real call.
- **Ollama's default temperature is not 0.** Left unset, the same message gets a different answer
  each read — measured at three different urgencies across five identical reads. Pin temperature and
  seed, or every evaluation is unrepeatable and every judgement is a coin flip.
- **Ollama compiles `format` into a grammar and 400s at `maxLength`/`maxItems` of 2000 or more**,
  per field. That is only where it *fails* — see above for what it costs long before that, which is
  most of the call.
- **Field order in a `format` schema is generation order.** The grammar emits properties in
  declaration order and generation is autoregressive, so a `reason` declared *before* the verdict is
  reasoning the verdict is conditioned on; declared after, it is a justification of a call already
  made and cannot change it. Put the thinking field first, always.
- **A local 12b model costs ~11 seconds to *classify* a real email**, timed over 16 real messages
  with `think: false`. It was 52.6s with thinking on, which is what the earlier "~35s" figure was
  reaching for and undershooting. Only 4.1s of the 11 is the model writing; the rest is reading a
  mean of 1434 prompt tokens, so real bodies dominate and a short test message is not a sample.
  Budget cycle limits accordingly.
- **`format` is not free — on a 12b it was 96% of the wall clock.** Handing Ollama a JSON schema
  compiles it into a grammar that constrains every token, and on `gemma4:12b` a three-email
  composition spent **8 seconds** on prompt and decode inside a **188 second** call. The remaining
  180s is grammar work no counter reports, so it looks like a slow model and is not one — decode
  measured 15 tok/s with the grammar on and 15 tok/s with it off. It also scales with model size:
  per decoded token the overhead was 0.083s on `gemma4:e2b` and 1.57s on the 12b, so it is nearly
  invisible while prototyping small and brutal in production.

  The mechanism is in [llama.cpp's grammar
  notes](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md): a bounded repetition
  compiles to `x? x? x?… x?` and "may result in extremely slow sampling". **Every `min`/`max` in a
  Zod schema becomes one of those.** A `z.string().max(600)` is 600 chained optionals.

  **The tax is per token decoded, so it is set by how much the model writes — not by the schema.**
  That is why `steward` kept `format` and `herald` did not: a verdict and one sentence is ~30 tokens
  and pays 1.4s of an 11s call, where a composition writes hundreds and pays 96%. Measured on the
  same 16 real emails, 2026-08-09. Most of what the grammar was taxing turned out to be *thinking*
  tokens, so turning thinking off removes most of the grammar's cost with it — measure in that order.

  **Where it is a real cost, ask for JSON in the prompt instead of enforcing it with `format`.**
  Measured over three seeds,
  `gemma4:12b` returned clean parseable JSON every time, at 6.4s against 188.4s. Keep the Zod schema
  for *parsing* — bounds are free there — and enforce every limit in ordinary code. Grabbing the
  outermost `{`…`}` covers a stray markdown fence. Line-delimited output (`1|0|text`) is marginally
  faster still (5.1s) but needs a bespoke parser to maintain, and models are better at JSON. The
  whole argument is ADR 0004.
- **Turn thinking off, and make it earn its way back on.** `gemma4:12b` declares a `thinking`
  capability — check with `curl /api/show` — and it is *on unless you pass `think: false`*. Composing
  three emails: 2445 tokens of deliberation for 73 tokens of answer, 253s against 12s, for slightly
  better ordering. Classification was assumed to be the case where it earns its cost, being an actual
  judgement call — and then it was measured over 16 real emails and changed **no verdict at all**,
  for 42 seconds each (52.6s against 11.0s). Both services now pass `think: false`. On easy mail,
  at least, the deliberation was not deliberating about anything.
- **`stream: false` will kill any long Ollama call, and the error names nothing useful.** Ollama
  sends *no bytes at all* until the whole answer is generated, so a long generation is an idle
  connection and the HTTP client drops it — measured at 286s with `The operation timed out`, on a
  request that needed ~590s. One email survived and six never returned, which reads exactly like a
  size limit and is not one. **Use `stream: true` and concatenate**, even when nothing wants the
  tokens: it keeps bytes moving, and it means no timeout constant to re-tune as the work grows. It
  costs nothing (75.7s vs 73.9s on the same call).
- **A Gmail message id is a timestamp, not a namespaced identifier.** Decomposed across all 20 real
  ids in `steward.sqlite` on 2026-08-09: it is `(arrival_ms << 20) | 20 random bits`, and the top 44
  bits reproduce `internalDate` to within a few seconds. So it carries **no mailbox identity at
  all** — two mailboxes collide only on a same-millisecond arrival that also matches 20 random bits,
  which will not happen here. It is still keyed `(source, gmail_id)` everywhere, because the
  alternative is depending on the collision properties of a format Google documents nowhere. What is
  *not* probabilistic is the API being user-scoped: the wrong token 404s every time, which is the
  failure that actually needed fixing.
- **Corporate mailboxes are usually shut to every API, and the browser is the way in.** Measured on
  The corporate tenant, 2026-08-09: Exchange Online has **removed Basic auth** for IMAP, POP, EWS and ActiveSync, so
  those need OAuth and therefore an app registration and admin consent. Microsoft Graph needs the
  same. What remains is the session already in the owner's browser.
- **`npx` is not on `launchd`'s PATH, and neither is anything else from nvm or Homebrew.** The agent
  gets `/usr/bin:/bin:/usr/sbin:/sbin`. `node` is named absolutely for this reason; the
  Outlook source spawns `npx @playwright/mcp`, so `deployment/launchd/install.sh` resolves npx and
  writes its directory into the plist's `EnvironmentVariables/PATH`. Symptom if it regresses: the
  browser source alone reports itself down while every Gmail mailbox keeps working.
- **Chrome 136+ ignores `--remote-debugging-port` on the default profile**, and a copied profile
  cannot decrypt its own cookies because a non-standard data directory uses a different key. This is
  deliberate anti-malware behaviour. So Playwright cannot attach to a signed-in browser; only an
  *extension* can, which is why this uses Microsoft's official Playwright Extension and drives it
  over MCP. MCP is JSON-RPC — **an MCP client is an ordinary program, no model involved.**
- **Do not lift the session's bearer token — yet.** OWA authenticates its own JSON endpoints with
  `Authorization: Bearer`, not cookies, and that token carries `Mail.Send`, `Files.ReadWrite.All` and
  more. Replaying it is the tidier implementation and is behaviourally indistinguishable from token
  theft, which is what endpoint security is tuned to catch — so the consequence of being wrong lands
  on the owner at work rather than on the code.

  **This is now a gated decision rather than a closed one.** The owner's call, 2026-08-09: the DOM
  parser cost eight defects in an afternoon, and if it starts churning again the answer is to pull
  the ripcord rather than keep patching. `docs/NEXT.md` task **P** holds the argument, and — the part
  that matters — a **tripwire**, so it is pulled on evidence and not on a bad afternoon: the next
  silent-data or phantom-empty defect that reaches the live service. `listNew` logs `owa.empty` with
  the row counts it actually saw for exactly this reason. Do not start **P** because the DOM feels
  fragile; do start it the moment that log line appears with `options > 0`.
- **A shut laptop is not news; a broken machine is.** A browser source fails two ways and only one is
  worth a DM. `McpError` carries which: `unreachable` (the server ran and found no browser — logged,
  counted, retried, silent) or `broken` (this machine cannot do the job until a human changes
  something — announced once, like a refused token). **The line is "did the server ever run", not
  "which file threw"**: a command that will not launch is a broken install, and classing it as a
  shut laptop meant the source went down under `launchd` for want of `npx` on the PATH and said
  nothing at all. Announcing every shut laptop would train the owner to ignore the one channel that
  has to work; staying quiet about a misconfiguration is how a mailbox goes unread for a week.
- **A browser reports nothing.** Gmail says *why* it failed with a status code; a DOM hands back an
  empty page whatever went wrong — not signed in, still loading, wrong tab, message deleted, app
  broken. Every inference from absence needs explicit disambiguation, or a cursor walks past mail
  nobody read. `owa.ts`'s `fetch` checks whether the app shell rendered before calling a message
  gone, for exactly this reason.
- **A source builds its own deep link, because only it can.** Gmail's is derivable from an address
  and a message id; Outlook's needs a mailbox URL `herald` never sees. `steward` writes `permalink`
  onto the entry — a corporate-tenant message handed a `mail.google.com` link opens "account temporarily
  unavailable". The field is optional in the contract only so entries spooled before it existed are
  not rejected on read.
- **Gmail deep links need `?authuser=<address>`, not `/u/<n>/`.** A numeric index means "whichever
  Google account this browser signed into first"; putting the address in the `/u/` slot instead
  returns Gmail's "account temporarily unavailable" page. Use `#all/<id>` so the link survives
  archiving.
- **typescript-eslint refuses TypeScript 7 outright**, which silently disables every type-aware rule
  including `no-floating-promises`. `typescript` is pinned to 6.x; see `eslint.config.js`.
- **`gmail.modify` is a restricted scope, and a 403 for a missing scope is not a 403 worth dying
  over.** Reading needs `gmail.readonly`; removing the `UNREAD` label needs `gmail.modify`, which
  requires re-consent through the unverified-app screen. The trap is downstream: a 403 that is not
  pacing classifies as `fatal`, `main.ts` exits 1 on a fatal, and `launchd` restarts it — so wiring
  a write naively stops mail being *classified* because it could not mark something read. `markRead`
  returns `marked | gone | denied` instead, and a denied request stays queued so the backlog drains
  itself once the scope arrives.
- **Gmail publishes no pacing header.** It paces by refusing — a 429, or a 403 with a rate-limit
  reason. A 403 for any other reason is a real failure and must not be confused for one.
