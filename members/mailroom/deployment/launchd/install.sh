#!/bin/bash
# Install both services as launchd user agents, so they start at login and survive a crash, and
# clerk, which is a script launchd runs every five minutes rather than a service.
#
# The plists in this directory are templates: the repo path and the `node` path are machine
# specific, so they are substituted here rather than committed as one person's absolute paths.
#
# Re-running this is the upgrade path — it replaces and restarts whatever is already loaded.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# Homebrew's node first: it is the one granted Full Disk Access, which launchd jobs inherit by path.
NODE="$(command -v /opt/homebrew/bin/node || command -v node)"
# The Outlook source spawns `npx @playwright/mcp`, and npx is not on launchd's PATH any more than
# node is — it lives wherever this machine's node does, commonly under nvm. Resolved here rather
# than committed, for the same reason as NODE. An absent npx is not fatal: the browser source simply
# reports itself down, and only that source.
NPX="$(command -v npx || true)"
if [ -z "$NPX" ]; then
  echo "warning: npx not found — Outlook mailboxes (OWA_URL_<n>) will report themselves down." >&2
  NODE_BIN="/usr/local/bin"
else
  NODE_BIN="$(dirname "$NPX")"
fi
LOGS="$HOME/Library/Logs/mailroom"
AGENTS="$HOME/Library/LaunchAgents"

# launchd will not create the log directory, and a missing one fails the job with a bare status 2.
mkdir -p "$LOGS" "$AGENTS"

for service in steward herald clerk; do
  label="com.r2.mailroom.$service"
  target="$AGENTS/$label.plist"

  sed -e "s|__REPO__|$REPO|g" -e "s|__NODE__|$NODE|g" -e "s|__LOGS__|$LOGS|g" \
    -e "s|__NODE_BIN__|$NODE_BIN|g" \
    "$REPO/deployment/launchd/$label.plist" > "$target"

  # bootout first so a re-run replaces the old definition instead of erroring on a loaded label.
  launchctl bootout "gui/$UID/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$UID" "$target"

  echo "loaded $label"
done

echo
echo "logs:   $LOGS"
echo "status: launchctl list | grep r2.mailroom"
echo "tail:   tail -f $LOGS/steward.log"
echo "stop:   launchctl bootout gui/$UID/com.r2.mailroom.steward"
echo
echo "Nothing here bounds those log files. Once both services have started, install rotation:"
echo "  ./deployment/newsyslog/install.sh   # needs sudo, once"
