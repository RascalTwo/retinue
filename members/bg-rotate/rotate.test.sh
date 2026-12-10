#!/bin/sh
# rotate.sh against a temp pool of 3: a full cycle shows each once, then the pool refills; a second
# run the same day does nothing; every target gets the pick. Run: sh members/bg-rotate/rotate.test.sh
set -u
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d); export BG_ROTATE_CONFIG="$t" BG_ROTATE_STATE="$t"
fail=0; ok() { echo "ok - $1"; }; no() { echo "FAIL - $1"; fail=1; }
mkdir "$t/backgrounds"; for i in a b c; do echo "$i" > "$t/backgrounds/$i.png"; done
printf '# a comment\n%s\n%s\n' "$t/zoom" "$t/webex" > "$t/targets"

for _ in 1 2 3; do sh "$here/rotate.sh" --force; done
shown=$(awk '{print $2}' "$t/rotate.log" | sort | tr '\n' ' ')
[ "$shown" = "a.png b.png c.png " ] && ok "a cycle shows each once" || no "a cycle shows each once (got: $shown)"
cmp -s "$t/zoom" "$t/webex" && [ -s "$t/zoom" ] && ok "every target gets the pick" || no "every target gets the pick"

sh "$here/rotate.sh" --force
[ "$(wc -l < "$t/unused")" -eq 2 ] && ok "the pool refills after a cycle" || no "the pool refills after a cycle"

printf 'gone.png\n' > "$t/unused"; : > "$t/rotate.log"  # only a removed image is left unused
sh "$here/rotate.sh" --force
! grep -q "gone.png\|could not write" "$t/rotate.log" && ok "an image removed mid-cycle is never picked" || no "an image removed mid-cycle is never picked"

date +%F > "$t/last"; before=$(wc -l < "$t/rotate.log")
sh "$here/rotate.sh"
[ "$(wc -l < "$t/rotate.log")" -eq "$before" ] && ok "a second run the same day does nothing" || no "a second run the same day does nothing"

rm -rf "$t"

# --mode: the pool becomes modes/<name>, a fresh cycle starts and a pick is made at once; an unknown mode changes nothing.
t=$(mktemp -d); export BG_ROTATE_CONFIG="$t" BG_ROTATE_STATE="$t"
mkdir -p "$t/modes/work" "$t/modes/home"; echo w > "$t/modes/work/w.png"; echo h > "$t/modes/home/h.png"
: > "$t/targets"; printf 'w.png\n' > "$t/unused"
sh "$here/rotate.sh" --mode home
[ "$(tail -1 "$t/rotate.log" | awk '{print $2}')" = h.png ] && ok "--mode picks from the new mode now" || no "--mode picks from the new mode now"
sh "$here/rotate.sh" --mode nope 2>/dev/null
[ $? -ne 0 ] && [ "$(readlink "$t/backgrounds")" = modes/home ] && ok "an unknown mode fails and changes nothing" || no "an unknown mode fails and changes nothing"
rm -rf "$t"

# webp targets (Meet): a real image, encoded and padded to the slot's size; a missing slot is not created.
t=$(mktemp -d); export BG_ROTATE_CONFIG="$t" BG_ROTATE_STATE="$t"
mkdir "$t/backgrounds"
echo iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg== | base64 -d > "$t/backgrounds/x.png"
head -c 5000 /dev/zero > "$t/slot"; head -c 10 /dev/zero > "$t/tiny"
printf 'webp 16x9 %s\nwebp 16x9 %s\nwebp 16x9 %s\n' "$t/slot" "$t/missing" "$t/tiny" > "$t/targets"
sh "$here/rotate.sh" --force
[ "$(stat -f %z "$t/slot")" -eq 5000 ] && [ "$(head -c 4 "$t/slot")" = RIFF ] && ok "a webp target is padded to its size" || no "a webp target is padded to its size"
[ ! -e "$t/missing" ] && grep -q "could not write webp 16x9 $t/missing: .*No such file" "$t/rotate.log" && ok "a missing webp slot is logged with why, not created" || no "a missing webp slot is logged with why, not created"
[ "$(stat -f %z "$t/tiny")" -eq 10 ] && grep -q "could not write webp 16x9 $t/tiny: the image is larger than the 10-byte slot" "$t/rotate.log" && ok "an image too big for its slot is logged, the slot untouched" || no "an image too big for its slot is logged, the slot untouched"
rm -rf "$t"
exit $fail
