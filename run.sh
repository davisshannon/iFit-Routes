#!/bin/sh
# Start i-FIT Routes (macOS / Linux). It opens in your browser by itself.
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then exec python3 -m raceroutes "$@"; fi
exec python -m raceroutes "$@"
