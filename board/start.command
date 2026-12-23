#!/bin/sh
# Double-click to start the board. Add --demo in Terminal to try it with made-up data.
cd "$(dirname "$0")" || exit 1
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
  echo "Foresight needs Python 3.11 or newer. This is $(python3 --version)." >&2
  exit 1
fi
exec python3 server.py "$@"
