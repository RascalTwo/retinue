#!/bin/bash
# The annotations reviewing depends on — see docs/REVIEWING.md.
#
# These live in Phoenix's own database, not in this repo, so a fresh Phoenix has none and its
# annotation panel is a blank freeform box. That is not obviously broken, it just quietly makes
# reviewing unpleasant enough not to do, which is the failure mode this whole surface exists to
# avoid. Hence a script rather than a paragraph telling you to click through it.
#
# One annotation per project, which is the entire reason the two services trace to two projects:
# configs attach to a project and nothing finer, so a shared project would offer `wording` on every
# classification and `correct bucket` on every composition. Half of every control would be wrong.
#
# Safe to re-run: a config that already exists is reused rather than duplicated.
set -euo pipefail

PHOENIX="${PHOENIX_URL:-http://localhost:6784}"

# `correct bucket` is deliberately the pile it *should* have been rather than a thumbs up or down.
# Recording which pile is strictly more than recording that it was wrong, and it is what a later
# model comparison needs as ground truth. ADR 0002's thumbs, made specific.
assign() {
  local project="$1" config="$2"
  python3 - "$PHOENIX" "$project" "$config" <<'PY'
import json, sys, urllib.error, urllib.request

phoenix, project, config = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])

def call(path, data=None, method="GET"):
    request = urllib.request.Request(
        f"{phoenix}{path}",
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)

existing = {c["name"]: c["id"] for c in call("/v1/annotation_configs").get("data", [])}
if config["name"] in existing:
    config_id = existing[config["name"]]
    print(f"kept    {config['name']}", file=sys.stderr)
else:
    config_id = call("/v1/annotation_configs", config, "POST")["data"]["id"]
    print(f"created {config['name']}", file=sys.stderr)

# This PUT is the *complete* set for the project — anything omitted is unassigned. That is what
# keeps the other service's annotation from reappearing here.
try:
    call(f"/v1/projects/{project}/annotation_configs", {"annotation_config_ids": [config_id]}, "PUT")
    print(f"assigned {config['name']} -> {project}", file=sys.stderr)
except urllib.error.HTTPError as error:
    if error.code == 404:
        print(f"skipped {project}: no such project yet — it appears on its first span", file=sys.stderr)
    else:
        raise
PY
}

assign "${STEWARD_PROJECT:-steward}" '{
  "name": "correct bucket",
  "type": "CATEGORICAL",
  "description": "Which pile this mail actually belonged in. Record it whether the model was right or wrong — agreement is data too.",
  "optimization_direction": "NONE",
  "values": [{"label": "now"}, {"label": "day"}, {"label": "week"}, {"label": "never"}]
}'

assign "${HERALD_PROJECT:-herald}" '{
  "name": "wording",
  "type": "CATEGORICAL",
  "description": "Does the sentence tell you what the mail is without opening it?",
  "optimization_direction": "MAXIMIZE",
  "values": [{"label": "good", "score": 1}, {"label": "poor", "score": 0}]
}'
