# mailroom

Automations that watch things I'd otherwise have to watch myself, and interrupt me only when
interrupting me is the right call.

Not one system. A handful of small ones that each do a job and talk through files. The first two
watch my email.

## The idea in one paragraph

Every message that arrives gets sorted into one of four piles: tell me **now**, tell me at the
**day** boundary, tell me at the **week** boundary, or **never**. A second service picks up each pile
on its own schedule and says it out loud in plain English. The sorting is a judgement call, so it is
recorded, reviewable, and expected to be wrong at first — the point of writing every decision down is
that being wrong becomes fixable rather than annoying.

## The two services

### `steward` — decides

Owns the Gmail credentials and `steward.sqlite`. Nothing else in the system talks to Gmail.

Polls the inbox, hands each new message to a model, and gets back one of `now` | `day` | `week` |
`never`. Every decision is recorded — including `never` — because the mistakes worth finding are the
ones nobody was told about. That table is permanent and is the dataset everything later is built on.

Messages bound for `now`, `day` or `week` are written into the queue. `never` is recorded and goes no
further.

A queue entry carries the whole original message and nothing else:

```jsonc
{
  "id": "a6640cca-…",                    // this entry
  "receivedAt": "2026-08-07T22:15:08Z",  // when Gmail received it, not when steward saw it
  "type": "gmail",                       // the source; names the key its payload lives under
  "gmail": { "id": "19fde4b66c2ae8ab", "raw": "<RFC 822, base64url>" }
}
```

Uncurated in the strongest sense — `raw` is the entire message, byte for byte, and sender, subject,
body and links are all derived from it by whoever needs them. `steward` is the only component that
can reach Gmail, so anything it does not carry across is gone for good. An earlier version flattened
HTML to text before spooling and silently discarded every link in the inbox.

The queue carries **no judgement**. Which model classified it, when, and why are `steward`'s own
facts and live only in `steward.sqlite` — see ADR 0003.

`steward` also drains `queue/mark-read/`, which is how it stays the only thing holding write access
to the mailbox.

### `herald` — announces

Owns Discord and `herald.sqlite`. No Gmail credentials, no access to `steward.sqlite`.

Polls `queue/now/` every minute and the other buckets on a schedule from config. Mail it finds, a
model turns into plain English; an alert or a meeting's action items arrive already in words or
already structured, and are rendered without one. `now` is usually one message; `day` and `week` are piles. Same job,
different sizes — the difference is statistical, not structural, and the code says so: all three go
through one drain, and the only thing that varies is how many entries reach the model at once.

A batch becomes one message: a sentence framing the pile, then one line per item, ordered by how
much each wants an answer. Each line carries its own way back to the original, because a briefing
you cannot jump into is a list of subject lines, which is what the inbox already is. The model
leaves the framing sentence out when there is only one item — so a `now` announcement looks exactly
as it always has. Messages are split only when Discord's 2000 characters demand it, never on a
count.

`day` and `week` are latency tolerances, so a pile may be delivered more than once in its period —
morning covers overnight, evening covers the day. `herald` records which boundary it last delivered
for, because it wakes every sixty seconds and has to tell "already sent" from "due" even when the
pile is empty.

On a **successful** send it writes a mark-read request and then deletes the entry — for each entry
the message actually covered, and no others. An entry the model left out of a digest was never
announced, so it stays queued for the next delivery rather than being cleared along with its
neighbours. It records what it wrote, because "was that a good message?" is a different question
from "was that the right bucket?" and they need separate answers.

There is no degraded wording when the model is unreachable. Entries clear on delivered, so an
outage delays mail and cannot lose it — the pile goes out properly once the model is back. The
fallback that used to fire instead only ever ran when `steward` had already classified successfully
against the same Ollama, so it guarded a window that barely existed while costing a second code
path.

**The outage is said out loud rather than only logged**, because delayed-but-silent is
indistinguishable from a quiet inbox. `steward` is the only service that can notice — a model that
will not classify spools nothing, so `herald` sees nothing missing — and `herald` is the only one
that can speak, so the noticing travels down the queue as an `alert` entry and is announced once,
with an all-clear when the model returns.

## Why two services and not one

They fail differently and they are reviewed differently. `steward` failing means bad judgement;
`herald` failing means you weren't told. Splitting them also means `herald` can be built and tested
against hand-written JSON with no Gmail, no credentials and no database — which is the real payoff.

Everything else stays out of both. A third service to perform mark-as-read was considered and
rejected: its whole job is one API call, and it would have put Gmail credentials in two places
instead of one, which is the property the split exists to protect.

## The queue

A spool directory, one file per entry:

```
queue/
  now/  day/  week/  mark-read/
```

Written as `<name>.tmp` then `rename()`d into place. Rename is atomic, so a reader never sees a
half-written entry and **no locking is needed anywhere**. One writer, one deleter, no shared mutable
file.

**Entries are cleared on delivered, never on read.** A crash between picking an entry up and sending
it must re-send, not drop. A duplicate notification is a nuisance; a silently dropped one is the
failure this whole system exists to prevent.

These do not have to be files forever. They are files because files are the simplest thing that is
also correct here.

## The contract

`contracts/` holds Zod schemas, one per message type, imported by both services. Changing the shape
breaks compilation on both sides — that is the enforcement.

Both ends validate: `steward` before writing, `herald` after reading. The second is not paranoia
about the first. The realistic failure is **version skew** — `herald` reading an entry written by an
older `steward` after one is deployed and the other isn't. Types cannot catch that, because the file
on disk was written by a different build.

An entry that fails validation moves to `rejected/` and `herald` reports that the folder is
non-empty. It must never crash the service and must never block the queue behind it.

## Read state follows delivery

Mail is marked read when it reaches me, not when it is classified.

Classifying a `week` item on Monday and marking it read immediately would leave five days where the
inbox says handled and I have seen nothing — and if `herald` dies in between, the message is marked
read, cleared from nothing, and looks dealt with. Read means *I* have seen it. Only `herald` knows
that, and only `steward` can act on it, hence the return queue.

Gmail labels were considered as a "the robot has seen this" marker and dropped: read-on-delivery
already carries that signal, and a label nobody reads is a write for its own sake.

## Review and observability

**Phoenix.** Traces from both services, thumbs up/down with a written reason, annotations rolled into
datasets. There is no bespoke review UI — see ADR 0002.

The split that keeps this from duplicating itself: the services' own SQLite is the operational
record — what was decided, what was sent. Phoenix holds traces and my judgement of them. Different
facts, one home each.

## Slice 2 — built

> `herald` drains `day` and `week` on a schedule from config, one message per pile.

All four piles now do something. The drain that does it is the same one `now` goes through — see
`herald` above for why that is one code path rather than two.

## Slice 1 — built

> `steward` polls (read-only) → classifies → records → queues. `herald` picks up `now` → composes →
> Discord → requests mark-read → deletes the entry.

Built and run end to end against the real inbox and a real Discord DM on 2026-08-08. What is left
is in [`docs/NEXT.md`](docs/NEXT.md).

`day` and `week` accumulated unsent on purpose at first, so I could read what it *would* have told
me before it was allowed to tell me. That served its purpose, and slice 2 below now sends them.

Not in slice 1: Gmail writes, labels, Microcks, review UI, a second inbox. **Two of those have since
landed and one never will.** Gmail writes are slice 4, built 2026-08-09. Phoenix came off the list on
2026-08-08, because ADR 0002 requires traces from both services *from the start* and judging the
classifier was the next thing that mattered — the exclusion and the ADR could not both hold. The
review *UI* remains excluded and is meant to stay that way: what got built instead was a way to speak
judgements into Phoenix's own API, which is why ADR 0002 still stands. Reviewing is
[`docs/REVIEWING.md`](docs/REVIEWING.md).

Labels and Microcks are still out. **A second inbox is built** — J landed 2026-08-09, and a second *kind* of inbox is half-built: `NEXT.md` **M**, an Outlook mailbox watched through the browser because it has no API this system may use.

`steward` watches any number of Gmail mailboxes: one process, one database, one queue, one `herald`,
one merged set of piles. A mailbox is a `GOOGLE_REFRESH_TOKEN_<n>` and nothing else, because the
address it opens is asked of Gmail rather than configured. Inbox #1 is `you@personal.example`
and is still the only one live; the second is a `consent.ts` run away.

**Done means:** I leave it running and don't mute it. Every previous version of this failed that
test, and no other metric caught it.

## Later, each with a known home

| | where it lands |
|---|---|
| ~~A health channel, so a model outage is announced rather than merely logged~~ | **built 2026-08-09** — `AlertEntry`, the second member of `QueueEntry`, exactly where this predicted it would land |
| ~~Gmail writes (mark-read)~~ | **built 2026-08-09** — `users.messages.modify` removing `UNREAD`, from `steward` alone. Refused until the token is re-consented for `gmail.modify`, and refusal is survivable: requests are kept and drain when the scope lands |
| A `deadline` field, so mail with a real deadline beats its bucket | the classifier, once a scheduler consumes it |
| ~~A second mailbox~~ | **built 2026-08-09** — a cursor per mailbox, `(source, gmail_id)` as the key, a token per mailbox, and a prompt per mailbox that falls back to the shared one |
| Dropping queued entries I already read myself | `steward`, on poll — it holds the Gmail connection |
| ~~Slack~~ → any second destination | a second sender behind `herald`'s interface — `NEXT.md` **K**. The plumbing is one `send(text)`; what has to be decided first is what "delivered" means for read state when there are two |
| Push via Pub/Sub `watch()` instead of polling | `steward`, when ≤60s isn't fast enough |
| promptfoo, DSPy, GEPA | once there is a dataset worth optimising against |

## Credentials — both satisfied

Neither had to be created. Both were carried over from `r2-pa` and **verified against the live APIs
on 2026-08-08**, not merely found: `claude auth status` and its equivalents can report healthy while
a token is dead, so each was exercised with a real call.

1. **Google Cloud OAuth client** — project **`r2-pa-assistant`**, publishing status **"In
   production"**, checked in the console rather than assumed. That matters: an app left in "Testing"
   issues refresh tokens that expire every 7 days and the service would silently stop watching once
   a week. Scope was **`gmail.readonly`** through slices 1-3, which is exactly what reading needs and
   nothing more; slice 4 needs **`gmail.modify`** to remove the `UNREAD` label, and that is a
   *restricted* scope — re-consenting goes through the unverified-app screen.
2. **Discord bot** — owner-locked, confirmed it can open a DM channel to the owner.

Ollama must also be running locally, with the classifier model pulled.

### If `.env` is ever lost

`.env` is gitignored and this repo holds the only copy. The values originated in
[`../r2-pa/.env`](../r2-pa) under different names — `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET` /
`GMAIL_REFRESH_TOKEN` became `GOOGLE_*` here; `DISCORD_BOT_TOKEN` and `DISCORD_OWNER_ID` carried over
unchanged. `.env.example` lists every variable with its reasoning.

Reaching the Google console for this project needs a browser, not `gcloud`: the CLI on this machine
is signed in to the work account, and the console URL must carry
`?authuser=you@personal.example` or Google resolves it to the wrong identity.

## Open questions

- **Which model classifies.** Running on **`gemma4:12b`**, still an unmeasured guess as to whether it
  is *good* enough — what it *costs* is settled. Measured 2026-08-09 over 16 real messages, **~11
  seconds each**, so a 50-message cycle is about 9 minutes. It was 52.6s until thinking was turned
  off; the older "~35 seconds" here and in `docs/NEXT.md` was reaching for that number and
  undershooting it.
  Settling it means labelling real classifications in Phoenix until the hard cases have accumulated
  — not r2-pa's corpus, whose three buckets do not map onto these four and which is deprecated
  anyway. See [`docs/NEXT.md`](docs/NEXT.md) task B. Whatever is chosen, **pin temperature and seed
  to 0** — see `CLAUDE.md`.
- **Bucket boundaries.** "Day" and "week" are latency tolerances, not delivery times; the delivery
  times are config. What actually belongs in each is unknown until I've watched it sort real mail.
  Two rules have already been earned this way, from a first pass over 14 real messages: mail the
  recipient triggered themselves (sign-in links, one-time codes) is `now`, and money actually moving
  is `now` while a bank's scheduled daily digest is `never` — the test is whether something
  happened, not who sent it.

## Prior art

[r2-pa](../r2-pa) is the previous attempt, kept for reference and turned off. It ran for two weeks
against a real inbox and its post-mortem is ADR 0001.

Its labelled corpus at `../r2-pa-corpus/corpus.jsonl` was carried forward as the one useful artifact
and has since been **set aside, not deleted**. Its 286 rows label r2-pa's `urgent`/`normal`/`low`
taxonomy, which does not map onto these four buckets — `never` has no counterpart, and the
`low → week` versus `low → never` call is exactly the one that matters. Labels come from real mail
through Phoenix instead. Nothing here reads that file.
