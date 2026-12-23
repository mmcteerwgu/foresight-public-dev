#!/bin/sh
# Every test: the server, page logic and real-browser tests.
# The suites share nothing, so they run at the same time. Each one's output prints when all finish.
cd "$(dirname "$0")/.." || exit 1
logs=$(mktemp -d) || exit 1
trap 'rm -rf "$logs"' EXIT

(cd board && python3 -B -m unittest) > "$logs/1-board" 2>&1 & board=$!
if command -v node >/dev/null 2>&1; then
  node --test board/test/*.test.js > "$logs/2-page" 2>&1 & page=$!
else
  echo "PAGE TESTS SKIPPED: node not found" > "$logs/2-page"
  page=
fi

failed=0
for suite in $board $page; do
  wait "$suite" || failed=1
done
cat "$logs"/*
if [ ! -x "${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}" ]; then
  echo "BROWSER TESTS SKIPPED: Google Chrome not found"
fi
[ "$failed" -eq 0 ] && echo "ALL PASSED" || echo "FAILED"
exit "$failed"
