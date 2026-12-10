#!/bin/sh
# The no-network tests: fake ear, Gemma and Harper, nothing on the PC needed. Stops at the first failure. Each file (test_conversation.py: each case) has its own time limit, after which it exits with its stack, so a hang is a failure.
set -e
cd "$(dirname "$0")"
for t in test_live.py test_parts.py test_conversation.py; do
  echo "== $t"
  uv run --script "$t"
done
