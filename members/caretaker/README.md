# caretaker

My home lab assistant: a long-lived Claude Code session on the Windows PC that looks after the NAS (TrueNAS, its apps, Home Assistant), Lightsail `front`, the homelab repo and the PC itself. It's the only agent that talks to Home Assistant, through `ha.py` here (moved from ai-setup's `home-assistant` skill, now deleted), adds and checks outage monitors in Uptime Kuma through `kuma.py`, and keeps the Grocy inventory through ai-setup's `grocy` skill and its `grocy.py` (moved there 2026-12-09; `role.md` points to it). It does what it's told, and asks before anything hard to undo that it thought of itself.

## Using it

From any Claude Code session on the Mac, the `caretaker` skill sends it a message and reads the answer. By voice, tell the Operator "tell the caretaker to …"; it uses the same skill. On the PC, it's the `caretaker` tab in herdr's `caretaker` workspace, where you can watch it or type into it.

Under the skill, everything goes through `caretaker.py` on the PC:

| Command | Does |
|---|---|
| `ssh my-pc python ~/retinue/members/caretaker/caretaker.py send < message.txt` | Opens the caretaker if none is running, sends the message, prints its pane |
| `… caretaker.py wait` | Waits until it finishes, then prints its last answer |
| `… caretaker.py read` | Prints its last answer now |
| `… caretaker.py close-idle` | Closes it once untouched for 55 minutes (the scheduled task runs this) |

The message travels on stdin, so nothing in it is ever parsed by a shell.

## How it lives

- **It opens on demand.** `send` starts a new tab running Claude with `role.md` (who it is, what it looks after, how it acts) plus `role.local.md` (this lab's host names and paths) when none is open, and herdr's server when that isn't running.
- **It closes when idle.** The `caretaker-close-idle` scheduled task runs `close-idle` every 5 minutes. After 55 untouched minutes the tab closes, so the next one starts on the current AI setup.
- **It remembers through OptMem.** Its diary is in `~\.agents\state\caretaker\memory`, separate from the Operator's, and it writes durable knowledge to basic-memory too. Read it with `python ~\.optmem\memo wake` (with `MEMORY_DIR` set to that folder).
- **It works from the home directory.** It uses the PC's existing homelab clone (path in `role.local.md`), and its sops secrets with the age key already on this PC.

The design is in the ADR.

## Setup (on the PC)

- Machine facts: copy `role.local.example.md` to `~\.agents\state\caretaker\role.local.md` and fill it in (NAS and PC names, Home Assistant and Kuma URLs, homelab repo path). `caretaker.py` appends it to `role.md` as `role.generated.md` each time it opens the tab, and refuses to open without it.
- herdr's server: scheduled task `herdr-server`, at logon, not elevated, so both a normal terminal and ssh can attach. It runs `pythonw herdr_server.pyw`, which starts `herdr server` with no console window.
- Idle close: scheduled task `caretaker-close-idle`, every 5 minutes, `pythonw caretaker.py close-idle`.
- OptMem: `memo` copied to `~\.optmem\memo`, memory created with `MEMORY_DIR=~\.agents\state\caretaker\memory python ~\.optmem\memo init`.

- Uptime Kuma: run `python kuma.py setup --url <Kuma's URL> --username <name>` in PowerShell (no defaults). It asks for the Kuma password (hidden) and a 2FA code if there is one, and stores only the login token Kuma returns, in `~\.config\uptime-kuma\token`, readable only by you. Run it again after changing the Kuma password. Why it works this way: the ADR.
- Grocy: the API key is in `~\.config\grocy\token`, readable only by you. Replace it with `python ~/.agents/ai-setup/skills/grocy/grocy.py setup --url <Grocy URL>` in PowerShell.
- Claude Code trusts the home directory: `hasTrustDialogAccepted` is true for the home directory in `~\.claude.json`, set by hand. Answering the trust prompt in a caretaker tab didn't save it on Windows (it stayed false), and without it every new caretaker stops at that prompt and `send` fails with "didn't become ready in 90 s".

`log.jsonl` in `~\.agents\state\caretaker\` has every open, send, close and error. Test with `python -m unittest`.
