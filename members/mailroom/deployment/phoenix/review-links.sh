#!/bin/bash
# Prints the review views as URLs, ready to bookmark. See docs/REVIEWING.md.
#
# A script rather than links in a document, for two reasons. Phoenix's URL wants its internal
# project id and rejects the project name, and that id is stable for one Phoenix but not across a
# rebuilt one — a pasted link would rot silently into an empty page. And the agreement filters are
# four clauses each, because the filter DSL compares a field to a literal and never two fields to
# each other, so the URLs are long enough that nobody would notice a typo in one.
set -euo pipefail

PHOENIX="${PHOENIX_URL:-http://localhost:6784}"

python3 - "$PHOENIX" <<'PY'
import json, sys, urllib.parse, urllib.request

phoenix = sys.argv[1]
projects = {
    p["name"]: p["id"]
    for p in json.load(urllib.request.urlopen(f"{phoenix}/v1/projects"))["data"]
}

BUCKETS = ("now", "day", "week", "never")

def joined(negate):
    # `output.value` is the model's JSON, so the model's own verdict can only be reached by
    # substring match. Ugly, and the reason a verdict attribute would be an improvement.
    clause = (
        "(annotations['correct bucket'].label == '{b}' and not ('\"bucket\":\"{b}\"' in output.value))"
        if negate
        else "(annotations['correct bucket'].label == '{b}' and '\"bucket\":\"{b}\"' in output.value)"
    )
    return " or ".join(clause.format(b=b) for b in BUCKETS)

VIEWS = [
    ("steward", "TO REVIEW      — classifications you have not judged yet",
     "annotations['correct bucket'].label is None"),
    ("steward", "AGREED         — you and the model chose the same pile", joined(negate=False)),
    ("steward", "DISAGREED      — the ones worth reading twice", joined(negate=True)),
    ("herald", "TO REVIEW      — wordings you have not judged yet",
     "annotations['wording'].label is None"),
]

for project, label, condition in VIEWS:
    print(f"\n{project}: {label}")
    if project not in projects:
        print(f"  (no {project} project yet — it appears on its first span)")
        continue
    query = urllib.parse.urlencode({"spanFilterCondition": condition})
    print(f"  {phoenix}/projects/{projects[project]}/spans?{query}")
PY
