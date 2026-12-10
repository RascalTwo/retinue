#!/usr/bin/env bash
# private-scan.sh [--tracked] <dir> — fail if any private value appears in <dir> (the public snapshot, or a member while scrubbing).
# The values live OUTSIDE this public repo, in $RETINUE_PRIVATE_PATTERNS (default ~/.config/retinue/private-patterns):
# one case-insensitive extended regex per line, # comments allowed. No list means no scan, which refuses rather than passes.
# --tracked scans only the files git tracks under <dir> (what a drop would publish), skipping caches and venvs.
set -euo pipefail
tracked=0; [ "${1:-}" = "--tracked" ] && { tracked=1; shift; }
dir="${1:?usage: private-scan.sh <dir>}"
list="${RETINUE_PRIVATE_PATTERNS:-$HOME/.config/retinue/private-patterns}"
[ -r "$list" ] || { echo "private-scan: no patterns file at $list — refusing (create it before publishing)" >&2; exit 2; }
pats="$(mktemp)"; trap 'rm -f "$pats"' EXIT
grep -vE '^[[:space:]]*(#|$)' "$list" > "$pats"
if [ "$tracked" = 1 ]; then
  hits="$(git -C "$dir" ls-files -z -- . | (cd "$dir" && xargs -0 grep -InEi -f "$pats" -- 2>/dev/null) | grep -vE '^[^:]*(package-lock\.json|\.lock):' || true)"
else
  hits="$(grep -rInEi -f "$pats" --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=__pycache__ --exclude='*.lock' --exclude='package-lock.json' "$dir" || true)"
fi
if [ -n "$hits" ]; then
  printf '%s\n' "$hits" | cut -c1-200
  echo "private-scan: $(printf '%s\n' "$hits" | wc -l | tr -d ' ') line(s) match a private pattern in $dir" >&2
  exit 1
fi
echo "private-scan: clean ($dir)"
