# What is left

This is the pick-up list: each task says what it is, why it is not done, and what "done" looks like.
Read [`SPEC.md`](../SPEC.md) and [`CLAUDE.md`](../CLAUDE.md) first — this file assumes both.

## Pick up B, and read M's failures first.

**If you have just been handed this file:** everything `SPEC.md` promises is built and running, and
`steward` now watches **five Gmail mailboxes and one corporate Outlook mailbox** — the second through
a browser, because the corporate tenant has no API this system may use (**M**, 2026-08-09). Each is read on its own
cron, from every cycle down to once a day (**R**, 2026-08-10).

**There is no obvious next feature, and that is the point.** What is left is judgement, and **B** is
how it accumulates: decide whether `gemma4:12b` sorts mail well enough to trust, by judging real
classifications until the hard cases arrive. **L** is blocked on *disagreements* and every judgement
so far has agreed with the model, so nothing improves until something is found to be wrong. It is not
busywork — it is the only task here that unblocks another.

**S**, `clerk`, is built (2026-10-11): action items out of recorded meetings, posted by `herald`.

**Read `## M`'s first section before touching any browser-driven code.** Wiring and running it found
eight defects, and three of them were the same mistake in three different places: reading a page at a
single instant and believing what it said. One of them reported a mailbox holding nine unread as
empty — twice, because the first fix was wrong too. None were in the page logic that had been proved
by hand.

**Also worth doing, and small:** `steward` dying is still silent (**H** built the channel, nothing
uses it for this), and **A**'s reboot has never been tested. **Q** is the other small one, and the
most useful: marking read everything a review touched, which is what finally makes **B** pay rent.

**And one task that must not be started on a hunch.** **P** replaces the Outlook DOM parsing with
OWA's JSON endpoints by lifting the session's bearer token. It is written down, argued out, and
**gated on a tripwire** — the next silent-data or phantom-empty defect that reaches the live service.
The owner's instruction is to pull it the moment the parser starts churning again, and not before.

**One thing M left behind:** the Outlook source has never had a message worth announcing. All nine
of its unread classified `never`, so `herald` has never said a word about the corporate mailbox. That half is unproved
live and there is nothing to build for it — it proves itself the first time a real one arrives.

**A composer stall was found and fixed the same day.** Worth reading before touching ADR 0004.

`herald` asked the model for JSON without enforcing it — ADR 0004's trade, and a good one — and on
2026-08-09 the model wrote something unparseable for one message. The entry deferred, which is
correct. What was not correct is that it deferred **identically, ~17 times over 18 minutes**, and
freed itself only when unrelated mail arrived and changed the batch.

The reason is worth keeping: **at `temperature: 0` the seed does nothing.** Greedy decoding takes
the argmax at every step, so there is no sampling for a seed to steer — measured on `gemma4:12b`,
three different seeds, byte-identical output; at `temperature: 1` the same seeds diverge. So "retry
next poll" was never a retry at all. It was the same call.

The fix is a **fallback, not a reversal of ADR 0004**: the first attempt is still unconstrained and
cheap, and only a failed parse re-asks with `format`, whose grammar cannot emit invalid JSON. The
tax the ADR measured is real and is now paid once after a failure rather than on every composition.
Raising the temperature instead was considered and rejected — it re-rolls the dice, where the
grammar cannot lose. Second failure gives up and leaves the entry queued. `compose.ts`, and
`fake-ollama.ts` is the `Bun.serve` fake the three tests drive it through.

**Why G came first, set by the owner on 2026-08-09.** **J** and **K** both multiply *judgements*,
and **B** was stalled at 12 of them because judging was a chore. Adding sources before review was
cheap would have made the bottleneck worse in the dimension already failing. That is now done, and
**B is unblocked rather than finished** — it still needs hard cases, which still only arrive with
time.

Two gaps still have no owner: **A**'s reboot has never been tested, and `steward` failing outright is
still silent even though **H** built the channel that would announce it.

**One new source is written down and not started: O, Webex.** Unlike the corporate Outlook it has a real API
open to an ordinary user token, proved live on 2026-08-09 against 59 rooms — so it is the *easy* kind
of `Mailbox`, a library call like Gmail. The access is settled and written down. What is not settled
is what a chat "message" even is, and the volume is the reason to think before building: at ~11s a
classification, 59 rooms is a different order of magnitude from ~20 mail a day, and every one becomes
a span someone is meant to judge. That is the bottleneck **G** was ordered before **J** and **K** to
protect. Read **O** before assuming this is just another mailbox.

**MVP is reached, and passed.** All four piles do what `SPEC.md` says they do, and `steward` now
watches a kind of source the spec never anticipated — a mailbox with no API, read through the owner's
own browser. Nothing is missing that the spec promises.

Each task is a letter, lettered in the order they were thought of. Listed here in the order to do
them, which is not the same thing:

| | What it is | Where it stands |
|---|---|---|
| **D** | Actually mark mail read in Gmail | **Done 2026-08-09** — scope granted, write proved against the real mailbox |
| **B** | Decide whether `gemma4:12b` sorts mail well enough to trust, by judging real classifications until the hard cases arrive | A standing loop, not a task to finish. Do it as mail arrives |
| **F** | Rotate the log files, which grow without bound at roughly 250KB a day | **Done 2026-08-09** — installed and proved with a forced rotation |
| **G** | Review by talking to an agent rather than clicking through Phoenix | **Done 2026-08-09** — `deployment/phoenix/review.ts`, protocol in `REVIEWING.md` |
| **J** | Watch more than one mailbox | **Done 2026-08-09** — one `steward`, N tokens, addresses resolved from Gmail. Proved live with five real mailboxes end to end, across three Google domains: classified, announced, and marked read by the right account |
| **K** | Send announcements somewhere besides Discord — target deliberately unnamed | **Done 2026-10-24** — every pile is copied to a self-hosted ntfy topic (`MirroredNotifier`). The decision, the owner's: Discord stays primary and alone decides read state; the ntfy copy is best effort, logged as `mirror.failed` and never retried. Each notification carries an Acknowledge button that clears it on every device. Revisit read state if ntfy ever replaces Discord |
| **Q** | Mark read everything a human reviewed, whatever they decided | The owner's, 2026-08-09. Reviewing already means a human read it, so read state should follow *that* as well as delivery. Also the first thing that ever made **B** pay rent |
| **P** | Replace the DOM with OWA's JSON endpoints, using the session's bearer token | **Deliberately not started, and gated.** The owner's decision on 2026-08-09: the parachute, pulled the next time the parser goes unstable. The trigger is written down so it is not a mood |
| **N** | Give calendar invitations a sender | **Done 2026-08-09, by fixing something else.** It was never a calendar problem: the row carries `alex.rivera@corp.example` in `title` like any other. `fetch` was reading before the list re-rendered, and the retry that fixed that resolved all four. 8 of 8 corporate senders correct |
| **O** | Watch Webex, so work chat is triaged like work mail | **Written down, not started.** A third `Mailbox`, the easy kind — real API, ordinary user token, proved live against 59 rooms on 2026-08-09. The access is settled; what a chat "message" *is* is not, and the volume could swamp **B** the way **G** was ordered to prevent |
| **L** | Turn the judgements reviewing produces into a better classifier and a better `herald` | **Written down, not started.** *How* is deliberately undecided; that it is a task rather than an assumption is the point. Waiting on disagreements, which is **B**'s job to find |
| **M** | Watch a corporate Outlook mailbox, through the browser, because it has no API we may use | **Done 2026-08-09** — wired and live, on a 30-minute beat, 27 tests against a real DOM. Wiring and running it found eight defects; three were the same mistake, reading a page at a single instant |
| **R** | Let each mailbox be read at its own rate, because they are not equally worth a minute | **Done 2026-08-10** — a cron per mailbox. Live, all six windowed to waking hours on 2026-08-17: the corporate mailbox four times a weekday (`0 7,11,15,18 * * 1-5`, narrowed from hourly), one personal Gmail hourly 5am–8pm, one four times a day, two once a day at 5am, the work inbox every cycle but only 5am–8pm |
| **A** | Keep both services running unattended, so mail is announced without anyone opening a terminal | **Done** — but the machine has never been rebooted to prove it survives one |
| **C** | Send the `day` and `week` piles on a schedule instead of letting them sit unsent | **Done 2026-08-09** |
| **E** | Phoenix, so there is somewhere to look at what the model decided and say whether it was right | **Done** |
| **I** | Stop `steward` paying a cost `herald` had just stopped paying | **Done 2026-08-09** — and it turned out not to be the cost anyone expected |
| **H** | Say out loud when the models are down, instead of only logging it | **Done 2026-08-09** |

**What I found, since it changes what B is weighing.** Classification was **52.6 seconds** a message,
not the ~35 the rest of this file used to say, and it is now **11.0**. But the saving was not the
grammar `herald` dropped — it was **thinking**, left on since slice 1. `format` costs the classifier
1.4s, because the tax is per token written and a verdict plus one sentence is about thirty of them.
So B is choosing between models that cost ~11s each, not ~35s, and the case for switching away from
`gemma4:12b` on cost is weaker than it looked. The numbers are under **I** below.

**B is not in the numbered order because it cannot be finished**, only accumulated. It needs hard
cases to arrive in a real inbox. Judge them as they land; do not wait on it.

**Running right now**, and expected to still be running: both `launchd` agents
(`launchctl list | grep r2.mailroom`), Phoenix (`docker ps`, port 6784), and log rotation
(`/etc/newsyslog.d/mailroom.conf`). If mail is not being announced, suspect those before
suspecting the code — **A** records that the reboot path was never tested.

State as of end of **2026-08-09**: every slice `SPEC.md` describes is built and running unattended
against the real inbox — sorting, digests, announcements and mark-read, with the model's health
announced and its judgements reviewable by voice.

- **57 decisions across six mailboxes** — nine of them the corporate mailbox's, every one `never`, and 20 marked read
  for real (19 in Gmail, one in Outlook). 48 across five mailboxes. Three Google domains — two personal, `work.example` and `work-sandbox.example` — and neither Workspace account needed admin approval. All carry a `source` as of J's
  migration, and it is the address Gmail itself reported for the token — verified live, in that
  `steward` resumed from the migrated cursor without resyncing.
- **26 spans judged, none waiting** — `steward` 22 of 22, `herald` 4 of 4. That was 12 and 0 at the
  start of the day; **G** is why the rest happened.
- Every classification judgement still **agrees** with the model, on mail easy enough that agreement
  proves little. The two `wording` judgements are the first that carry a correction: `herald` is
  wordier than the owner wants. A third of those is a prompt change.
- **No `day` or `week` mail has ever been classified**, so the digest path is proven against fixtures
  and the live model but never against a real pile. It will prove itself the first time something
  lands there; there is nothing to build.

---

## A — Keep it running (`deployment/launchd/`) — done, reboot untested by choice

`deployment/launchd/` holds a plist per service and `install.sh`. The plists are templates:
`__REPO__`, `__NODE__` and `__LOGS__` are substituted at install time, because absolute paths that
work on one machine are the wrong thing to commit. Re-running `install.sh` is the upgrade path — it
boots the old definition out first, so it replaces rather than errors.

Both were bootstrapped on 2026-08-08 and the whole loop ran unattended: `steward` classified new
mail `now`, spooled it, `herald` DMed it, and `steward` drained the mark-read request on its next
cycle. `KeepAlive` is verified — `kill -9` on `herald` brought it back 59 seconds later under a new
pid, appending to the same log rather than truncating it.

**The reboot was never tested.** The owner chose to trust it rather than restart the machine. That
is the one line of the done-test with no evidence behind it, so if the services are ever missing
after a boot, start by suspecting this rather than the code.

Logs are `~/Library/Logs/mailroom/{steward,herald}.log`, stdout and stderr to the same file so
an uncaught throw keeps its place in the sequence.

Notes on the shape, each of which cost something to find:

- `node` is not on `launchd`'s default `PATH`, so `install.sh` resolves it and writes it in absolute.
- `WorkingDirectory` must be the repo root — not only because `QUEUE_ROOT` and `STEWARD_DB` default
  to relative paths, but because **the plists pass `--env-file=.env`, relative to the working directory**. Get it wrong
  and the service exits at once, saying `.env` was not found.
- `ThrottleInterval` is 60, not the default 10. `main.ts` exits 1 on a fatal, and a dead refresh
  token is fatal on every attempt, so the default would restart it six times a minute forever.

Log rotation is not part of this and has its own entry — see **F**.

**Done when:** the machine reboots and mail still gets announced without anyone touching a terminal.

---

## B — Decide whether the classifier is good enough to trust — a standing loop, not a task

`gemma4:12b` was a reasoned guess, and what it costs is now measured properly. **~11 seconds per real
message**, so a full 50-message cycle is about 9 minutes.

Both earlier figures in this file were wrong, and in opposite directions — the ~60s was a guess, and
the ~35s that replaced it was timed against a service that was spending most of its time thinking.
Timed over 16 real messages on 2026-08-09 (**I**), the old setting was **52.6s** and the new one is
**11.0s**. Reason from 11, and note how little of it is the answer: 4.1s of writing against a mean
of 1434 prompt tokens read, so most of the call is the model getting through the email. A smaller
model saves less than the ratio of their sizes suggests.

The tooling is no longer what blocks this — the review surface exists, and every classification is
one span with a `correct bucket` annotation waiting on it. See [`REVIEWING.md`](REVIEWING.md). What
blocks it is **evidence**. As of 2026-08-15 there are **71 classification judgements and nine
disagreements**, at 87.3% agreement — the first evidence with a gradient in it. Every one of the nine
runs the same way, `never` upward: five to `day`, two to `week`, one to `now`, plus one `day` to
`now`. **Nothing was over-escalated.** A classifier whose only error is being too quiet is a prompt
missing a rule, not a model at its ceiling, and that is what the 2026-08-15 prompt change acted on.

**It is still not enough to answer this task.** `day` and `week` hold seven labels between them, and
those two are the whole noisy-versus-silent question. What is short is the tail, not the total —
judge every `day` and `week` the model emits before judging another marketing `never`, of which
there are already 42. The work mailboxes are the other hole: `you@work.example` is 197
spans with 6 judged, and the corporate Outlook mailbox is 25 spans with none at all.
**G removed the friction, not the wait:** recording a verdict now costs a spoken sentence, and the
hard cases still only arrive with time. The verdicts worth
having are the hard ones — a real person's message that could be `now` or `day`, a notification
about something the owner actually operates — and those only arrive with time.

Rules earned from real mail and now in the prompt: self-triggered mail (sign-in links, one-time
codes) is `now`; money actually moving is `now` while a bank's scheduled daily digest is `never`.
Four more were added on 2026-08-15, one per shape the nine disagreements took — a receipt is money
moving and not "already settled", an expiring credential is `now`, a service you hold an account
with is not `never`, and a paid membership platform posting on a creator's behalf is `day`.

**Measured, not assumed — and the measurement is worth less than it looks.** Re-scoring all 71
judgements went **62/71 (87.3%) to 71/71**, with all five live classifier tests still passing,
including the bank-digest carve-out that the account-relationship rule was the obvious threat to.

**Read that 100% as fitting, not accuracy.** It took three passes, and the middle one is the lesson:
after the first, the score was 62/71 again — nine fixed and nine freshly broken, all by one rule that
was too broad. "A service you hold an account with is not `never`" escalated a a learning site sale, three
GitHub pull-request threads and a Microsoft feature pitch. Each needed a clause carving it back out.
A partial re-score of 23 had shown zero regressions and was simply wrong; **only the full set catches
an over-broad rule**, because the damage lands in the agreements, not the disagreements.

So the next unseen batch is the real test, and there is a cheap way to make it honest: judge a fresh
chunk **before** reading this section, then score it. Everything above was tuned against the labels
it was scored on.

Two things the re-score wanted and this repo does not have. The scorer itself was a throwaway script
against Phoenix's GraphQL — it reads `input.value` off each judged span, replays it through
`OllamaClassifier` with no tracer, and diffs against the human label. That is **L**'s missing eval
harness in about eighty lines, and it is not committed. And the classifier reads its prompt per call
(`classify.ts:206`), so editing a prompt mid-run silently splits a batch across two versions.

**`../r2-pa-corpus/` is not the answer, despite what this file used to say.** Its 286 rows are
r2-pa's `urgent`/`normal`/`low` taxonomy with 100 human-corrected labels, and this project sorts
into four buckets — `never` has no counterpart at all, and `low → week` versus `low → never` is
precisely the distinction that decides whether this thing is noisy or silent. The owner has since
called that project deprecated. Label fresh from real mail instead; leave the corpus alone.

**Done when:** there is a measured reason to keep `gemma4:12b` or switch, not a guess.

---

## C — Digests, so `day` and `week` stop piling up (slice 2) — done 2026-08-09

All four piles are delivered. `runCycle` no longer has a `BUCKET = "now"` in it; all three buckets go
through one drain, and what differs is only when it fires and how many entries reach the model at
once. That is `SPEC.md`'s "statistical, not structural" taken literally — the alternative, a second
digest path beside the `now` one, would have been two things to keep in step forever.

**`now` output is byte-identical to what it was.** The emoji doubles as the bullet and the model
leaves the framing sentence empty for a lone email, so a batch of one renders exactly as before.
That property is what makes the unification safe, and it is asserted rather than assumed.

Config is `DIGEST_DAY_AT` and `DIGEST_WEEK_AT` — local wall clock, comma-separated, `"08:00"` daily
or `"Mon 08:00"` weekly. Two delivery times each by default: morning covers overnight, evening covers
the day. They collide on Monday morning and send two messages back to back, which is correct, because
a Monday morning has both a day pile and a week pile.

Notes on the shape, each of which cost something to find:

- **A boundary needs to be written down, and the queue cannot stand in for it.** The clever version
  infers "already sent" from the pile being empty. That works right up until a boundary is allowed to
  say "nothing to report" — then an empty pile is ambiguous, and 08:01 looks exactly like 08:00.
  `digest_runs` holds one row per bucket, written **only after the pile actually went out**, so a
  model outage at 08:00 retries on the next poll rather than waiting until 17:00.
- **Local wall clock needs nothing added to the plists.** Measured 2026-08-08: the running services
  carry no `TZ`, and `env -i bun` still resolves `America/Chicago` from `/etc/localtime`. `setHours`
  and `setDate` then survive the clocks changing, because both work in wall-clock terms. The one
  shape that breaks is a schedule inside the hour that does not exist on the spring-forward morning;
  nothing is scheduled near it.
- **Messages split on rendered length, never on a count.** An item's length is unknown until the
  model has written it, and the only real ceiling is Discord's 2000 characters. A Gmail permalink is
  86 characters before the sentence, so a fixed "20 per message" would have been wrong by half.
- **An entry the model leaves out stays queued.** It was never announced, so clearing it would lose
  it. Only the entries a message actually covered are marked read and deleted.
- **Digests were dying at six emails, and the batch size was not why.** With `stream: false` Ollama
  sends nothing until the whole answer exists, so a long call is an idle connection and the client
  drops it — 286s, `The operation timed out`, on work that needed ~590s. It fails at *six* and
  succeeds at *one*, which reads exactly like a size limit and is not one. `stream: true` fixes it
  outright and removes the timeout constant entirely. See `CLAUDE.md`.
- **Found on the way past, and fixed: an empty `PHOENIX_OTLP_ENDPOINT` killed both services at
  boot.** `.env.example` said emptying it turns tracing off; an empty string is not an absent one,
  so it reached the OTLP exporter and died with `Could not parse user-provided export URL: ''`.
  Nobody had hit it because everyone deletes the line instead of blanking it. Both configs now read
  blank as absent, which is what `number()` in the same files always did.
- **Composing was 25× slower than it needed to be, and none of it was the model.** Argued out in
  full, with the numbers, in [ADR 0004](adr/0004-ask-for-json-rather-than-constraining-it.md).
  Chasing the digest timeout turned up three settings, each measured on `gemma4:12b`, worth
  **188s → 6s** on a three-email composition together:
  - **`format` was 96% of the wall clock.** 8s of prompt and decode inside a 188s call. Ollama
    compiles the Zod schema into a grammar, and every `min`/`max` becomes a chained repetition that
    llama.cpp's own notes warn "may result in extremely slow sampling". The fix is to ask for JSON
    in the prompt and keep Zod for parsing. Overhead scales with model size — 0.083s per token on
    `e2b`, 1.57s on the 12b — so it hides while prototyping.
  - **Thinking was on and nobody had turned it off.** 2445 tokens of deliberation for 73 tokens of
    answer. `think: false`.
  - **`stream: true`**, as above.

  Measured after, with the real composer: one email **7.4s** (was 75.7s), six **21.6s** (was
  586.9s), ten **25.3s** with all ten covered. The tenth email adds under a second.
- **`MAX_BATCH` is 10, and time is no longer why.** The per-email cost collapsed to under a second,
  so batching is now something to want rather than ration. What bounds it is prompt size and the
  odds of a clean parse without a grammar. The earlier ~102s per email is a pre-fix number and is
  not worth reasoning from.
- **A single email gets no header, and that is enforced in code.** Under the grammar the model
  reliably left it empty when asked; without one it writes a header anyway. A sentence framing one
  sentence is that sentence twice, and this is what keeps `now` output identical to what it was.

**Left owing:** no `day` or `week` mail has been classified yet, so this has run against fixtures and
the live model but never against a real pile. **H**, the other debt, was paid on 2026-08-09.

**Done when:** a day boundary produces one message covering the day's pile. ✅

---

## D — Actually mark mail read (slice 4) — done 2026-08-09

`herald` writes mark-read requests and `steward` drains and records them, but **nothing calls Gmail**.
The whole return path is exercised except its last inch.

**No longer gated on B.** This file used to say it was — "a week of watching the classifier get
buckets right" — and the owner lifted that on 2026-08-09. The reasoning holds up: read state follows
*delivery*, not classification, so the only mail that ever gets marked read is mail you were already
told about. A wrong verdict sends something to the wrong pile or to `never`; it cannot mark unseen
mail as read, because `never` is never queued and nothing else marks anything. The residual risk is
smaller than the old wording implied — a notification you skimmed past is now also marked read.

The real hurdle was never B. It is the scope — and it still is. **The code landed on 2026-08-09 and
is running; what is outstanding is a consent screen, which is a human step.**

`GmailMailbox.markRead` calls `users.messages.modify` with `removeLabelIds: ["UNREAD"]` — the one
write this system makes, from the one component that holds credentials. `drainMarkRead` calls it
before recording anything, so "recorded" and "marked read" can no longer disagree.

**It ships in a state where it is refused, on purpose.** The token still carries `gmail.readonly`, so
every write comes back 403. That must not be fatal, and this is the part worth understanding before
touching it: a 403 maps to `fatal`, `main.ts` exits 1 on a fatal, and `launchd` restarts it — so the
naive version stops mail being *classified* because it could not mark something read, trading the
whole system for its last inch. `markRead` therefore returns an outcome rather than throwing:

| | what happens | why |
|---|---|---|
| `marked` | recorded, request deleted | the normal path |
| `gone` | request deleted, nothing recorded | the message no longer exists, so no retry can ever work — this is the loop r2-pa wedged itself in |
| `denied` | **request kept**, one log line per process start | the scope is missing; keeping it means the backlog drains by itself the moment consent is given |
| paced / unwell | raises, cycle backs off, request kept | Gmail is asking us to slow down, which is not the same as refusing |

So the queue is the migration: every message announced between now and consent accumulates a
pending request, and they all complete on the first cycle after a modify-scoped token is in place.
Watch `markReadDenied` in the cycle log, or `ls queue/mark-read/`.

**The scope was granted on 2026-08-09 and the write is proved.** `bun run
deployment/oauth/consent.ts` mints a token and writes it into `.env`; the procedure, the three
consent screens and the traps are [`CREDENTIALS.md`](CREDENTIALS.md). That script exists because
the first token was made by hand with nothing written down, which made this task start with
archaeology.

**Worth knowing what was granted.** Removing one label requires `gmail.modify`, and Google describes
that as "Read, compose, and send emails" — there is no narrower scope, because `gmail.labels` covers
label *definitions* rather than which labels a message carries. So the credential can now do more
than the code does; `markRead` is the only write in the repo and passes `removeLabelIds: ["UNREAD"]`
and nothing else. Permanent deletion is not included in the scope at all.

**Done when:** mail announced by `herald` shows as read in Gmail, and only then. ✅ Proved on
2026-08-09 against the real mailbox: of the four messages `herald` had announced, three were already
read by hand and one — a `Security alert` — was still unread, so it was the honest subject. `markRead`
returned `marked`, `UNREAD` went away, and `CATEGORY_UPDATES` and `INBOX` were left untouched.

An already-announced message is the only kind it is legitimate to test this on, which is the same
property the design rests on: read state follows delivery, so nothing the owner has not been told
about can ever be marked read.

---

## E — Tracing and the review surface — done

Resolved in the ADR's favour on 2026-08-08: `SPEC.md` dropped Phoenix from its slice 1 exclusions
rather than ADR 0002 being amended. Judging the classifier is the next thing that matters, and it
cannot be done without somewhere to look.

Phoenix runs from [`deployment/phoenix/compose.yaml`](../deployment/phoenix/compose.yaml) on **6784**
— not the default 6006, so it cannot be confused with a Phoenix started by hand for something else.
Both services emit one OpenInference LLM span per model call, `classify` and `compose`, into a
project named for the service that produced it. How to actually use it is
[`REVIEWING.md`](REVIEWING.md).

Things that were true only once measured, and would each have cost an afternoon:

- **Phoenix rejects OTLP as JSON with a 415.** Use `@opentelemetry/exporter-trace-otlp-proto`. The
  HTTP/JSON exporter is the more obvious package, installs cleanly, and never delivers a span.
- **The OTel SDK works under Bun 1.3.11** — verified end to end, a span sent and read back out of
  Phoenix's API. No auto-instrumentation is used, which is the part with the shaky record under Bun
  and also the part we do not need.
- **Phoenix's SQLite goes to a temp folder unless `PHOENIX_WORKING_DIR` is set**, so annotations
  would not survive a restart. It is bind-mounted to `data/phoenix/` — beside the services' own
  databases, visible and copyable without knowing anything about Docker, and not removable by a
  stray `compose down -v`.
- **Tracing is optional in both services.** Unset `PHOENIX_OTLP_ENDPOINT` and they announce mail
  exactly as before. The review surface has its own uptime and must never be able to stop the mail.
- **Annotation configs attach to a project and nothing finer**, which is why there are two projects
  rather than one. Phoenix cannot rename a project — neither the REST `PUT` nor the `patchProject`
  mutation takes a name — but `transferTracesToProject` moves traces between projects and carries
  their annotations, which is how the original single project was split without losing judgements.
- **Sessions are how the two projects are correlated, and the OpenTelemetry answers do not work.**
  Both services set `session.id` to the Gmail message id; Phoenix resolves a session by that id
  with no project filter, so one session holds traces from both projects. Verified by emitting into
  two throwaway projects and reading back `numTraces=2`.

  The two things to reach for first both fail here, so do not spend the afternoon again:
  **span links**, the OpenTelemetry mechanism built for exactly this queue-decoupled shape, are not
  in Phoenix at all — no table, no model field, nothing in its source. And **propagating trace
  context** through the queue would unify them into one trace, but `trace_id` is globally unique and
  a span joining an existing trace inherits *that trace's* project — Phoenix's own comment says
  "the project_name parameter is ignored for existing traces". Herald's spans would land in
  `steward` where the `wording` config does not exist, silently collapsing the split.

Still open: `restart: unless-stopped` only brings Phoenix back on boot if Docker itself starts at
login, which is unverified — the same gap as A's untested reboot.

---

## F — Rotate the logs — done 2026-08-09

Nothing bounds `~/Library/Logs/mailroom/{steward,herald}.log`. `steward` writes one JSON line
per 60-second cycle, roughly 250KB a day, so this is slow-moving rather than urgent — but it never
stops.

**`newsyslog` alone will not do it, and will look like it did.** Measured 2026-08-08: `launchd`
opens `StandardOutPath` and hands the descriptor to the child, and that descriptor follows the
*inode*. A throwaway agent writing once a second kept writing into the renamed file after a `mv`,
and no new file appeared at the original path. A plain `newsyslog` entry would therefore rotate the
log while the service carried on filling the rotated copy, and the live log would sit at zero bytes
looking healthy.

The shape that works, and what was built: each service writes a pid file (`data/<service>.pid`,
`claimPidFile` in its `main.ts`) and the `newsyslog` entry names that pid file and signal 15. The
service dies, `KeepAlive` restarts it, `launchd` opens the new file.

`deployment/newsyslog/` holds the conf as a template — same substitution approach as the plists —
and its own `install.sh`, kept separate from the launchd one because this is the only part of the
deployment needing root, and making the whole install ask for a password is the worse trade.

Two details that will bite whoever edits the conf:

- **`owner:group` is not optional.** `newsyslog` runs as root, so without it the replacement log is
  created `root:wheel`, `launchd` (running as the user) then cannot open `StandardOutPath`, and the
  service dies on every restart. Rotation that kills the thing it rotates is worse than none.
- **Signal 15, not the default.** Omitting the signal number sends `SIGHUP`, which neither service
  handles.
- **The pid file is removed on the way out**, on `exit` and via an explicit `SIGTERM` handler —
  without the latter, SIGTERM terminates without running the handler. A stale pid file outlives its
  process, pids are reused, and `newsyslog` runs as root, so the failure mode is signalling
  something else entirely.

Rotation is at **1MB, keeping 7 gzipped** — roughly a month at 250KB/day. macOS runs `newsyslog`
every 30 minutes from `com.apple.newsyslog`, so nothing further is scheduled.

**Done when:** the log files stop growing without bound, and a rotation demonstrably leaves the live
log being written to — not just present. ✅ Both halves proved on 2026-08-09.

Forced with `sudo newsyslog -F -v -f /etc/newsyslog.d/mailroom.conf` against a 260KB
`steward.log`. It reported `Notified daemon pid 26201`, which was exactly the pid `steward` had
published, rotated the file to `steward.log.0.gz` (872 lines, ending on `newsyslog`'s own turnover
marker), and both services came back under new pids that matched their rewritten pid files.

**The live log then grew — 573 bytes to 840 across a poll** — which is the assertion that matters
and the one a plain `newsyslog` rule would have failed while looking identical: present, correctly
sized, and receiving nothing.

---

## G — Review by talking, instead of by clicking — done 2026-08-09

The owner's idea, and the sharpest answer yet to the friction [ADR 0002](adr/0002-phoenix-over-a-bespoke-review-ui.md)
said to wait for. Reviewing in Phoenix means reading a span, deciding, finding the control, clicking
a label, typing a reason — per message. The deciding is the only part that needs a human.

The shape: an agent reads the unreviewed spans out, the owner answers out loud — voice to text, one
rambling sentence per message — and the agent turns that into `POST /v1/span_annotations`, label and
explanation both. Phoenix stays the store and the ADR stands; only the input method changes, which
is why this is not the bespoke UI the ADR argued against.

Worth noting it is **not specific to mail**. Every future thing this system watches will produce
judgements that need the same treatment, so this belongs to mailroom as a whole rather than to
`steward`. That is also the argument for not building it yet: one source is a thin case to design
against, and the ADR's point stands — the requirements are only known after real use.

Everything it needs already exists: the annotation API takes label and explanation, spans are
filterable to exactly the unreviewed set (see [`REVIEWING.md`](REVIEWING.md)), and `correct bucket`
is already the four-way label rather than a thumbs.

**Built as `deployment/phoenix/review.ts`** — `list` and `annotate`, nothing else. The protocol for
a session, and who runs what, is in [`REVIEWING.md`](REVIEWING.md).

**Two things only real use could have found**, both fixed in the first session:

- **A flat list splits a message in half.** A message produces up to two judgements — bucket and
  wording — in two different projects, so listing by time asks about a sentence four items after
  its bucket was decided. `session.id` groups them, which is the correlation ADR 0002 built and
  nothing had yet used.
- **Failed calls looked exactly like work.** Testing **H** left four `status=ERROR` classifications
  of one message, and a span where the model never answered has no verdict to judge.

**And two the owner found by running it himself.** It printed raw JSON, so the agent hand-formatted
every batch differently and no two rounds looked alike — which reads as undeterministic because it
was. `list` now prints one plain-text rendering for both audiences, with `--json` as the opt-in.
Then, mid-review: *"I'm not seeing the body of the email, so I can't actually give full feedback."*
The body was in the span all along; it had been left out as "long and identical every time", which
was true of the *system* prompt and not of the mail. One verdict was recorded before the fix and
says so in its own explanation.

**What was deliberately not fixed:** the same message appears twice where it was classified twice.
That is replayed mail from testing **H** and **D** — real spans, each needing its own annotation.
Collapsing them would have hidden how the data came to look the way it does, and the owner's call
was that a consequence of testing is not a defect.

**Done when:** a review session happens end to end without the owner touching the Phoenix UI, and the
annotations it wrote are indistinguishable from hand-made ones. ✅ Fourteen judgements were recorded
by voice on 2026-08-09, carrying `annotator_kind: HUMAN` and the owner's own phrasing, exactly like
the twelve clicked in by hand. **Both projects went to zero unreviewed** — `steward` 22 of 22,
`herald` 4 of 4 — from 12 and 0 that morning.

---

## J — Watch more than one mailbox — done 2026-08-09

One `steward` process, any number of Gmail mailboxes, one database, one queue, one `herald`, one
merged set of piles. Adding a mailbox is a `GOOGLE_REFRESH_TOKEN_<n>` in `.env` and a
`consent.ts` run — nothing else.

**The shape was the whole decision, and it was argued before any code.** Two `steward` processes
sharing a queue looked far cheaper and was the owner's instinct. It collapsed once three things were
settled: one merged digest, one database, one Phoenix project. Each of those *forces* the work the
two-process shape was meant to avoid — the account has to reach `herald` for the deep link, the
schema has to gain a source column for the review loop — so the shortcut ended up paying the full
price and getting two of everything as well. What genuinely was cheaper is a third shape nobody had
named: two stewards *and* two heralds, fully isolated. That is the one the merged-digest answer
ruled out.

**`source` is intrinsic, never configured.** For Gmail it is the address `users.getProfile` reports
for that token — the same call `resync` already made, so it costs nothing. Configuration names
*tokens*, numbered slots, and says nothing about which mailbox each opens. That is what makes it
impossible for config to disagree with reality, and it is why **`GMAIL_WEB_ACCOUNT` was deleted**
rather than multiplied: a deep link is now built from the entry that carries its own mailbox.

**What it cost, by file:**

| | |
|---|---|
| `contracts/src/index.ts` | `source` on `GmailEntry`, on `MarkReadRequest`, `about: "source"`, and a shared `sessionId` |
| `services/steward/src/db.ts` | `decisions` keyed `(source, gmail_id)`, `cursor` per source, `model_outage` generalised to `outage(kind, subject)` |
| `services/steward/src/cycle.ts` | a loop over mailboxes, each in its own `try`; mark-read filtered by source |
| `services/steward/src/gmail.ts` | `Mailbox.source()`, resolved lazily and cached; `GMAIL_USER` deleted |
| `services/steward/prompts/` | the default prompt is the default, `<address>.md` replaces it whole (`gmail.md`, renamed `email.md` by M) |
| `services/herald/src/compose.ts` | permalink from `entry.source`; digests grouped and headed by mailbox |

**Three failures this was built around, all silent, none of which crash anything:**

- **A mark-read request handed to the wrong token.** The Gmail API is user-scoped, so it 404s,
  `markRead` reports `gone`, and the request is deleted as "already gone" — read state lost with
  nothing said. A watcher now drains only its own `source` and **leaves foreign requests where they
  are** rather than dropping them. Tested, because a look would not have caught it.
- **One sick mailbox freezing the others.** A classifier failure ends that mailbox's turn only, and a
  refused token sets that mailbox aside and announces it once. Gmail faults no longer reach
  `runCycleSafely` at all; the process exits only for a real bug.
- **Phoenix merging two mailboxes into one review session.** `session.id` was the raw Gmail message
  id, and Phoenix looks a session up by id alone with no project *or* mailbox filter — so two
  mailboxes sharing an id would have shown one item carrying one message's classification and a
  different message's wording, and judging it would have annotated both. Now `<source>:<id>`, built
  by one shared function in `contracts` so the two services cannot drift apart.

**What the id investigation actually found**, since this file previously said otherwise: a Gmail
message id is `(arrival_ms << 20) | 20 random bits` — measured across all 20 real ids. It is *not*
namespaced per mailbox, and it is *not* meaningfully collision-prone either. The compound key is
cheap insurance against an undocumented format; the user-scoped API is the part that was genuinely
broken.

**Proved live with two mailboxes on 2026-08-09**, `you@personal.example` and
`you2@personal.example`. The second was consented into slot 2, resolved its own address from
its token, took its first scan in the same cycle as the first mailbox (`polled: 2`, `dead: 0`), and
had 8 messages classified — 3 `now`, 5 `never`. All four announcements were sent in one message and
all four mark-read requests drained **by the mailbox each belonged to**: `markReadDrained: 4`,
`markReadForeign: 0`, nothing rejected, no errors.

**One accidental datapoint worth keeping.** Two of those messages — one in each mailbox — arrived
**114 milliseconds apart**: `19fe73eb85b9e470` at 15:57:55.163 and `19fe73eb8cd3e16d` at
15:57:55.277. They share the first nine hex digits and differ only below that. That is the id
structure described above, seen in the wild on the first day of two mailboxes, and it is the clearest
argument for the compound key: nothing about a Gmail id keeps two mailboxes apart except the clock
and 20 random bits.

A work Google Workspace account may additionally need a domain admin to allow the OAuth client for
Gmail scopes — a different kind of blocker, and the reason the low-stakes account went first.
---

## K — Announce somewhere besides Discord — **start here**

The owner's, 2026-08-09. **The target is deliberately unnamed** — the point is that there should be
more than one, and which one is a decision the future can make. `SPEC.md` already anticipated this:
"a second sender behind `herald`'s interface".

**The plumbing is genuinely cheap.** `Notifier` in `services/herald/src/notify.ts` is one method,
`send(text)`, and `renderMessages` already takes its character limit as a parameter rather than
hardcoding Discord's 2000 — so a destination with a different ceiling costs nothing.

**What is not cheap is one decision, and it should be made before any code:** *what does "delivered"
mean when there are two destinations?* Read state follows delivery — `announce()` writes the
mark-read request once `send()` returns — so today the question cannot arise. With two destinations
it must be answered: if Discord succeeds and the other fails, is the mail marked read? Marking it
read on a partial delivery means the pile is cleared for a channel that never got it; requiring both
means one flaky destination stops mail being cleared anywhere. Neither is obviously right, which is
why this is the crux rather than a detail.

The second question is routing: today everything goes to one DM, so "which pile goes where" is a
policy that does not exist yet. It probably wants to be per-bucket rather than per-message.

**Done when:** the same pile reaches two destinations, and what happens to read state when only one
of them accepts it is a decision someone made on purpose rather than whatever fell out.

---

## O — Watch Webex, so work chat is triaged like work mail

The owner's, 2026-08-09, after a session spent proving the API by hand. **A third kind of `Mailbox`,
not a third service** — the rule from `CLAUDE.md` holds, and Webex is the easy kind: a library call
like Gmail, not a browser like Outlook. the corporate Webex has a real API and it is open to an ordinary
user token. That part is settled. What is not settled is everything about *what a chat message is*,
and that is where this task's risk lives.

**The access facts are proved, not assumed.** All of this was run live against the owner's real
account on 2026-08-09 — 59 rooms, real bodies returned.

- **The personal access token is a spike tool and nothing else.** `developer.webex.com` mints one on
  login; it is **12 hours** and has **no refresh token**, so `grant_type=refresh_token` does not
  apply to it. There is no endpoint that renews it — "refreshing" it means driving SSO in a browser
  twice a day. Use it to explore; never build on it.
- **An Integration is the credential this needs**, and it is the same shape as Gmail's: one browser
  consent, ever, then `POST https://webexapis.com/v1/access_token` with `grant_type=refresh_token`
  headless forever. Access token 14 days, refresh token 90 and **the 90 resets on every use**, so it
  never expires in practice. A Webex mailbox should be a `WEBEX_REFRESH_TOKEN_<n>` in `.env` beside
  `GOOGLE_REFRESH_TOKEN_<n>`, naming no address — `/v1/people/me` answers that, which keeps **J**'s
  rule that nothing names a mailbox its credentials do not open.
- **A bot token is the wrong credential and this is not a preference.** A bot is a separate identity
  and Cisco restricts it to messages where it is explicitly @mentioned, plus its own 1:1s. It can
  never see "my chat". Every websocket example in Cisco's docs uses one, which is why the docs read
  as more capable than they are here.
- **`GET /v1/rooms` → 59 (31 group, 28 direct). `GET /v1/messages?roomId=…` → real bodies, sender,
  timestamp.** No compliance scope was needed for the owner's own spaces. `spark-compliance:*` is
  for reading *other people's*, is admin-gated, and is not wanted.
- **There is no "all my messages" endpoint. `/v1/messages` requires a `roomId`.** This is the fact
  that shapes the whole design: a poll is N room calls, not one, and there is no single cursor —
  there are 59.
- **Webhooks need a publicly reachable HTTPS URL**, which a laptop does not have. Dead end without a
  tunnel, and a tunnel is a moving URL to re-register.
- **The websocket is Cisco's own escape hatch and avoids all of that** — `webex.messages.listen()`
  in the JS SDK, persistent connection, no public URL, no server.
- **The one thing that was NOT verified, and the design hinges on it:** every documented `listen()`
  example uses a bot token. Whether it fires for a **user** token was never tested. It should — it
  is the same Mercury device registration — but *test this first*, before designing anything. Eight
  lines and a valid token answers it. If it does not work, this task becomes polling 59 rooms and
  the cost section below is the whole problem.
- **Event payloads omit the message body.** A webhook gives an id and you fetch. Assume the
  websocket does the same — budget the extra call.
- **Check Control Hub before investing.** Admins can enumerate and revoke the underlying grant
  through the Authorizations API and can block integrations org-wide. If the client blocks them, this task
  is dead on arrival and finding that out costs one conversation.
- Cisco ships an official MCP server (`https://mcp.webexapis.com/mcp/webex-messaging`) which would
  skip most of the above — but it needs a Control Hub admin to provision it plus a `spark:mcp`
  scope. Not self-serve. Worth one ask.

**The decisions to make before writing code, in the order they bite:**

1. **What is the unit?** Mail has a subject and one sender; a room has neither. Classifying every
   message individually is almost certainly wrong — the unit is more likely *a room with unread in
   it*, which is also how a human reads chat. That choice changes the contract, the dedup key and
   what `herald` says.
2. **This could swamp B, and that is the real risk.** Classification is **~11 seconds a message**
   and the system currently handles ~20 mail decisions a day. Chat across 59 rooms is a different
   order of magnitude, and every one becomes a span someone is meant to judge. **G was deliberately
   ordered before J and K** so that adding sources did not worsen the bottleneck that was already
   failing — the same reasoning applies here and more sharply. A room-level unit, or an opt-in list
   of rooms, is probably how this stays sane. Decide it on purpose.
3. **Cursors are per-room.** `/v1/messages` takes `before`/`beforeMessage`; there is no account-wide
   `historyId`. 59 cursors is a schema decision, not an afterthought, and `decisions` is already
   keyed on `source` — a Webex `source` may need to be the room, not the account.
4. **Is there a read-state API?** Unverified. `herald` clears mail by writing to `queue/mark-read/`
   and `MarkReadRequest` carries a `source`; if Webex has no equivalent write, this source is
   read-only and the "clear on delivered" rule needs a different answer for it.
5. **`permalink` is the source's job** — a Webex deep link, built here, per the rule that only the
   source can build one. `steward` already writes the field.

**Done when:** one Webex account is watched beside the Gmail and Outlook mailboxes, the cycle cannot
tell which kind it is, something real is classified and announced, and the choice of unit — message
or room — is a decision someone made on purpose with the cost in front of them rather than whatever
fell out of the API's shape.

**Prior art in this repo:** `services/steward/src/gmail.ts` is the library-call `Mailbox` to copy;
`owa.ts` is the browser one and is *not* the model here. Fuller notes, including the dead ends
(encrypted local app store, no hybrid-calendar endpoint), are in basic-memory under
`projects/webex-calendar-sync/`.

---

## M — Wire the Outlook library into `steward` — done 2026-08-09

`steward` watches the corporate mailbox through the browser on a beat of its own — thirty minutes as shipped, hourly
since **R**, and four times a weekday inside working hours since 2026-08-17 — beside five Gmail
mailboxes, and
the cycle cannot tell the two kinds apart. Proved live: nine unread listed and classified, and one
message marked read in the real mailbox by `steward`'s own drain.

**Wiring it turned up eight defects and running it found most of them.** The library's page logic —
the part proved by hand — was fine. Everything that broke was at a seam nobody had run, and **three
of the eight were the same mistake in three different places**: reading a page at a single instant
and believing the answer. That is the generalisation worth keeping. A browser has no "ready"; every
absence is either "not yet" or "not ever", and the code has to say which it is asking about.

- **A mailbox reported nine unread as an empty inbox.** `listNew` waited for the message *list* to
  exist and read it immediately — but OWA is a single-page app, so navigating to a mailbox it is
  already showing leaves the old listbox in the DOM while the rows are swapped. An empty list read at
  that instant is indistinguishable from a quiet inbox. **This is the worst kind of bug this system
  can have**, and it survived a hand-proved library because a hand run never navigates twice in a
  second.

  **The first fix was wrong too, and only running it live showed that.** It waited a bounded moment
  for the row count to settle and then *believed* an empty list — so a cold tab that took longer than
  the window reported nine unread as none all over again. Deciding a mailbox is empty is not the
  settle window's job: the probe now says only "not ready" when it sees nothing, `waitFor` keeps
  asking until the real deadline, and only then is the mailbox shell consulted to tell "empty" from
  "never appeared" — the same question `fetch` has always asked before calling a message gone.
- **Every message was recorded as being from `(unknown sender)`.** Same mistake, third place:
  `fetch` waited for the message *body* and read the list row if it happened to be present. The list
  re-renders a moment behind the reading pane, so the row was there on a warm tab and absent on every
  cold one. It now waits for both, and falls back only after the deadline — at which point a missing
  row genuinely means the message is scrolled out of the virtualised list.
- **Three calendar invitations were recorded as being from `Fri 8/28/2026 10:30 AM - 11:15 AM`.**
  When a row has scrolled out of the virtualised list, `fetch` fell back to the reading pane's
  headings *in document order* — subject, then sender. An event's pane puts its recurrence exactly
  where a message's puts its sender. Same position-based inference as the security-banner bug, same
  silent failure: plausible text in the wrong field, on into the classifier and the database. The
  pane now supplies the subject only, and an unidentifiable sender says `(unknown sender)` rather
  than inventing one from layout.
- **The classifier was reading CSS.** A rendered Outlook message inlines a stylesheet, and stripping
  tags leaves its *contents* behind — 3.8k of body opening with several hundred characters of
  `.rps_d5d6 #x_outlook a {padding:0}`. `gmail.ts` had solved this years of work ago; `owa.ts` now
  uses the same `htmlToText` rather than a tag strip of its own. 3876 characters became 2400.
- **A `steward` configured with only an Outlook mailbox refused to start.** `authsFromEnv` threw when
  there were no Gmail tokens, which stopped being an error the moment a mailbox could be something
  other than Gmail. Whether there is *any* source is now `main`'s question, because only `main` sees
  both kinds.
- **Under `launchd` the source was down and said nothing.** `npx` is not on launchd's PATH — it lives
  wherever the machine's node does, under nvm here — so `spawn` failed with `Executable not found`
  and the browser source reported itself unreachable **forever, silently**, while the five Gmail
  mailboxes carried on. Two fixes, and the second is the interesting one: `install.sh` now resolves
  npx and writes its directory into the plist's `PATH`, exactly as it already did for `bun`; and
  **failing to launch the command is now `broken` rather than `unreachable`**, because a machine that
  cannot start the server will never fix itself, where a shut laptop will. The line is no longer
  "which file threw" but "did the server ever run".

**And one that is about the owner's machine rather than the mail.** The browser is borrowed, not
owned. Each turn opens an Outlook tab, and the extension opens a relay page of its own — and
**neither can ever be closed by a later run**, because the extension only exposes tabs belonging to
the connection that is live now. A leaked tab is leaked until a human closes it. So `disconnect`
closes both, the relay last because closing it severs the transport, and `main` calls it after every
cycle *and* on `SIGTERM` — which is not a nicety, it is how `newsyslog` ends this process on every
log rotation. Found by leaving eight tabs in the owner's Chrome.

### What it looks like now

| | |
|---|---|
| config | `OWA_URL_<n>` by prefix, exactly like `GOOGLE_REFRESH_TOKEN_<n>`; `OWA_POLL_CRON`, default `*/30 * * * *` (was `OWA_POLL_MINUTES` until **R**) |
| `Mailbox` | gained `label`, `beat` and `permalink(source, id)` — see below. `beat` was `minIntervalMs` until **R** |
| scheduling | `mailboxesDue` in `cycle.ts`; `main` owns the last-polled map and hands `runCycle` only the mailboxes due |
| faults | `McpError` carries `unreachable` (Chrome absent — logged, counted, never announced) or `broken` (page wrong — announced once, like a refused token) |
| tests | `owa.test.ts`, 27 of them, against a fake MCP client that runs the real page code on a real DOM |
| deployment | `install.sh` resolves `npx` and puts its directory on the agent's `PATH`, as it already did for `bun` |

**Three decisions the owner made on the way, none of which were in this section:**

- **A shut laptop is not news.** The two `McpError` kinds replace what would otherwise have been a
  consecutive-failure counter and a schema change. Nearly a rule about which file threw: everything
  in `mcp.ts` is `unreachable`, everything in `owa.ts` is `broken`. The hole it leaves is Chrome
  running with the extension *uninstalled*, which reads as unreachable and stays quiet — the cycle
  report counts it so the log still shows it, and there is a `ponytail:` note where the counter would
  go.
- **A corporate-tenant message gets a corporate link.** `herald` built every deep link as
  `mail.google.com/?authuser=<address>`, which for a corporate address renders "account temporarily
  unavailable". The entry now carries its own `permalink`, built by the source, because only the
  source knows how to address itself — `herald` never sees an Outlook URL. Optional in the contract
  only so entries already in the spool are not rejected on read; `herald` falls back to
  `gmailPermalink`, which is what produced their link at the time.
- **`gmail.md` is now `email.md`.** The default prompt judges a mailbox that is not Gmail, so its
  name was a lie. `<address>.md` still replaces it whole.

**A source that is not due is skipped entirely** — not resolved, not polled, and its mark-read
requests left where they are and counted `markReadForeign`. That counter therefore stops being an
anomaly signal and becomes routine. It is the right trade: marking read is a browser action and
belongs on the browser's beat, and the alternative is driving Chrome off-beat to clear one request.

**Left owing, and worth knowing before trusting this source:**

- **No corporate mail has ever been announced.** All nine unread classified `never` — seven genuinely
  marketing, two automated. So the *classify* and *mark read* halves are proved live and the
  *announce* half is not, for want of a corporate-tenant message worth announcing. The mark-read proof was a
  request written by hand into a scratch queue, because `herald` never had anything to announce; it
  drove the real `drainMarkRead` and the real browser, and `examined` fell from 9 to 8 on the next
  cycle, which is the mailbox itself confirming the write.
- **Calendar invitations are second-class.** They are what exposed the pane fallback, and they now
  arrive with no sender at all. Fixing it properly means finding the pane's address-bearing element
  the way the row is found; nobody has measured where it is.
- **The corporate mailbox will contribute far fewer judgements than the Gmail mailboxes**, which matters to **B**.
  `listNew` sees only unread mail, so anything read by hand between two polls is never classified —
  and **R** widened that window to an hour. Gmail is different: it walks a history cursor and sees
  mail already read, which is why the same slowdown costs the Gmail mailboxes nothing.

### What was already there before this task

`services/steward/src/owa.ts` — `OwaMailbox implements Mailbox`, the same methods Gmail implements.
`services/steward/src/mcp.ts` — a ~130 line MCP client. **MCP is JSON-RPC; there is no model in this
path.** It spawns `npx @playwright/mcp@latest --extension` per cycle and talks to it over stdio.

### What it needs to run at all

- **Google Chrome running**, signed in to the mailbox. Laptop shut means the source is down.
- **Microsoft's Playwright Extension** installed from the Chrome Web Store.
- **`PLAYWRIGHT_MCP_EXTENSION_TOKEN`** in `.env` — already there. Without it every connection waits
  for a human to approve it, which is the difference between a watcher and a toy.

### The warning, which is still the important part of this source

**Six bugs came out of this library in one afternoon and every one was silent.** No exception, no
status code — plausible wrong data, or an empty page. The worst put the corporate tenant's external-sender security
banner in the `subject` field, which would have passed every check, been classified on, and reached
Discord reading as though it were real.

They shared one cause: **inferring meaning from position or size** rather than structure. Document
order, the longest string, the first match. The rule that works is in `CLAUDE.md` — find the thing
that identifies itself, then locate everything else relative to it.

So the tests are not a formality here, and the fake sits at rung 2 of the fidelity ladder with a
twist the other fakes do not need: **it runs the real page code against a real DOM** (happy-dom),
because none of this file's logic runs in `steward`'s process — it is JavaScript sent into a page as
a string. A fake returning canned results would exercise none of it. `owa.test.ts` hands it
**deliberately wrong pages** and asserts it tells them apart —

- the extension's relay page instead of the mailbox
- the app shell rendered but the message list empty (a genuinely empty inbox)
- a row whose `title` holds the value where the code expects `aria-label` — this is what cost three
  runs. The folder-tree root uses `title`, the message rows use `aria-label`, and neither convention
  can be assumed.
- an external-sender row with a long preview after the date, and an internal one with none
- a message id that is not there at all, versus Outlook failing to load — `fetch` must return null
  for the first and throw for the second
- a list that fills in *after* the listbox appears, which is how a mailbox holding nine unread came
  to be reported as empty
- a row that has scrolled out of the virtualised window, where the reading pane must not be allowed
  to supply a sender from its layout
- a stylesheet inlined into the body, which a tag strip leaves behind for the classifier to read

### Settled, do not reopen

- **`OwaMailbox` is a `Mailbox`, not a separate service.** The owner's call, and it is right:
  `steward`'s responsibilities do not change, only how many sources it has. It also keeps `steward`
  the only thing that writes to a mailbox.
- **DOM, not OWA's JSON endpoints.** They need the session's bearer token; see `CLAUDE.md`.
- **`raw` is reconstructed, not real** — [ADR 0003](adr/0003-the-queue-is-a-transport.md), amended.
- **Conversation view is deferred.** In conversation view a reply updates an existing row, so
  `data-convid` would dedup away a real message. The owner has no threads in that mailbox yet and
  chose to solve it when one appears. **Revisit before trusting this source for conversations.**
- **`listNew` returns the cursor unchanged and lists only unread.** There is no "changed since" in
  OWA and the list is virtualised, so there is nothing honest to advance. `decisions` is what
  prevents double-classification, as it always was; read state is the working set, and marking read
  after announcing is what keeps it short.

### Known facts worth not rediscovering

- `data-convid` on a row is **byte-identical** to the id in the address bar, so `fetch` is a direct
  navigation rather than a click. It is also `herald`'s permalink.
- The account address is on `[id^="primaryMailboxRoot"]`, in `title`. Not `aria-label`, and not the
  first email-shaped label on the page — sender addresses appear in labels too.
- The message body is `[id^="UniqueMessageBody"]`, inline, no iframe, links intact.
- Mark-read is the toolbar button labelled exactly `Read / Unread`.
- Opening a message in the reading pane did **not** mark it read. If that ever changes, OWA's
  "mark as read" setting has a *never* option and that is the fix, not code.

**Done when:** corporate mail is classified, announced and marked read by `steward` on a 30-minute beat,
Chrome being closed reports the source down rather than failing silently, and the tests above pass
against a fake with no browser anywhere near them. ✅ — with one honest gap: **announced** has not
happened, because all nine unread classified `never`. Classifying and marking read were both proved
against the real mailbox, and the announcement path is the one every Gmail mailbox already exercises
daily. It proves itself the first time the corporate mailbox gets a message worth telling the owner about.

---

## R — A beat per mailbox, from a cron — done 2026-08-10

Six mailboxes were being read at two rates: Gmail every minute, the browser every thirty. The owner's
observation is that the rates are a property of the *mailbox*, not of how it is reached — the work
inbox is worth a minute and the one that gets a newsletter a week is not, and both are Gmail.

**Cron rather than an interval, and that was a decision.** An interval was already there, unused by
Gmail, and reusing it would have been a smaller change. It loses on the mailboxes this task exists
for: "once a day" as an interval means twenty-four hours after the last poll, which lands at whatever
time `launchd` last brought the process back — and `newsyslog` restarts it on every rotation, roughly
every other day. Cron says seven in the morning and keeps saying it.

| | |
|---|---|
| config | `GOOGLE_POLL_CRON_<n>`, read from the *same slot* as the token it belongs to, unset meaning every cycle; `OWA_POLL_CRON` replaces `OWA_POLL_MINUTES` |
| `Mailbox` | `minIntervalMs: number` → `beat: Beat`, one method: `due(since, now)` |
| `beat.ts` | `everyCycle` and `beatFor(expression, label)`, over [croner](https://github.com/hexagon/croner) — zero dependencies of its own |
| scheduling | `mailboxesDue` unchanged in shape; its last-polled map now holds `Date` rather than epoch millis |
| tests | `beat.test.ts`, 9 of them, in local time on purpose — a test pinned to `Z` passes in Chicago and fails in Kolkata |

**Two failure modes were designed out rather than documented.**

- **A schedule that never comes round** — `0 0 30 2 *`, February the 30th — parses fine and croner
  reports it by having no next run, not by throwing. Left alone it is this system's worst failure
  in its purest form: a mailbox nothing ever reads, in a process whose log says it is healthy. It is
  refused at boot instead, where a human is watching.
- **A cron in the wrong slot** reads a busy mailbox once a day and looks exactly like a quiet
  mailbox. `steward.start` now logs the expressions themselves in slot order, so the one line anyone
  looks at after a restart would show it.

`beatFor` is called from `main`, not from `loadConfig`, so an unreadable expression throws at boot
and names the mailbox rather than failing at the hour it would first have run.

**The `lastPolled` map is still in memory, and still should be.** A restart gives every mailbox a
turn immediately, which is the property that means no schedule can starve a mailbox no matter how
often the process is restarted past it. The cost is one extra poll per restart, on a service that
restarts about every other day.

**What was left alone.** A mailbox that errors still counts as having taken its turn — so a daily
mailbox that fails is not retried until tomorrow. That was already true of the browser at thirty
minutes; it is more visible at a day. It is not silent (a broken mailbox is announced once, like a
refused token), so this is a known ceiling rather than a hole.

**Proved live**, not just tested: restarted 04:09:56, the next cycle polled 6 of 6, and every cycle
after polled 1 — `you@work.example`, the only mailbox left on every-cycle.

---

## Q — Mark read everything a human reviewed — the owner's, 2026-08-09

Today read state follows **delivery**: `herald` announces a message, `steward` marks it read. So mail
the classifier files `never` stays unread forever, which is correct and deliberate — a wrong verdict
must never be able to make mail disappear.

**But reviewing is also a human being told.** When the owner judges a classification span, they have
read the sender, the subject and the body — more directly than a Discord DM they skimmed. So the
invariant is not "delivery"; delivery was only ever a proxy for **a human knows about this**. A
review satisfies it just as well.

**Whatever the verdict.** The owner's call, and it is simpler than the version that inspects the
annotation: agree or disagree, a human physically read the message, so it gets marked read. It does
**not** re-spool for announcement — being told twice about mail you have already read is the noise
this system exists to remove. A disagreement is still worth everything it was worth before; it goes
to **L** as training signal, not back to `herald` as a notification.

**Why this matters more than it looks.** **B** has been stalled since the day it was written, because
judging spans is a chore whose only payoff is a dataset for **L** someday. This is the first thing
that makes a judgement do something immediately: it cleans the inbox. That is a real incentive where
there has never been one.

**The shape, roughly, and it is a CLI rather than a service.** Something that reads Phoenix's
annotations, takes every span carrying a human `correct bucket` judgement, and writes a
`MarkReadRequest` for each message that does not already have one — then `steward` drains them on its
next cycle exactly as it does today. It runs when the owner runs it, beside `review.ts`, because it
is the tail of a review session rather than a background job.

**Two things to settle before writing it:**

- **`MarkReadRequest.entryId` is required and a `never` message never had an entry.** It is there so a
  mark can be traced back to the announcement that earned it. A review-driven mark was earned by a
  judgement instead, and the field should say so rather than carry a fabricated id.
- **Idempotence.** Running it twice must not queue the same message twice. `marked_read` records what
  has already been done and `decisions` knows every message; between them there is enough to tell.

**Done when:** a review session ends, one command runs, and everything judged in it is read in the
mailbox it came from — including the `never`s, which is the whole point.

---

## P — Lift the session's bearer token and call the API — **only if the parser goes unstable**

**This is a parachute, not a plan.** The owner's decision on 2026-08-09, after watching the DOM
source take eight defects in one afternoon: the ripcord is written down now, with the condition for
pulling it, so that the decision is made once in the calm rather than repeatedly in the churn.

**Do not start this task because the DOM feels fragile.** Start it when the tripwire below trips.

### The tripwire

**The next silent-data or phantom-empty defect that reaches the live service.** Concretely, any of:

- an `owa.empty` log line with `options > 0` — rows were on the page and none survived the filter,
  which is a bug wearing an empty mailbox's clothes, and the log now says so in as many words;
- the corporate mailbox reporting nothing examined across a full day while the mailbox demonstrably holds unread mail;
- any field arriving plausible and wrong again — a sender that is a date, a subject that is a banner.

That instrumentation exists **because of this task**. `listNew` reports what was actually on the page
whenever it concludes a mailbox is empty, so the tripwire is a log line somebody can grep for rather
than a feeling somebody has to have.

### Why it is not the default, which is not the same as why it was rejected

The owner is right that the parsing is where the pain has been, and right that JSON would remove it.
Three things temper it, and none is "the DOM is fine":

- **It does not remove the browser.** The token is minted by the signed-in session and is
  short-lived. Chrome still has to be open, the extension still has to be installed, and something
  still has to scrape — storage instead of the DOM — with token expiry to handle on top. The win is
  reliable *parsing*, not fewer moving parts.
- **The token is enormously over-scoped.** It carries `Mail.Send` and `Files.ReadWrite.All`. Today
  the worst this code can do is misread a subject; with that token on disk the worst it can do is
  send mail as the owner. Whatever this becomes, the token must never be written to a file, a log or
  a queue entry.
- **The failure modes are not comparable.** A DOM scraper fails by reporting its source down. A
  replayed session token fails by looking exactly like credential theft to endpoint security — a
  non-browser process making authenticated calls with an OWA session token — and that consequence
  lands on the owner at work, not on the code. This is the reason the original decision was taken,
  and it is not a statement about difficulty.

### The first hour of the task, before any of the rest

**Find out what that token actually opens, because it decides whether this task is worth doing.**

- If `graph.microsoft.com` accepts it, this is a documented, versioned, stable API and the owner's
  case is straightforwardly right.
- If it only opens OWA's own `service.svc`, this is an **undocumented internal** surface that
  Microsoft changes without notice — trading a fragile DOM for a fragile JSON API, with the security
  exposure added rather than the fragility removed. In that case the honest answer may be to keep the
  DOM and fix it, or to drop the source.

Measure that first. Everything else in this task is downstream of the answer.

### If it goes ahead

`OwaMailbox` keeps its interface — `steward` must not learn that anything changed, which is the
property that makes this swappable at all. What changes is only how the four methods get their data.
Keep the DOM implementation behind the same interface until the API one has run for a week.

**Done when:** corporate mail is read through an API rather than a page, the token never leaves memory, and
`steward` cannot tell the difference.

---

## L — Make the classifier and `herald` actually better, using what reviewing produced

The owner's, 2026-08-09, on noticing that judging spans has no stated destination. **How is
deliberately not decided here** — that is the can being kicked, on purpose, because the shape of the
answer depends on data that does not exist yet. What is decided is that this is a task rather than
an assumption.

**The collection half is already built and was chosen for exactly this.** [ADR
0002](adr/0002-phoenix-over-a-bespoke-review-ui.md) picked Phoenix over a bespoke UI *because*
annotations propagate into datasets, and says so in as many words. What it also says, in its last
line, is that the consuming half is "gated on having a dataset worth optimising against". Nobody
ever wrote down what opens that gate. This is that task.

**These are two different problems and must not be given one solution.**

| | `steward` | `herald` |
|---|---|---|
| the annotation | `correct bucket` — one of four | `wording` — was it well said |
| what it is | a **label** | a **judgement** |
| can a machine score it? | yes, directly | no |
| so improvement looks like | change prompt or model, re-score, compare numbers | read the corrections, change the prompt, read it again |

That asymmetry is the reason this is one task and not two halves of one mechanism. Expecting matching
tooling is the mistake to avoid: there is no accuracy metric for "is this sentence good", and
inventing one — an LLM judging wording — would be measuring a second model's taste rather than the
owner's.

**The trap, and it is not obvious: agreement teaches nothing.** As of 2026-08-09 every classification
judgement agreed with the model. A dataset that says "it was right, it was right, it was right"
has no gradient in it — you cannot optimise toward "keep doing that". The dataset only starts being
worth anything when it holds **disagreements**, so the useful version of **B** is hunting for cases
the model gets wrong, not accumulating ones it gets right. Two `wording` corrections exist and are
the only signal so far: `herald` is wordier than the owner wants.

**What is missing, concretely:**

- **No export.** Phoenix can hand annotations to a dataset; nothing here asks it to.
- **No eval harness in this repo.** [ADR 0001](adr/0001-clean-room-rebuild.md) records that the
  promptfoo config, scorer and model matrix stayed in r2-pa deliberately. Rebuilding or importing it
  is part of this.
- **No definition of "worth optimising against".** A number of disagreements, probably, and it will
  be smaller than instinct suggests.

**Why this matters more since J.** Five mailboxes made per-source prompts possible — a work inbox can
now be judged by different rules than a personal one. There is currently **no way to tell whether
such a prompt helped**, which makes writing one an act of faith. A scorable dataset is what turns
that into a measurement. J also multiplied the judgements themselves: 32 spans were waiting within
hours of the fifth mailbox arriving, against zero that morning.

**Done when:** a change to the classifier's prompt or model can be answered with a number rather than
an impression, and a change to `herald`'s wording has a way of being judged that does not pretend to
be one. Optimisers — DSPy, GEPA — are explicitly *not* in scope: they are worthless without the
scoring they would be optimising against, and they need far more labelled data than this will have
for months.

---

## H — Say when the models are down, instead of only logging it — done 2026-08-09

`steward` writes an `alert` entry into `queue/now/` and `herald` says it, wearing a 🔌. The four
pieces this section asked for are all there: the union member, the bypass, the dedup, the all-clear.


**C removed `plainFallback` and this is what replaces it.** The old behaviour, when Ollama could not
be reached, was to send `Alex Rivera — Re: room for the 4pm (now)` and flag the row `degraded`.
It was deleted for a reason worth keeping written down: **it only ever fired when `steward` had
already classified the same message successfully against the same Ollama on the same machine.** It
guarded the sliver where the model died between one call and the next, and paid a whole second code
path for it.

The gap it leaves is real but different from the one it appeared to cover. With no fallback, an
Ollama outage means mail is **delayed, never lost** — entries clear on delivered, so the pile goes
out properly once the model is back. What the owner loses is *knowing*: an outage looks exactly like
a quiet inbox.

**The service that can detect it is `steward`, and the service that can speak is `herald`.** That is
the whole design, and it is why the obvious lazier answer does not work. If Ollama is down `steward`
cannot classify, so nothing is spooled, so `herald` has nothing to compose and never notices. Herald
alerting on its own compose failure would stay silent in exactly the case that matters.

So: `steward` writes an alert into `queue/now/`, and `herald` announces it.

The contract was built for this, and it held: `AlertEntry` is a second member of `QueueEntry` and
the compiler named every place that had assumed mail. Notes on the shape, each of which cost
something to decide:

- **An alert carries wording, not a message.** Every other entry hands `herald` an original and lets
  it decide what to say. An alert cannot, because the thing it is reporting is usually the model that
  would have done the deciding.
- **`compose` now takes `GmailEntry[]`, not `QueueEntry[]`.** That narrowing is what makes the bypass
  structural rather than a rule someone has to remember: an alert cannot reach the composer, because
  it does not typecheck there.
- **The dedup lives in `steward.sqlite`, not in memory.** `launchd` restarts the service on every
  fatal, and an outage remembered in a variable would re-announce itself on every restart — which is
  precisely the repetition the dedup exists to prevent. One row, and its presence *is* the outage.
- **The all-clear cannot wait for mail.** Clearing the outage on the next successful classification
  is the obvious version and it is wrong: a quiet inbox produces no classifications, so an outage
  ending overnight would go unannounced until something happened to arrive. `Classifier.reachable()`
  is asked once a cycle, *only while an outage is open* — and it checks the model is in Ollama's tag
  list rather than merely that the server answered, so a deleted model cannot produce a false
  all-clear.
- **A failed classification ends the cycle rather than skipping the message.** The cursor is never
  reached, so the same mail is read again next cycle. Carrying on would work through the whole batch
  failing one at a time and could advance the cursor past mail nobody ever judged.
- **Found by the first live run: "after 1 minutes".** The wording is the entire product here, and it
  now has its own test, because a duration cannot easily be held open for an hour in a fake.

**Still open, and now cheap:** the same channel would close a second hole. **`steward` failing is
still silent** — a dead refresh token exits 1, `launchd` restarts it, it fails forever, and the owner
sees a quiet inbox. That is the failure **A** warns about. Everything needed to announce it now
exists; nothing has been wired to it, because H was scoped to the model.

**Done when:** Ollama is stopped, the owner is told once rather than repeatedly, and told again when
it comes back — with no mail lost either way. ✅

Verified twice on 2026-08-09. First in a scratch queue against the real mailbox: seven failed cycles,
**one** alert, **zero** decision rows. Then **on the live services, end to end into the real Discord**
— `OLLAMA_HOST` pointed at a dead port and one already-`never` message replayed past it (delete its
`decisions` row, clear `cursor`; the documented replay path). Four failed cycles produced one DM, the
all-clear arrived within a poll of the model returning, and the held message was then classified
`never` exactly as before. A message the model had already filed `never` is the right one to replay
for this: recovery re-files it the same way, so the test cannot produce a spurious announcement of
old mail.

---

## I — Do to the classifier what C did to the composer — done 2026-08-09

**The answer did not transfer, which is the whole reason this was a measurement and not a diff.**
`herald` got 25× faster by dropping `format`. `steward` got 4.8× faster by dropping **thinking**, and
kept `format`.

Measured on `gemma4:12b`, the same 16 real messages every time — the ones behind the 16 recorded
decisions, fetched back out of Gmail so the bodies were the real long ones rather than a fixture's
two lines:

| | mean | median | total | model's own eval |
|---|---|---|---|---|
| `format` + thinking — what had shipped since slice 1 | 52.6s | 46.8s | 842s | 3.5s |
| no `format`, thinking | 31.9s | 28.6s | 511s | 25.9s |
| **`format`, no thinking — what ships now** | **11.0s** | **9.6s** | **175s** | 4.1s |
| neither | 9.6s | 8.4s | 154s | 3.2s |

**Every one of the 64 calls parsed, and all four settings returned the identical verdict on all 16
messages.** Nothing here was a judgement trade; it was 42 seconds a message for the same answers.

**Why `format` stayed, against the expectation written here.** The grammar's cost is per *token
decoded*, not per schema — so it is set by how much the model writes. The composer writes hundreds of
tokens and paid 96% of its wall clock; a verdict plus one sentence is about thirty tokens and pays
**1.4s**, which is 13%. What the grammar was actually taxing was the 1500 characters of deliberation
nobody reads, so turning thinking off removed most of the grammar's cost as a side effect. Keeping it
holds the verdict to exactly four values for 1.4s, and the alternative was a prompt instruction plus
a retry. If a future model is asked for longer reasons, the tax follows the token count — re-measure
then rather than trusting this.

**Thinking was the one genuinely open question, and the caveat is the same as B's.** It is off
because it changed no verdict on 16 real messages — but they are the *easy* 16, the same ones B says
prove little. If review ever turns up a hard case the model gets wrong, `think: false` in
`services/steward/src/classify.ts` is the first line to put back, and it costs 42s a message to do
it.

Side effect worth knowing: `bun test` fell from **~295s to under a minute**, because the live
classifier tests were almost the entire suite. `test:fast` is no longer the only loop that finishes.

**Done when:** classification is measured with and without `format` and `think` on the same
messages, the choice is made on those numbers, and B's cost figures are corrected to match. ✅

---

## S — `clerk`: action items out of recorded meetings — built 2026-10-11

`steno` (`~/steno`) already turns every screen recording on this Mac into a verbatim transcript.
`clerk` reads the new ones, pulls the action items out, and hands them to `herald` like any other
queue entry — so a meeting ending at 13:00 produces a Discord message before 14:00 saying what was
committed to, by whom, when it is due, and the sentence that proves it.

**Built** as `services/clerk/`: a script launchd runs every 5 minutes
(`deployment/launchd/com.r2.mailroom.clerk.plist`), one tick per run, with a lock file. The entry is
`MeetingEntry` in `contracts`; `herald` renders it with `renderMeeting` and no model. ADR 0003 carries
the amendment that lets judgement cross the seam here.

**Where to look when it misbehaves:** `~/Library/Logs/mailroom/clerk.log` (JSON lines;
`item.hallucinated` carries every dropped quote), `data/clerk.sqlite` (`seen`, and `runs` — one row
per extraction including zero-item and failed ones), and `data/clerk/<time>-<sha>/` (every chunk's
raw answer and what happened to each item, the consolidation's raw answer, the entry as spooled).
Phoenix project `clerk`: a `recording` span per record, an `extract.chunk` span per chunk and one
`consolidate` under it.

**To redo one recording:** `node --env-file=.env services/clerk/src/main.ts --rerun "<steno record path>"`
(relative to this Mac's records, or an absolute path to any record in steno's `records/`: steno
files a Mac recording under the PC's archive after a few days, and the entry then points there). It extracts and posts again whether or not the record
was seen, including one seeded at install, takes the same lock as the tick, and goes through the same
`extractOne` the tick does, so it is a second entry point, not a second path (the owner's call,
2026-10-12). Each rerun is its own `runs` row and raw folder, so the earlier answer stays beside it.
To replay against scratch instead, point `STENO_RECORDS`/`CLERK_DB`/`QUEUE_ROOT` at a copy.

### Settled

- **This Mac only.** `records/<this-machine>/**`. Everything there is a meeting or a work
  session; the PC records games and streams.
- **Trigger is a directory walk**, diffing `sha256` against clerk's own database each beat. Not
  `git log` and not `steno recent` — see the gotchas for why neither works.
- **No backfill.** Only recordings transcribed while clerk is running; the 121 existing Mac records
  are marked seen and skipped at install.
- **It always announces**, including "no action items found". That message *is* the liveness signal:
  Joseph knows clerk is broken when a meeting ends and nothing arrives within the hour.
- **One recording, one entry**, in `queue/now/`. The bucket is a constant, not a judgement.
- **The entry carries the extracted items plus a pointer** (`machine`, `path`, `sha256`). That is
  judgement crossing the seam, which [ADR 0003](adr/0003-the-queue-is-a-transport.md) forbids — the
  case for amending it is that the ADR's load-bearing reason (`steward` is the only thing that can
  reach Gmail, so what it drops is unrecoverable) does not hold when steno keeps the original
  forever and any reader can go and fetch it.
- **Per item:** `action`, `kind` (commitment/request/recommendation/opportunity), `accountable`
  (nullable), `selfAssigned`, `due` (nullable), `saidAtSeconds`, `quote`.
- **`herald` runs no model on these.** The items arrive structured; a model could only lose or
  invent. Deterministic render — which makes `SPEC.md`'s "a model turns whatever it finds into plain
  English" no longer universally true, and that sentence needs amending when this lands.
- **Ignore the `speaker` fields in steno records.** They exist and are wrong. See gotchas.
- Local Ollama, `gemma4:12b`, swappable by env var. Phoenix-traced from the first commit, nested:
  parent per recording, child per chunk, child for consolidation.

### What the spikes measured

Real recordings, `gemma4:12b`, `temperature: 0`, `seed: 0`, `think: false`. Reproduce with
[`clerk-extraction-spike.py`](clerk-extraction-spike.py).

**Chunk size is the recall dial, and it is the whole ballgame.** Same 66-minute sprint demo:

| chunk size | chunks | items | pipeline |
|---|---|---|---|
| whole transcript (19.8k tok) | 1 | 3 | 131s |
| 4,000 tok | 5 | 15 | 328s |
| 1,200 tok | 14 | 39 | 688s |

The model returns roughly a fixed number of items per call regardless of how much text it is handed.
A 17-minute chunk returned one item; a 4-minute chunk returned five.

**Long context does not merely under-report, it fabricates citations.** The whole-transcript run took
real lines from 61:33 and 63:12 and stamped them 06:13 and 06:32, and paired an action about
documentation with the quote *"So, can everybody see my scream now"* — someone fighting with WebEx.
This is why chunking is not optional.

**Quotes are never invented; timestamps sometimes are.** Across 38 items: **0** quotes absent from
the transcript, 35 timestamps correct, 3 wrong by a constant ~2,000s. So **resolve `saidAt` in code**
by locating the quote in the transcript instead of trusting the model. That repairs every bad
timestamp and gives a free hallucination guard, since a quote that cannot be found is an invented
item.

**Consolidation is safe but wasteful.** Nothing was dropped across 39 items and the merges were right
(`Sam, Joseph` correctly folded from two). But it burned 292s of the 688s to produce a single merge,
because it re-emits every item. It should return merge groups, the title and the meetings list only,
with the item text carried across in code.

**`kind` is unstable.** The same sentence, same seed, came back `recommendation` from one chunk and
`opportunity` from another. Treat it as a soft label and expect to disagree with it in Phoenix.

**Determinism holds.** Identical chunks produced byte-identical output across runs. That is what
makes the review repeatable, and it is the main thing a Claude Code or Codex delegation would cost.

**Latency is not a constraint.** steno commits a transcript 5–14 minutes after a recording ends
(~20–25% of its duration); the pipeline adds ~11 minutes for a 66-minute recording. Inside the
one-hour bar with room to spare.

### Re-measured 2026-10-11, on recordings where both sides were heard

September's numbers came from a catalog where the call audio track was often silent, so they might
have been measuring half a conversation. Re-run on two meetings with `capture.remote: ok` — 10-08
13:00 (77 min, ~10.9k words) and 10-05 10:49 (78 min, ~7.4k words) — with the spike's prompt, chunker
and Ollama options unchanged, at three sizes and on two models. Extraction only; consolidation is
timed by the end-to-end run below. "Quotes resolve" is clerk's own resolver; "cross-match" resolves
each quote against the *other* recording, the falsifier for a resolver too loose to catch an
invention. Ollama was shared with the live services throughout, so times are indicative.

| recording | model | chunk | chunks | items | quotes resolve | ts off >60s | cross-match | extract time |
|---|---|---|---|---|---|---|---|---|
| 2026-10-05 10-49-28 | gemma4:12b | 1200 | 10 | 38 | 38 (38 exact) | 0 | 0 | 468s |
| 2026-10-05 10-49-28 | gemma4:12b | 2000 | 6 | 27 | 27 (26 exact) | 1 | 0 | 314s |
| 2026-10-05 10-49-28 | gemma4:12b | 4000 | 3 | 30 | 30 (29 exact) | 1 | 0 | 695s |
| 2026-10-05 10-49-28 | gemma4:e4b | 1200 | 10 | 48 | 47 (47 exact) | 0 | 0 | 163s |
| 2026-10-05 10-49-28 | gemma4:e4b | 2000 | 6 | 28 | 28 (27 exact) | 0 | 0 | 101s |
| 2026-10-05 10-49-28 | gemma4:e4b | 4000 | 3 | 17 | 17 (17 exact) | 1 | 0 | 64s |
| 2026-10-08 13-00-08 | gemma4:12b | 1200 | 16 | 41 | 41 (37 exact) | 0 | 0 | 595s |
| 2026-10-08 13-00-08 | gemma4:12b | 2000 | 10 | 29 | 29 (28 exact) | 0 | 0 | 530s |
| 2026-10-08 13-00-08 | gemma4:12b | 4000 | 5 | 25 | 25 (24 exact) | 0 | 0 | 279s |
| 2026-10-08 13-00-08 | gemma4:e4b | 1200 | 16 | 55 | 55 (54 exact) | 1 | 0 | 213s |
| 2026-10-08 13-00-08 | gemma4:e4b | 2000 | 10 | 39 | 39 (38 exact) | 0 | 0 | 163s |
| 2026-10-08 13-00-08 | gemma4:e4b | 4000 | 5 | 26 | 26 (25 exact) | 0 | 0 | 127s |

**Chunk size: 1,200 stays.** The rule was the largest size whose item count stays within ~10% of
1,200 on both recordings. Nothing larger qualifies: 2,000 lost 29% and 29% on `gemma4:12b`, 4,000
lost 39% and 21%; on `e4b`, 29%/42% and 53%/65%. The recall dial is as real with both sides heard
as it was with one.

**Model: `gemma4:12b` stays, by precision.** The task said to score on items found and quotes that
resolve, and on those `e4b` "wins" — more items, every quote found, three times faster. So every
1,200-token item from both models (182) was judged blind, shuffled with the model hidden, by a
separate agent asked "is this something someone committed to, was asked or was advised to do?":

| 1,200 tok | items | real | distinct real actions | action not supported by its quote |
|---|---|---|---|---|
| 10-08, `gemma4:12b` | 41 | 37 (90%) | 36 | 0 |
| 10-08, `gemma4:e4b` | 55 | 39 (70%) | 36 | 4 |
| 10-05, `gemma4:12b` | 38 | 17 (44%) | 17 | 0 |
| 10-05, `gemma4:e4b` | 48 | 18 (37%) | 17 | 5 |

`e4b` finds **no real action the 12b missed** — the extra items are noise — and nine times it wrote
an action its own quote does not support. That failure is the one the quote check cannot catch:
the quote is real, so the item is posted. `CLERK_MODEL=gemma4:e4b` is the swap if speed ever
matters more, and this table is what it costs.

**Quotes are not verbatim, and exact matching would have been wrong.** 4 of 41 real quotes on
10-08 had been tidied — an "uh" dropped, "I I put it" collapsed, a "just" added. Matched exactly,
those are a tenth of the real items thrown away as inventions. The resolver lets the transcript run
up to 3 words ahead between quoted words and lets 15% of a long quote's words be missing; quotes
under 6 words must match exactly. Every quote in every run above resolves with it, and **not one**
resolves against the other recording. The September claim of "0 quotes absent" was presumably
judged by eye, which is tolerant the same way.

**Timestamps were right this time** — 4 of 403 items off by more than a minute, none by ~2,000s. It
makes no difference: the posted time is the resolved one, from word-level timings where steno has
them.

**Precision depends on the meeting more than the model.** 10-05 is a status meeting full of "we're
going to…" about ongoing work, and half of what either model extracted is that. Nothing here filters
it; the owner's call is that every item posts. If it grates, the prompt is the lever, and Phoenix is
where to judge it.

### Threads, measured 2026-10-12 (spec v2: an item's context spans the recording)

The chunk prompt gained `updates` and context-clue owners; consolidation became three kinds of small
call. All on `gemma4:12b`, 1,200-token chunks, with the Mac at load 50–400 (another client was
flooding Ollama with embeddings), so the times are pessimistic. 10-08 and 10-05 have since been filed
under the PC's archive by steno; the transcripts are unchanged.

| recording | length | items (chunks) | baseline items, old prompt | quotes not found | updates | extract | consolidate |
|---|---|---|---|---|---|---|---|
| 2026-10-08 13-00-08 | 77 min | 41 | 41 | 0 | 2 | 891s | 135s |
| 2026-10-05 10-49-28 | 78 min | 57 | 38 | 0 | 4 | 1022s | 173s |
| 2026-10-12 09-30-58 | 6 h | 188 | (not run) | 1 | 4 | 3643s | 276s |

- **Recall holds.** The new prompt found as many items on 10-08 and more on 10-05; nothing invented.
- **One consolidation pass over a whole long recording fails.** On the 6-hour one it folded 13
  distinct actions ("Document the package process", "Get rid of the commas", …) into one merge group,
  187 items becoming 142, and got 0 of 4 links right by confusing update ids with item ids — the
  long-context failure of the 2026-09-20 spike, on a list instead of a transcript. So merges are
  asked of `MERGE_WINDOW` (3) neighbouring chunks at a time, overlapping by one, and unioned in code
  (187 → 173 by 18 pairs, each read by hand and all the same action said twice); the title is asked
  of the topics alone; and each update's link is its own call, with `I`-prefixed ids.
- **Chunks cannot tell a reversal from a detail**, because they cannot see the item: they labelled
  all 10 updates in three recordings `detail`, including "No, you don't need to copy them". The link
  call sees both, so it decides the change.
- **Links, judged by hand against the transcript: 6 of 10 updates linked right, 3 wrong, 1 left
  unlinked (correctly — a status remark).** Right: "No, you don't need to copy them" called off
  "Copy the PowerShell"; "we followed up with Pat" marked that item done; "keep it to the two PRs"
  under "Split the PR". Wrong: "Just use AI. Actually, no, don't" called off "Write a script for the
  video" (it reversed *using AI*); "Oh, that's already done" (a math script) marked an unrelated item
  done; "But we didn't ask for that" hung under an item from an hour earlier. A wrong link never
  hides anything — the item and the update's quote both still post — but it can show a wrong status.
- Updates are rare: 10 in 8.6 hours of meetings. Owners from context ("(likely)") came out twice,
  both on the 6-hour recording.

### Decided at build time (what was the open crux, and the three smaller decisions)

- **A script, not a service.** No other non-mail watcher is planned; promoting it is cheap if one
  is. The overlap a 5-minute interval causes is a lock file, which takes over a lock whose pid is
  dead.
- **Every item posts, in full, in time order.** No cap and no filter by `kind`; `herald` splits on
  Discord's 2,000 characters and never between an item and its quote. A single item longer than a
  message is cut across messages rather than truncated.
- **One-sided recordings are still extracted.** `capture.remote` `silent` or `partial` adds "call
  audio missing: one side only". No `capture` field means unknown, and says nothing.
- **Title is whatever consolidation returns**, or the file name if it returns nothing usable.
- **Consolidation returns merge groups, links, a title and a meetings list** — never the items. A
  group folds into its earliest item, keeping every name anyone was given and the first `due`.
- **An item's context can span the whole recording** (the owner's call, 2026-10-12, spec v2). Each
  chunk also returns *updates* (called off, moved, reassigned, done, detail), quote-resolved like
  items. Consolidation links each update to an item by id; `link` and `settle` apply that in code,
  so the item's owner and `due` are the latest said. A call-off or "done" never changes the item:
  it posts under it as "possibly called off" / "possibly done", with its quote, for the owner to
  judge (the owner's call, 2026-10-21, after links measured wrong 3 in 10 and two of those would
  have shown a live item as cancelled or done). An update linked to nothing posts on its own
  (`unlinked`). The chunk itself never sees the rest of the recording, so the
  measured recall holds; only the one-line-per-item list crosses chunks.
- **Owners come from what was said, using context**: "Sam, can you take that?" then "Yeah, I'll do
  it" → Sam, `accountableInferred`, rendered "Sam (likely)". With no clue, a `selfAssigned` item
  renders as "the speaker", never a guessed name: steno's speakers are not read.

### Gotchas

- **The `speaker` fields already in steno records are wrong.** Joseph's call, 2026-08-18: do not read
  them. `saidAtSeconds` is what makes attribution retrofittable — resolve who was speaking at that
  second once the data is trustworthy, with no re-extraction and no model call. `selfAssigned` marks
  the items that will resolve; without it, `accountable: null` conflates "nobody" with "the speaker,
  identity unknown", and the second is the common case because the canonical action item is *"I'll
  do it"*.
- **Neither steno command works as a trigger.** `steno recent` is scoped to the local machine (which
  is wanted) but sorts by *media mtime, not transcription time* — deliberately — so a newly
  transcribed older recording never surfaces at the top, which is exactly the event clerk needs.
  `steno log` is `git log --grep` for humans: both machines, basenames only, machine name truncated
  to 16 characters, no commit sha to use as a cursor.
- **The PC's backlog arrives live and in bursts** — 2,178 `transcribe:` commits inside one seven-day
  window, zero in another day. It is not history waiting to be backfilled, it is a flood arriving
  through git sync, and it is why scope is machine-local.
- **Whisper hallucination loops are in the catalog.** `2026-08-14 15-27-59.mkv` transcribes as *"I'm
  going to make a video of the video"* repeated for 36 minutes. steno's design notes claim zero
  hallucinated transcripts archive-wide; that claim is stale.
- **A recording can hold more than one meeting.** The consolidation prompt asks for a `meetings` list
  for that reason. It correctly returned empty on a single-meeting recording and has never been
  tested on a real double.

**Done when:** a meeting recorded on this Mac produces a Discord message inside the hour listing what
was committed to, every item carrying a quote whose timestamp was resolved in code rather than
trusted from the model; every extraction is recorded including the ones that found nothing; and the
raw per-chunk output is kept beside the consolidated result, so a consolidation pass that silently
drops an item is visible instead of invisible.

**Prior art in this repo:** `services/herald/src/cycle.ts` is the drain to copy for a governor.
`AlertEntry` in `contracts/src/index.ts` is the precedent for a queue member that is not mail.
`services/steward/src/beat.ts` is the cron-per-source shape. `deployment/launchd/install.sh` places a
plist, if it turns out to need one.

---

## Rough edges worth knowing before touching anything

- **Cold-start truncation loses mail permanently, and `RESYNC_DAYS` is what keeps it theoretical.**
  If the resync window holds more than `MAX_MESSAGES_PER_CYCLE`, the remainder is never classified —
  `messages.list` returns newest-first and the cursor jumps to the head regardless. It is announced
  loudly (`resync.truncated`), never silent. Steady-state truncation is *not* lossy: the cursor parks
  on the last history record consumed and the backlog is worked through a batch at a time.

  `RESYNC_DAYS` is now **1**, down from 7, in `.env` *and* as the fallback in `config.ts` — a fresh
  deploy without a `.env` should not inherit the lossy setting. Measured on the first cold start,
  2026-08-08: a one-day window examined 11 messages against a cap of 50, `truncated: false`. At that
  rate a seven-day window is roughly 77 — above the cap, so 7 would have truncated lossily. That
  weekly figure is an extrapolation from one day, not a measurement; the one-day number is measured.

  The trade is deliberate: after an outage longer than a week the cursor is dead anyway, and one day
  of real coverage beats seven days of pretend coverage. **Measure before raising it** — and measure
  the mailbox you mean. It is now **per mailbox**, as is `MAX_MESSAGES_PER_CYCLE`, so the worst-case
  cycle is the cap times the number of mailboxes. There is no longer any ambiguity about *which*
  mailbox a token opens: `steward` asks Gmail and logs it, and `GMAIL_WEB_ACCOUNT` is gone.
- **Entries can be large.** `format: raw` includes attachments, so a mail with a 10MB PDF is a ~13MB
  file in the spool. Deliberate, and uncapped — see [ADR 0003](adr/0003-the-queue-is-a-transport.md).
- **TypeScript is pinned to 6.x.** typescript-eslint refuses TS 7 outright, which silently turns off
  every type-aware rule including `no-floating-promises`. The reason is in `eslint.config.js`; a
  `npm update` will undo it.
- **The live tests skip themselves when Ollama is not running**, and are no longer the reason the
  suite is slow — **I** took `bun test` from ~295s to about a minute (62s at 167 tests), against
  ~12s for `bun run test:fast` (160). The fast loop was ~7s before **M**; the browser source's tests
  build a real DOM, which is the cost of testing page code without a page.
  `test:fast` skips by the `.live.` in the filename, so anything put in a `*.live.test.ts` file that
  does not actually need a model stops being covered by the fast loop without saying so.
- **`data/steward.sqlite.pre-catalogued-rename-2026-08-08`** is the database from before
  `decided_at` became `catalogued_at`, kept rather than dropped. It holds the first 14 real
  classifications, made while the prompt was still being corrected, so it is history rather than
  clean data. Safe to delete.
- **Replay has no flag.** Delete rows from `decisions` and clear `cursor`, or point `QUEUE_ROOT` and
  `STEWARD_DB` at a scratch workspace. Same binary, same code path.
