#!/bin/bash
# Install the daemon as a launchd user agent, so it starts at login and survives a crash.
#
# The plist beside this script is a template: the repo path is machine specific, so it is
# substituted here rather than committed as one person's absolute paths.
#
# Re-running this is the upgrade path - it replaces and restarts whatever is already loaded.
# Moving the member needs only a re-run; it does NOT need a rebuild, and that matters,
# because rebuilding revokes the macOS Accessibility grant (see README).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.mediapause.daemon"
TARGET="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ ! -f "$ROOT/config.json" ]; then
  echo "no config.json - copy config.example.json and fill in the shared token first" >&2
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents"
sed "s|__ROOT__|$ROOT|g" "$ROOT/mac/$LABEL.plist" > "$TARGET"

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true

# bootout is ASYNCHRONOUS. Bootstrapping straight after it fails with the
# gloriously unhelpful "Bootstrap failed: 5: Input/output error", because the
# label is still going away. Wait for it to actually be gone.
for _ in $(seq 25); do
  launchctl print "gui/$UID/$LABEL" >/dev/null 2>&1 || break
  sleep 0.2
done

launchctl bootstrap "gui/$UID" "$TARGET"

echo "loaded $LABEL"
echo "log:    $ROOT/mediapause.log"
echo "status: launchctl list | grep mediapause"
