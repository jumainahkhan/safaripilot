#!/bin/sh
# Drive your real Safari against the local test page: opens one new tab on localhost, acts in it,
# and closes it. Needs "Allow JavaScript from Apple Events" on. Touches no other tab.
set -e
cd "$(dirname "$0")/.."
exec uv run python scripts/live_test.py
