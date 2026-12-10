# Credentials

What the services hold, and how to mint it again. This exists because the first Gmail token was
created by hand and nobody wrote down how — so the second time was archaeology, and the third would
have been too.

## Gmail

`steward` holds `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and **one `GOOGLE_REFRESH_TOKEN_<n>` per
mailbox**, and it is the only component that talks to Google at all. `herald` has none of them.

One OAuth client serves every mailbox — only the token differs, because consent is per account.

**Nothing in `.env` records which mailbox a token opens.** `steward` asks Gmail on its first cycle
and uses whatever the token reports, which is what makes it impossible for configuration to name an
account it cannot actually open. So the account you choose on Google's screen *is* the
configuration.

### Adding a mailbox, or replacing a dead token

```
node --env-file=.env deployment/oauth/consent.ts     # add a mailbox — writes the next free slot
node --env-file=.env deployment/oauth/consent.ts 2   # replace the token already in slot 2
```

It prints a URL, waits on `http://127.0.0.1:8731`, and writes `GOOGLE_REFRESH_TOKEN_<n>` into `.env`
itself — the token is never printed, because a refresh token is a password for the mailbox. Then:

```
launchctl kickstart -k gui/$UID/com.r2.mailroom.steward
```

The log line `steward.start` reports how many mailboxes it loaded; the first cycle's `polled` count
says how many answered. A mailbox whose token Gmail refuses is announced to Discord by name and
skipped, and every other mailbox carries on.

Approving it goes through three screens, and the middle one looks like a failure and is not:

1. **Choose an account** — **the mailbox you want this token for.** Picking the wrong one does not
   fail; it adds a mailbox already being watched, twice. A Google Workspace account may also need a
   domain admin to allow this OAuth client for Gmail scopes.
2. **"Google hasn't verified this app"** — expected. The app (`r2-pa`) is "In production" but
   unverified, so it warns even though the developer it names is you. **Advanced → Go to r2-pa
   (unsafe)**.
3. **Consent** — Google describes the scope as "Read, compose, and send emails from your Gmail
   account". See the note on that below. **Continue**.

### The scope, and why it is wider than the job

`gmail.modify`. It replaced `gmail.readonly` on 2026-08-09 when slice 4 (`NEXT.md` **D**) started
removing the `UNREAD` label.

**The system only ever removes one label, but the scope Google makes you take to do that also allows
sending mail.** There is no narrower one: `gmail.labels` governs label *definitions*, not which
labels a message carries, so changing a message's labels needs `gmail.modify`. The consent screen's
wording is accurate about the scope and misleading about this code, which never composes or sends
anything — `markRead` in `services/steward/src/gmail.ts` is the only write in the repo, and it
passes `removeLabelIds: ["UNREAD"]` and nothing else.

`gmail.modify` deliberately does **not** include permanent deletion, which is the one thing this
system should never be able to do by accident.

Revoke at [myaccount.google.com/permissions](https://myaccount.google.com/permissions) — that kills
the refresh token, and `steward` then exits 1 on every cycle until a new one is minted.

### Things that will waste an afternoon if forgotten

- **The OAuth client must be of type "Desktop app".** Those accept any `http://127.0.0.1:<port>`
  redirect without registering it, which is why the script picks its own port and why there is
  nothing to set up in the Cloud Console first. A "Web application" client rejects the same request
  with `redirect_uri_mismatch` until the exact URI is added by hand.
- **`prompt=consent` is not optional.** Google returns a refresh token only on the *first*
  authorisation of an app. Re-consenting an app you have already authorised otherwise returns an
  access token and no refresh token — the flow appears to work and leaves you with a credential that
  dies in an hour.
- **The consent screen must stay "In production".** An app left in "Testing" issues refresh tokens
  that expire every seven days, and `steward` would silently stop watching once a week.
- **The app is unverified, with a 1-of-100 user cap.** Fine for one user. It is why screen 2 exists.
- **Scope changes need a new token, not a config edit.** Scopes are baked into the grant; editing
  `.env` does nothing until the flow is walked again.

## Discord

`herald` holds `DISCORD_BOT_TOKEN` and `DISCORD_OWNER_ID`: an owner-locked bot that can DM one
person. Rotated through the Discord developer portal; there is no scripted flow because there is no
consent step to script.
