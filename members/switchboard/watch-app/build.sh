#!/usr/bin/env bash
# Builds the watch app. concierge's public address is not in the repo: put CONCIERGE_URL=https://... in ~/.config/switchboard/env (or the environment).
# This writes src/pkjs/config.js and package.json (both gitignored) from it, then runs `pebble build`. Needs src/pkjs/secret.js as before.
set -euo pipefail
cd "$(dirname "$0")"
env_file="$HOME/.config/switchboard/env"
[ -n "${CONCIERGE_URL:-}" ] || CONCIERGE_URL="$(sed -n 's/^CONCIERGE_URL=//p' "$env_file" 2>/dev/null | tail -n 1 | tr -d "\"'")"
[ -n "$CONCIERGE_URL" ] || { echo "set CONCIERGE_URL (concierge's public address, https://...) in $env_file" >&2; exit 1; }
host="${CONCIERGE_URL#*://}"; host="${host%%/*}"
printf "module.exports = '%s';\n" "$CONCIERGE_URL" > src/pkjs/config.js
sed "s/{{HOST}}/$host/" package.template.json > package.json
pebble build "$@"
