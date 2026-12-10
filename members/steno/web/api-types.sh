#!/bin/sh
# src/api.gen.ts from FastAPI's own OpenAPI document, built by create_app() in-process:
# no server, no data repo. `--check` fails if the committed file is stale.
set -e
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
(cd .. && uv run --locked python -c 'import json, tempfile
from steno.api import create_app
print(json.dumps(create_app(tempfile.gettempdir()).openapi()))') > "$tmp/openapi.json"
./node_modules/.bin/openapi-typescript "$tmp/openapi.json" -o "$tmp/api.gen.ts" >/dev/null
if [ "$1" = "--check" ]; then
    cmp -s "$tmp/api.gen.ts" src/api.gen.ts ||
        { echo "src/api.gen.ts is stale: run npm --prefix web run api" >&2; exit 1; }
else
    cp "$tmp/api.gen.ts" src/api.gen.ts
fi
