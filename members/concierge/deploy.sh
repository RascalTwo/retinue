#!/usr/bin/env bash
# Builds concierge and puts it on the NAS. Run from Git Bash on the PC, which has the NAS key:
#   bash ~/retinue/members/concierge/deploy.sh
# The NAS side (compose.yaml, the Caddyfile in front) is homelab's nas-apps/concierge.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
config="$HOME/.config/concierge/env"  # KEY=value lines, see deploy.env.example
[ -r "$config" ] && . "$config"
homelab="${HOMELAB:?set HOMELAB (the path of the homelab checkout) in $config}"
NAS="${CONCIERGE_NAS:?set CONCIERGE_NAS (user@host of the NAS) in $config}"
SSH=(ssh -i "$HOME/.ssh/nas_ed25519" "$NAS")

cd "$here"
npm ci --no-audit --no-fund
npm run build

# The dataset first: copying into a plain folder that a dataset later mounts over would hide the files.
"${SSH[@]}" 'sudo zfs list -H tank/apps/concierge >/dev/null 2>&1 || sudo midclt call pool.dataset.create "{\"name\":\"tank/apps/concierge\",\"compression\":\"LZ4\",\"atime\":\"OFF\"}" >/dev/null'
# The secret is put there by hand once (see homelab's nas-apps/concierge/compose.yaml), so it never passes through here.
"${SSH[@]}" 'sudo test -f /mnt/tank/apps/concierge/env' || { echo "No /mnt/tank/apps/concierge/env on the NAS: create it with VOICE_SECRET=<switchboard's secret>, root 0600." >&2; exit 1; }
"${SSH[@]}" 'sudo install -m 644 -o 568 -g 568 /dev/stdin /mnt/tank/apps/concierge/Caddyfile' < "$homelab/nas-apps/concierge/Caddyfile"
tar -cf - dist dist-server | "${SSH[@]}" 'set -e; d=/mnt/tank/apps/concierge; sudo rm -rf $d/app.new; sudo mkdir $d/app.new; sudo tar -C $d/app.new -xf -; sudo chown -R 568:568 $d/app.new; sudo rm -rf $d/app; sudo mv $d/app.new $d/app'

"$homelab/nas-apps/deploy.sh" concierge
# A deploy with an unchanged compose.yaml keeps the old server in memory: restart it onto the new files.
"${SSH[@]}" 'for c in $(sudo docker ps -q --filter name=concierge); do sudo docker restart $c >/dev/null; done; sudo docker ps --filter name=concierge --format "{{.Names}} {{.Status}}"'
