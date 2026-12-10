---
status: current
date: 2026-08-08
tags: [review, phoenix, observability, classifier]
---

# How to review what the model decided

The classifier is unmeasured and expected to be wrong at first. This is where you look at what it
decided and say so. Why it is Phoenix rather than a UI built here is
[ADR 0002](adr/0002-phoenix-over-a-bespoke-review-ui.md); this file is the how.

**<http://localhost:6784>**, on 6784 rather than Phoenix's default 6006 so another Phoenix started
by hand cannot quietly swallow these traces.

**Two projects, one per service: `steward` and `herald`.** Annotation configs attach to a project
and nothing finer, so a shared project would offer `wording` on every classification and `correct
bucket` on every composition — half of every control wrong. Two bookmarks is the price; each screen
showing only the judgement that applies to it is what it buys.

**The two halves still meet, under `steward` → Sessions.** Both services build `session.id` from
`sessionId()` in `contracts` — `<mailbox>:<gmail id>` — and Phoenix looks a session up by that id
alone with no project filter, so one session holds the classification and the wording it produced
even though they live in two projects and could never share a trace. The session is listed under
whichever project reached it first, which is always `steward`, because a message is classified
before it is worded.

The mailbox is in the key because the lookup has no mailbox filter either, and a Gmail message id
carries no mailbox identity. Sessions from before 2026-08-09 use the bare id; they are all from the
one mailbox that existed then, so they still group correctly among themselves.

**Filter by mailbox with `mail.source`**, which every `classify` span sets. With several mailboxes,
"what did it decide about work mail" is otherwise unanswerable from this screen.

**A digest has no session, on purpose.** One `compose` span covering eleven messages belongs to no
single one of them, and picking one arbitrarily would make the correlation lie. Only a batch of one
— which is every `now` announcement — carries `session.id`. To find a digest, filter on
`mail.gmail_ids`, which every `compose` span sets to the comma-separated ids it covered; `mail.count`
is how many.

> This file is deliberately more step-by-step than the rest of the docs here. Reviewing is a thing
> done occasionally, in a tool that is not ours, and being vague about it is what made the first
> version of this page useless.

## Reviewing by talking, which is the fast way

Clicking through Phoenix works and is described below. This is the other way, and it exists because
the deciding is the only part that needs a person — reading a span, finding the control, clicking a
label and typing a reason are not.

```
node deployment/phoenix/review.ts list
node deployment/phoenix/review.ts annotate <spanId> <answer> <why, in your words>
```

`list` prints every span still waiting, **grouped by the message it is about** — a message produces
up to two judgements, was that the right bucket and was that the right wording, and they live in
different projects. Spans whose model call failed are left out: there is no verdict to judge when
nothing was answered.

### The session, and who runs what

**Say you want to review.** Then:

1. The agent runs `list` and pastes the output **verbatim**.
2. You answer out loud — the number, the answer, and why, in whatever order and however rambling.
3. The agent runs `annotate` once per judgement and echoes back what it wrote.

That is the whole protocol, and the guarantees that make it worth trusting:

- **The agent pastes what the tool printed, never a reformatted version of it.** The first build of
  this printed JSON, so the agent hand-formatted every batch differently and no two rounds looked
  alike. One rendering, both audiences — that is why `list` is plain text and `--json` is the
  opt-in rather than the default.
- **The agent never invents a verdict.** If what you said does not clearly map to a label, it asks
  rather than choosing. Every row here is worth having only because a human stood behind it.
- **Everything is written `annotator_kind: HUMAN`**, identical to the ones clicked in by hand.

**You can also drive it yourself.** Run `list` in a terminal, then either tell the agent your
verdicts by number, or run `annotate` yourself — the commands are printed at the bottom of the
listing. Both routes converge, because both start from the same output.

### What this is not

It is not a review UI. Phoenix stays the store and renders the result, so
[ADR 0002](adr/0002-phoenix-over-a-bespoke-review-ui.md) still stands — only the input method
changed. Nothing here has its own database, and deleting this script loses nothing but convenience.

## What you are looking at

One row per model call. Two kinds, and they ask different questions:

| Span | From | The question you are answering |
|---|---|---|
| `classify` | `steward` | Was this the right pile? |
| `compose` | `herald` | Does this tell you what the mail is, without opening it? |

Open a row and the two fields that matter are **input** — exactly what the model was shown, sender,
subject and body — and **output** — the bucket it chose and the one-sentence reason it gave. The
reason is generated *before* the bucket on purpose, so it is the thinking that produced the verdict
rather than an excuse written afterwards.

One `compose` span is one *message sent*, not one email: a `now` announcement covers one, a digest
covers the whole pile. Judging a digest means asking two things at once — is each line right, and is
the *order* right, since the model is asked to put whatever most wants an answer first. The framing
sentence is generated **after** the lines, for the same reason the classifier's is generated before
its verdict: a header written first would be a claim the summaries then get bent to fit.

## What to record

One annotation per project, set up by
[`annotation-configs.sh`](../deployment/phoenix/annotation-configs.sh) so it appears as buttons
rather than a blank box:

- **`correct bucket`** in `steward` — `now` / `day` / `week` / `never`.
- **`wording`** in `herald` — `good` / `poor`. One judgement per message sent, so judging a digest
  is judging the whole thing rather than its lines one at a time.

Re-run that script after any fresh Phoenix. It is safe to re-run, and it **skips a project that does
not exist yet** — Phoenix creates a project on its first span, so `herald` is absent until the first
`now` mail is composed. Run it again after that or herald's panel stays a blank box.

**Record `correct bucket` even when the model got it right.** This is the one thing worth being
disciplined about. A pile of corrections only tells you what it gets wrong; a pile that includes
agreements is a labelled dataset, and that is the difference between "it feels noisy" and a number
you can compare a second model against. Add an explanation when you disagree — that is where the
rule the prompt is missing usually shows up.

ADR 0002 says thumbs up or down with a written reason. `correct bucket` is that, made specific:
recording *which* pile it should have been is strictly more than recording that it was wrong, and it
is what an eventual comparison run needs as ground truth.

## The views worth bookmarking

```
./deployment/phoenix/review-links.sh
```

Prints four URLs to bookmark. Run it again if Phoenix is ever rebuilt.

| View | What it is for |
|---|---|
| **`steward` — to review** | The queue. Everything not yet judged. This is the one you actually need. |
| **`steward` — agreed** | You and the model chose the same pile. Skim it to check you are not rubber-stamping. |
| **`steward` — disagreed** | The interesting ones. Every row here is a prompt rule that does not exist yet. |
| **`herald` — to review** | Wordings not yet judged, `now` announcements and digests alike. Empty until the first mail is announced. |

The filter is URL state (`?spanFilterCondition=…`), read on load and rewritten as you type, so any
view you can reach you can bookmark. Phoenix has no saved-filter feature; bookmarks are it.

Why a script rather than links written out here — both reasons are limits worth knowing before you
fight them:

- **The URL needs Phoenix's internal project id and rejects the project name.** It is stable for one
  Phoenix, not across a rebuilt one, so a pasted link rots into an empty page rather than an error.
- **The DSL compares a field to a literal, never two fields to each other.** "Wherever my label
  differs from the model's" is therefore four clauses joined with `or`, each substring-matching the
  raw JSON of `output.value`. It works, it is ugly, and it is long enough that a typo would go
  unnoticed. The cheap improvement, when it is worth it: have `steward` set the verdict as its own
  span attribute so the comparison stops being a string match against JSON.

Both of those are also fair evidence for the bespoke review UI that
[ADR 0002](adr/0002-phoenix-over-a-bespoke-review-ui.md) deferred — alongside the fact that Phoenix
scopes annotations by project when what you want is to scope by span kind. The ADR asks for that
friction to be real after real use before acting on it, so write it down rather than build.

## The bar to judge against

Not "would I like to know" — nearly everything passes that. The prompt's own test is what happens if
you *never* read it:

- `now` — you would be annoyed to learn it an hour late.
- `day` — worth knowing before the day is out, not worth interrupting for.
- `week` — worth knowing eventually. No action, no time pressure.
- `never` — you would not miss it.

These rules have been earned from real mail and are in the prompt: mail you triggered yourself
(sign-in links, one-time codes) is `now`; money actually moving is `now` — including the receipt
for it — while a bank's scheduled daily digest is `never`; a credential about to expire is `now`; a
service you hold an account with, writing about that service, is not `never`; and a paid membership
platform posting on a creator's behalf is `day`.

The last four came from the first nine disagreements, on 2026-08-15, and they are what the discipline
above buys — nine rows of "wrong, and here is why" turned into four rules in one sitting. If you find
yourself disagreeing for a reason that is not already one of those, you have found a prompt change —
write it in the explanation.

**`you@work-sandbox.example` is judged by its own prompt, and everything operational in it is
`never` on purpose.** That mailbox is a test instance: its BambooHR terminations are fixtures named
"Not Found" and "API Key DO NOT DELETE", and the classifier cannot tell that from the mail, because
the mail does not say it. So `prompts/you@work-sandbox.example.md` says it instead. Before
"correcting" a sandbox alert that was filed `never`, check which mailbox it arrived in. That file is
a full copy of `email.md` plus one final rule that outranks the others — the copy is deliberate
(`classify.ts:78`) and it **will** drift, so diff the two when either changes. A prepended paragraph
was tried first and lost to a contradicting rule twelve lines below it; the sandbox rule has to be
last in the list and say that it is senior.

## What is not here

Phoenix holds traces and your judgement of them, nothing else. What was decided, what was sent and
what has been seen live in `steward.sqlite` and `herald.sqlite` and stay there — two homes for one
fact is how the previous repo ended up with a progress report contradicting its own ADR.

So Phoenix being down loses review history, never mail. Both services treat tracing as optional and
keep announcing without it.

```
docker compose -f deployment/phoenix/compose.yaml up -d     # start
docker compose -f deployment/phoenix/compose.yaml logs -f   # when it looks wrong
```

Its database is `data/phoenix/`, beside the services' own. Back that up and you have kept the
annotations; `docker compose down -v` cannot take them with it.

## If there is nothing to review

Most likely there is genuinely nothing: spans appear only when mail arrives, and an idle inbox at
~11 messages a day produces long gaps. `steward.cycle` lines with `"examined":0` in
`~/Library/Logs/mailroom/steward.log` confirm it.

You do not have to wait. Replaying old mail into a scratch workspace produces real spans from the
real model without touching the operational record, and without `herald` ever seeing it, so nothing
is announced twice:

```
QUEUE_ROOT=/tmp/r2-replay/queue STEWARD_DB=/tmp/r2-replay/steward.sqlite \
  node --env-file=.env services/steward/src/main.ts
```

Same binary, same code path, different directory — there is no replay flag, deliberately. Stop it
once `steward.cycle` appears. Verdicts are deterministic (temperature and seed are pinned), so a
replay classifies exactly as the live run did.

Other things that produce an empty screen:

- Both services log `"tracing":` at startup — `"off"` means `PHOENIX_OTLP_ENDPOINT` was not set.
- Phoenix rejects OTLP as JSON with a `415`. The exporter must be
  `@opentelemetry/exporter-trace-otlp-proto`; the HTTP/JSON one installs, runs happily, and never
  delivers a span.
