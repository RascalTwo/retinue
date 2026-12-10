#!/bin/sh
# bg-rotate: once per workday, pick a random video-call background not yet shown this cycle and copy
# it over every target file (Zoom's custom background, Webex's, Meet's). When every background has
# been shown, the cycle restarts, so each one appears once every N workdays.
#
# Usage: rotate.sh [--force | --mode <name>]   --force picks a new one now, even on a weekend or a second time
# today. --mode points backgrounds/ at modes/<name>/ (work, branded, …), starts a fresh cycle and picks now.
# Config (~/.config/bg-rotate): backgrounds/ the pool, targets one per line: a file path to copy over,
# or `webp <W>x<H> <path>` to write a WebP of that size padded to the file's current size. Meet needs
# the padding: Chrome's database records each image's size, so the file must keep it.
# State (~/.local/state/bg-rotate): unused the pool not yet shown this cycle, last the date of the
# last pick, rotate.log.

PATH="/opt/homebrew/bin:$PATH"  # cwebp; launchd's PATH lacks Homebrew
C="${BG_ROTATE_CONFIG:-$HOME/.config/bg-rotate}"
S="${BG_ROTATE_STATE:-$HOME/.local/state/bg-rotate}"
today=$(date +%F)
if [ "$1" = "--mode" ]; then  # point the pool at modes/<name>, start a fresh cycle and pick now
  [ -d "$C/modes/$2" ] || { echo "no mode $2; modes: $(/bin/ls "$C/modes" | tr '\n' ' ')" >&2; exit 1; }
  [ -L "$C/backgrounds" ] || [ ! -e "$C/backgrounds" ] || { echo "$C/backgrounds is a folder; move it into modes/ first" >&2; exit 1; }
  ln -sfn "modes/$2" "$C/backgrounds" && : > "$S/unused" && echo "$today mode $2" >> "$S/rotate.log"
  set -- --force
fi
if [ "$1" != "--force" ]; then
  [ "$(date +%u)" -gt 5 ] && exit 0
  [ "$(cat "$S/last" 2>/dev/null)" = "$today" ] && exit 0
fi

# Drop images removed from the folder mid-cycle; when none are left, a new cycle: every image is unused again.
/bin/ls "$C/backgrounds/" | grep -xFf "$S/unused" > "$S/unused.tmp" 2>/dev/null; mv "$S/unused.tmp" "$S/unused"
[ -s "$S/unused" ] || /bin/ls "$C/backgrounds/" > "$S/unused"
n=$(wc -l < "$S/unused")
[ "$n" -gt 0 ] || { echo "no backgrounds in $C/backgrounds" >&2; exit 1; }
pick=$(sed -n "$(jot -r 1 1 "$n")p" "$S/unused")

write() {  # write <target>: copy the pick over it; errors go to stderr
  case "$1" in
    webp\ *) path=${1#webp * }; set -- $1
      size=$(stat -f %z "$path") &&
        cwebp -quiet -q 90 -resize "${2%x*}" "${2#*x}" "$C/backgrounds/$pick" -o "$S/day.webp" &&
        { [ "$(stat -f %z "$S/day.webp")" -le "$size" ] || { echo "the image is larger than the $size-byte slot" >&2; false; }; } &&
        { cat "$S/day.webp"; head -c $((size - $(stat -f %z "$S/day.webp"))) /dev/zero; } > "$path" ;;
    *) cp "$C/backgrounds/$pick" "$1" ;;
  esac
}

while IFS= read -r target; do
  case "$target" in ''|'#'*) continue ;; esac
  # The log keeps why a write failed: "Operation not permitted" means bg-rotate.app lacks Full Disk Access (README).
  err=$(write "$target" 2>&1 >/dev/null) || echo "$today could not write $target: $(echo $err)" >> "$S/rotate.log"
done < "$C/targets"

grep -vxF "$pick" "$S/unused" > "$S/unused.tmp"; mv "$S/unused.tmp" "$S/unused"
echo "$today" > "$S/last"
echo "$today $pick ($((n - 1)) left this cycle)" >> "$S/rotate.log"
