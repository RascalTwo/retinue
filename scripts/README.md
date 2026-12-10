# scripts

Machinery for keeping retinue itself in step across machines. Members bring their
own scripts; these are repo-level.

| | |
|---|---|
| `pc-retinue-pull.ps1` | What the PC's `retinue-pull` scheduled task runs, every 15 minutes, in the checkout it sits in (`RETINUE_DIR` names another). |
| `mac-post-commit` | The Mac's half: pushes `private/trunk` to the PC after every commit, in the background (log: `~/.agents/state/retinue-push/push.log`). Per-clone, so after a fresh clone: `ln -s ../../scripts/mac-post-commit .git/hooks/post-commit`. Without it nothing pushes, and the PC pulls nothing. |

**The direction is deliberate.** retinue has one writer — the Mac — so the Mac
pushes to a bare repo on the PC and the PC pulls `--ff-only`
from its own disk. Two writers would need a bare repo in the middle and a merge
both ways, which is what `steno`'s catalog genuinely does need; one writer needs
neither.

The PC → Mac hop works fine — `steno-sync` uses it every five minutes. It is plain
OpenSSH over the tailnet with the PC's key in the Mac's `authorized_keys`;
Tailscale SSH is **not** enabled on the Mac (`tailscale debug prefs` → `RunSSH:
false`), so no browser approval is involved in either direction.

⚠️ **Do not test that hop from inside an `ssh my-pc` session.** Outbound SSH
initiated from an inbound SSH session on the PC hangs until it is killed — the
session carries no user credentials. It looks exactly like a broken tailnet and
is purely an artifact of how you connected. Check `sync.log` and the scheduled
task's `LastTaskResult` instead; those run in the real session.

`--ff-only` because a non-fast-forward means something diverged on a machine that
should only ever consume. That should fail loudly, not merge.

## Publishing

`private/trunk` holds the real history and is never published. `../squash-to-main.sh`
snapshots its tree into one **parentless** commit and force-pushes that over `main`,
so the public repo carries the current tree and no history.

A pre-push guard enforces that invariant, installed per-clone by `drops.sh install`
from the owner's private overlay. Because this repo has **two** remotes —
a public one and the PC's bare mirror — it declares which is private:

```sh
git config --add drop.privateRemotes pc
```

Without that, pushing `private/trunk` to the PC matches `refs/heads/private/*`, fires
an auto-publish at GitHub from what is only a machine sync, and then blocks the push.
Hooks are per-clone, so this has to be re-run after a fresh clone.

**Register the task with S4U, not InteractiveToken.** `retinue-pull` was originally
registered as "run only when the user is logged on", which runs it on the interactive
desktop — so `powershell.exe` painted a visible console window on screen every 15
minutes. Switching the principal to S4U ("run whether the user is logged on or not",
no stored password) moves it to a non-interactive session and the window stops.
Setting `<Hidden>` does *not* help; that only hides the task in the Task Scheduler UI.
Nothing here needs the interactive session — the pull is `--ff-only` from a local path:

```powershell
$p = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$env:USERNAME" `
        -LogonType S4U -RunLevel Limited
Set-ScheduledTask -TaskName retinue-pull -Principal $p
```

`steno`'s two tasks had the same problem and the same fix, baked into the templates in
`members/steno/daemon/`.
