# bg-rotate

Every workday morning, changes my video-call background to a random image from a folder. It picks from the images not yet shown this cycle; once all of them have been shown, the cycle starts over, so with N images each one shows once every N workdays. It knows nothing about the images: whatever is in the folder is the pool.

## What it does

- **The pool:** every file in `~/.config/bg-rotate/backgrounds/`, a link to the active mode's folder. Use 16:9 images (1920×1080). An image added mid-cycle joins at the next cycle; one removed mid-cycle is never picked.
- **Modes:** each folder in `~/.config/bg-rotate/modes/` is a mode, filled by hand. `rotate.sh --mode <name>` switches to it, starts a fresh cycle and changes the background now. For example, a work badge mode: the official work backgrounds with the company badge in the top-right corner (`branded`), and the same images with that badge painted out by LaMa inpainting (`work`; `uvx --python 3.11 iopaint run --model=lama --device=cpu --image=<in> --mask=<mask> --output=<out>`, the mask a white rounded rectangle over the badge on black 1920×1080). An image whose logo is painted into the photo can't be cleaned that way, so leave it out.
- **How an app's background changes:** each app keeps the custom background you selected as a file. `rotate.sh` copies the day's pick over that file, so the app's selection stays the same while the picture behind it changes. Each target is one line of `~/.config/bg-rotate/targets`.
- **Zoom:** `zoom.us/data/VirtualBkgnd_Custom/<uuid>`, the only file in that folder.
- **Webex:** `Cisco Spark/virtual_backgrounds/<user-uuid>/<uuid>`. Webex keeps several here and stores which one is selected somewhere unreadable, but it reads only the selected one at launch, so the most recently accessed file is the one: `stat -f '%Sa %N' */*`. If you select a different background in Webex, update the target line.
- **Google Meet:** Meet keeps uploaded backgrounds in Chrome's IndexedDB, not a file you pick, so `rotate.sh` writes straight into the blob files behind the custom background selected in Meet: a 1280×720 WebP and a 120×68 thumbnail under `Chrome/Default/IndexedDB/https_meet.google.com_0.indexeddb.blob/`. Chrome's database records each blob's size, so the `webp` target lines pad the image to the file's current size. Meet shows the new image after Chrome is closed and reopened. Writing into Chrome's folder needs Full Disk Access for `bg-rotate.app` (see Setup); without it every run logs `could not write webp … Operation not permitted`. After selecting a different background in Meet, its blob files change: find the pair modified when you selected it (`ls -lt` in that folder) and update the two `webp` lines in `targets`.
- **When:** 06:00 Monday to Friday, and at login. `rotate.sh` exits at once on a weekend or if it already picked today. `rotate.sh --force` picks a new one now.

## Files

| Path | |
|---|---|
| `~/.config/bg-rotate/` | `modes/<name>/` each mode's images, `backgrounds` a link to the active mode, `targets` |
| `~/.local/state/bg-rotate/` | `unused` the pool not yet shown this cycle, `last` the date of the last pick, `rotate.log` one line per pick and one per failed write with the reason, `zoom-original.bak`, `webex-original.bak` and `meet-original-*.webp` each app's background as it was before install |
| `~/Applications/bg-rotate.app` | a one-line AppleScript app that runs `rotate.sh`, built in Setup; it exists so macOS has an app to grant Full Disk Access to, since `/bin/sh` launched by launchd can't hold one |

## Setup

From this folder:

```bash
d=$PWD s=~/.local/state/bg-rotate l=com.r2.bg-rotate a=~/Applications/bg-rotate.app
mkdir -p "$s"  # launchd creates the log file, never its folder
osacompile -o "$a" -e "do shell script \"/bin/sh '$d/rotate.sh'\""
plutil -insert LSUIElement -bool true "$a/Contents/Info.plist" && codesign -f -s - "$a"  # no Dock icon; re-sign after the edit
sed -e "s#{app}#$a#" -e "s#{state}#$s#" daemon/$l.plist > ~/Library/LaunchAgents/$l.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/$l.plist
```

Then grant Full Disk Access in System Settings → Privacy & Security → Full Disk Access: add `bg-rotate.app` and turn it on. macOS may list it twice, as `bg-rotate.app` and as `applet` (its inner program): **both must be on**, or the off one wins. At install on 2026-10-21 macOS recorded only `applet`, turned off, and every Meet write failed for five weeks; adding `bg-rotate.app` on 2026-11-25 changed nothing until `applet` was turned on too. Check with `sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" "select client, auth_value from access where client like '%bg-rotate%'"` (2 is allowed, 0 denied; needs Full Disk Access in your terminal).

The grant is bound to the app's code hash, so rebuilding the app (a new path to `rotate.sh`, say) needs a re-grant: remove the old entries with **−** and add the app again. Editing `rotate.sh` needs nothing, because the app only names it.

To check a run end to end: `rm ~/.local/state/bg-rotate/last; open -g -j -W ~/Applications/bg-rotate.app; tail -3 ~/.local/state/bg-rotate/rotate.log`. Running `rotate.sh` from a terminal tests the terminal's permissions, not the app's.


Test with `sh rotate.test.sh` (temp dirs, touches no app).
