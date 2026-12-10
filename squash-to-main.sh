#!/usr/bin/env bash
# private trunk, public drop — publish the current tree as a fresh public drop.
#
# main is the PUBLIC face: always exactly ONE parentless commit. private/trunk is
# the private working branch (real history) and is never pushed. Each run snapshots
# private/trunk's tree into a fresh orphan commit and force-pushes it over main.
#
# Identical in every full-tree repo — the branch name is standardized so there is
# no per-repo config left to drift. The pre-push guard (scripts/drop-guard-pre-push.sh)
# enforces the invariant this script maintains.
set -euo pipefail

SRC=${DROP_SRC:-private/trunk}  # DROP_SRC: dry-run another branch before it lands
DST=main
REMOTE=origin

# --- Auto-select a gh account with push access (see viz-pages/deploy.sh for the why):
# gh's credential helper serves the ACTIVE account, so pushing main 403s when the active account
# can't write here. Export GH_TOKEN for a logged-in account that can — the helper honours it —
# rather than `gh auth switch`: the active account is never touched, so a concurrent publish or a
# killed run can't leave the wrong one active (both did, 2026-09-26). ---
gh_pick_pusher() {  # $1 = remote URL
  command -v gh >/dev/null 2>&1 || return 0
  case "$1" in *github.com*) ;; *) return 0 ;; esac
  local nwo acct token
  nwo="${1#*github.com[:/]}"; nwo="${nwo%.git}"
  [ "$(gh api "repos/$nwo" --jq '.permissions.push' 2>/dev/null)" = "true" ] && return 0
  for acct in $(gh auth status 2>/dev/null | sed -nE 's/.*Logged in to [^ ]+ account ([A-Za-z0-9_-]+).*/\1/p' | sort -u); do
    token="$(gh auth token -h github.com -u "$acct" 2>/dev/null)" || continue
    if [ "$(GH_TOKEN="$token" gh api "repos/$nwo" --jq '.permissions.push' 2>/dev/null)" = "true" ]; then
      export GH_TOKEN="$token"; echo "  ↳ gh: pushing as $acct (write access to $nwo)"; return 0
    fi
  done
  echo "  ⚠️  no logged-in gh account has write to $nwo — push may 403" >&2
}

# ponytail: orphan snapshot each run — main is a 1-commit mirror, never real history
# The message must carry NOTHING from the private side. It previously embedded the
# trunk's branch name, short SHA and last commit subject — which published a private
# commit message verbatim on every drop. A date is all the public side needs.
# The public tree is private/trunk's, minus every docs/adr/ (design notes stay private; links to
# them become their plain text). Layer 1 is that code reads private values from each member's config,
# so they are never in the tree; layers 2-4 below check that held. Built from an export in a throwaway
# index, so the working tree and index are untouched.
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
mkdir "$work/tree"; git archive "$SRC" | tar -x -C "$work/tree"
/usr/bin/find "$work/tree" -type d -path '*/docs/adr' -prune -exec rm -rf {} +
grep -rl --null --include='*.md' 'docs/adr/' "$work/tree" | xargs -0 -r perl -0pi -e 's/\[([^\]]+)\]\((?:[^)]*\/)?docs\/adr\/[^)]*\)/$1/g'
top="$(git rev-parse --show-toplevel)"
# Layer 2: values someone listed (the list lives outside the repo; no list refuses).
"$top/scripts/private-scan.sh" "$work/tree" || { echo "squash-to-main: private values in the public tree — nothing published" >&2; exit 1; }
# Layer 3: anything SHAPED like a private value, listed or not (an email, an IP, a home folder, a token).
python3 -I "$top/scripts/shape-scan.py" "$work/tree" || { echo "squash-to-main: something shaped like a private value — nothing published" >&2; exit 1; }
export GIT_INDEX_FILE="$work/index"
git --work-tree="$work/tree" add -A
tree=$(git write-tree)
unset GIT_INDEX_FILE

# Layer 4: a person reads only what is new since the last public snapshot (the whole tree the first
# time). The scans can't judge meaning ("the client's review on Tuesday"); this is where that is caught.
empty=$(git hash-object -t tree /dev/null)
base=$empty
if git remote get-url "$REMOTE" >/dev/null 2>&1 && git fetch -q "$REMOTE" "$DST" 2>/dev/null; then base=$(git rev-parse FETCH_HEAD^{tree}); fi
review="${PUBLISH_REVIEW:-$(git rev-parse --git-dir)/publish-review.diff}"  # inside .git: never published
git diff --no-color "$base" "$tree" > "$review"
echo "── what this publish adds or changes (vs ${base/#$empty/nothing public yet}) ──"
git diff --stat "$base" "$tree" | tail -25
echo "full diff: $review ($(grep -c '^+[^+]' "$review") added line(s))"
if [ "${DRY_RUN:-}" = 1 ]; then
  ( cd "$work/tree" && /usr/bin/find . -type f | sort ) > "${DRY_RUN_LIST:-/dev/null}"
  echo "dry run: scans clean, nothing committed or pushed"; exit 0
fi
if [ -t 0 ]; then
  read -r -p "Publish these changes? [y/N] " ok; [ "$ok" = y ] || [ "$ok" = Y ] || { echo "not published"; exit 1; }
elif [ "${PUBLISH_REVIEWED:-}" != 1 ]; then
  echo "squash-to-main: no terminal to ask; read $review, then rerun with PUBLISH_REVIEWED=1" >&2; exit 1
fi
msg="Snapshot $(date -u +%Y-%m-%d)"
commit=$(git commit-tree "$tree" -m "$msg")

git branch -f "$DST" "$commit"
gh_pick_pusher "$(git remote get-url "$REMOTE")"
git push --force "$REMOTE" "$DST"

echo "main -> $commit"
