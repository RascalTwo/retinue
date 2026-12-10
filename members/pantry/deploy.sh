#!/usr/bin/env bash
# Builds pantry and puts it on the NAS. Run from Git Bash on the PC, which has the NAS key:
#   bash ~/retinue/members/pantry/deploy.sh
# The NAS side (compose.yaml, the Caddyfile in front) is homelab's nas-apps/pantry.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
config="$HOME/.config/pantry/env"  # KEY=value lines, see deploy.env.example
[ -r "$config" ] && . "$config"
homelab="${HOMELAB:?set HOMELAB (the path of the homelab checkout) in $config}"
NAS="${PANTRY_NAS:?set PANTRY_NAS (user@host of the NAS) in $config}"
SSH=(ssh -i "$HOME/.ssh/nas_ed25519" "$NAS")

cd "$here"
npm ci --no-audit --no-fund
npm run build

# The dataset first: copying into a plain folder that a dataset later mounts over would hide the files.
"${SSH[@]}" 'sudo zfs list -H tank/apps/pantry >/dev/null 2>&1 || sudo midclt call pool.dataset.create "{\"name\":\"tank/apps/pantry\",\"compression\":\"LZ4\",\"atime\":\"OFF\"}" >/dev/null'
# The secrets are put there by hand once (see homelab's nas-apps/pantry/compose.yaml), so they never pass through here.
for f in env app.env; do
  "${SSH[@]}" "sudo test -f /mnt/tank/apps/pantry/$f" || { echo "No /mnt/tank/apps/pantry/$f on the NAS: see homelab's nas-apps/pantry/compose.yaml." >&2; exit 1; }
done
"${SSH[@]}" 'sudo install -m 644 -o 568 -g 568 /dev/stdin /mnt/tank/apps/pantry/Caddyfile' < "$homelab/nas-apps/pantry/Caddyfile"
tar -cf - dist dist-server | "${SSH[@]}" 'set -e; d=/mnt/tank/apps/pantry; sudo rm -rf $d/app.new; sudo mkdir $d/app.new; sudo tar -C $d/app.new -xf -; sudo chown -R 568:568 $d/app.new; sudo rm -rf $d/app; sudo mv $d/app.new $d/app'

# The local product copies (copies/copies.py): the script, and its daily TrueNAS cron job, made once. Only errors
# reach the job's stderr, which TrueNAS emails; everything else goes to sources/copies.log.
"${SSH[@]}" 'sudo install -m 755 -o 568 -g 568 /dev/stdin /mnt/tank/apps/pantry/copies.py' < copies/copies.py
desc='pantry: refresh the local product copies (retinue members/pantry/copies)'
job='{"user":"apps","description":"'"$desc"'","command":"cd /mnt/tank/apps/pantry/sources && nice -n 19 ionice -c 3 /usr/bin/python3 /mnt/tank/apps/pantry/copies.py refresh >> copies.log 2>&1 || { tail -n 5 copies.log >&2; exit 1; }","schedule":{"minute":"30","hour":"3","dom":"*","month":"*","dow":"*"},"stdout":true,"stderr":false,"enabled":true}'
"${SSH[@]}" "sudo midclt call cronjob.query '[[\"description\",\"=\",\"$desc\"]]' | grep -q '\"id\"' || sudo midclt call cronjob.create '$job' >/dev/null"
"$homelab/nas-apps/deploy.sh" pantry
# A deploy with an unchanged compose.yaml keeps the old server in memory: restart it onto the new files.
"${SSH[@]}" 'for c in $(sudo docker ps -q --filter name=pantry); do sudo docker restart $c >/dev/null; done; sudo docker ps --filter name=pantry --format "{{.Names}} {{.Status}}"'
