#!/bin/bash
# Install log rotation for both services. Separate from the launchd installer on purpose: this is
# the only part of the deployment that needs root, and making the whole install ask for a password
# would be a worse trade than running two scripts.
#
# Re-running it is the upgrade path — it overwrites whatever is there.
#
#   ./deployment/newsyslog/install.sh
#
# macOS runs newsyslog every 30 minutes from com.apple.newsyslog, so nothing further is scheduled
# here. Force a rotation to check it works:
#
#   sudo newsyslog -F -v
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LOGS="$HOME/Library/Logs/mailroom"
USER_NAME="$(id -un)"
TARGET="/etc/newsyslog.d/mailroom.conf"

# newsyslog silently ignores a rule whose log file does not exist yet, so a fresh machine would
# install rotation that quietly does nothing until the first run of each service.
if [[ ! -f "$LOGS/steward.log" || ! -f "$LOGS/herald.log" ]]; then
  echo "No logs at $LOGS yet — run deployment/launchd/install.sh and let both services start first." >&2
  exit 1
fi

generated="$(mktemp)"
trap 'rm -f "$generated"' EXIT

sed -e "s|__LOGS__|$LOGS|g" -e "s|__REPO__|$REPO|g" -e "s|__USER__|$USER_NAME|g" \
  "$REPO/deployment/newsyslog/mailroom.conf" > "$generated"

echo "Installing $TARGET (needs sudo):"
echo
grep -v '^#' "$generated" | grep -v '^$'
echo

# 644 root:wheel — newsyslog ignores a config file that is group- or world-writable, and does it
# without saying why.
sudo install -o root -g wheel -m 644 "$generated" "$TARGET"

echo
echo "Installed. Checking newsyslog agrees with it:"
sudo newsyslog -n -v -f "$TARGET" || true

echo
echo "Force a rotation to prove it:  sudo newsyslog -F -v -f $TARGET"
echo "Then confirm the live log is being written to, not merely present:"
echo "  ls -la $LOGS && sleep 90 && ls -la $LOGS"
