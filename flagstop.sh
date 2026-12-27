#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")" || exit 1
url="http://127.0.0.1:8765/"
is_running() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 2 "$url" 2>/dev/null | grep -q '<title>Flagstop</title>'
  else
    python3 -c 'import sys, urllib.request; sys.exit(0 if "<title>Flagstop</title>" in urllib.request.urlopen("http://127.0.0.1:8765/", timeout=2).read().decode("utf-8", "ignore") else 1)' 2>/dev/null
  fi
}
if [ $# -eq 0 ] && is_running; then
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then
    open "$url"
  else
    echo "Flagstop is already running at $url"
  fi
else
  exec python3 -m flagstop --open "$@"
fi
