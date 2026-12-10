# app-scripts

Google Apps Script. **None of it runs on this machine**, and nothing in `services/` knows it exists.

This is the odd directory in a Node monorepo, so: these files are pasted into
[script.google.com](https://script.google.com), where Google stores and runs them on a trigger inside
the owner's own account. `npm test` does not cover them, `launchd` does not start them, and the copy
here is the editable source — not a deployed artifact.

## Why they live here anyway

Same job as `steward`, different surface. `steward` triages client work arriving as mail; these triage
it arriving as calendar invitations. Keeping them in one repo means one place to look when the
question is "what is automating my work life".

## Why they are not services

A `Mailbox` runs on this laptop, which is asleep half the time. These need to react to invitations
that land whenever they land, and Google will run them for free on hardware that is always up. Making
this a service would mean polling Calendar from here — more code, worse coverage, for a job the
platform already does.

## The hazard worth knowing

**The deployed copy can be edited in the browser, and this repo would never find out.** There is no
sync, no CI, nothing that fails when the two diverge. If a script behaves differently from what is
committed here, believe Google. Edit here, paste there, and treat any browser-side edit as a bug to
be brought back.

## Contents

- `colorize-calendar.gs` — colors client events on the primary calendar, hourly. Setup steps,
  the Script Properties it reads, and the matching rules are in the file's header.
