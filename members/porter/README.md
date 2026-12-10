# porter

Every workday at 18:00, carries finished screen recordings (`~/Movies/*.mkv`) from this Mac to the home PC's `raw` share, into its `Recordings` folder, then deletes them here. It replaces running `~/Desktop/Desktop/Code/scriptz/move-movies-to-usb-drive.py` by hand.

## What it does

- **What moves:** a recording moves only when steno has transcribed it on this Mac, its record in `~/steno-data/records/<machine>/` is at least 10 minutes old, and no process has the file open. Clerk reads only this Mac's records, and once a file moves, steno re-files its record under the PC, so moving earlier would hide the recording from clerk. The open-file check keeps an OBS recording in progress here.
- **How:** copy to a hidden `.porter-partial` file, compare sha256 with the original, rename, then delete the Mac's copy. A failed check deletes the partial copy and keeps the original. A file already on the PC is never overwritten: an identical one means an earlier run copied it and died, so only the Mac's copy is deleted. A different file with the same name is skipped and logged.
- **When it does nothing:** off the home network (Tailscale must reach the PC directly on the LAN prefix in `PORTER_LAN`, so the job never pushes gigabytes over a hotspot), or the PC is asleep and the share won't mount. Whatever was skipped goes the next day.
- **Mounting:** if `/Volumes/raw` is missing, `open $PORTER_SHARE` has Finder mount it with the password saved in the keychain.

Settings are environment variables, or `KEY=value` lines in `~/.config/porter/env`; see the docstring at the top of `porter.py`. `PORTER_SHARE` (the PC share's `smb://` URL) and `PORTER_LAN` (the PC's LAN prefix as `tailscale status` shows it, empty to skip the check) have no default: porter exits naming the missing one. See `env.example`.

## Files

| Path | |
|---|---|
| `~/Library/Logs/porter.log` | one line per recording moved or kept, and why |

## Setup

```bash
d=$PWD l=com.r2.porter
sed -e "s#{script}#$d/porter.py#" -e "s#{log}#$HOME/Library/Logs/porter.log#" daemon/$l.plist > ~/Library/LaunchAgents/$l.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/$l.plist
```

The job runs Homebrew's `python3.14`, not `/usr/bin/python3`: macOS denies an Apple binary access to network volumes under launchd without ever prompting, so every copy failed with `Operation not permitted`. The first run asks to allow access to network volumes; allow it once. A Homebrew Python upgrade may ask again.

Run by hand with `python3 porter.py --dry-run` (shows what would move) or `python3 porter.py`, or as launchd runs it with `launchctl kickstart gui/$(id -u)/com.r2.porter`.

Test with `python3 porter.test.py` (temp dirs, touches no share or network).
