#!/bin/bash
# Optional, per-user LaunchAgent. No root or package manager needed.
set -eu
label=local.flagstop.sessions
domain="gui/$(id -u)"
file="$HOME/Library/LaunchAgents/$label.plist"
case "${1:-}" in
  install)
    mkdir -p "$(dirname "$file")"
    /usr/bin/python3 - "$file" "$label" "$(cd "$(dirname "$0")" && pwd)" <<'PY'
import plistlib, sys
_, file, label, root = sys.argv
with open(file, "wb") as out:
    plistlib.dump(dict(Label=label, ProgramArguments=["/usr/bin/python3", "-m", "flagstop"],
                       WorkingDirectory=root,
                       KeepAlive=True, ThrottleInterval=30), out)
PY
    launchctl bootout "$domain/$label" 2>/dev/null || true
    launchctl bootstrap "$domain" "$file"
    for attempt in {1..30}; do
      if curl -fsS --max-time 1 http://127.0.0.1:8765/ 2>/dev/null | grep -q '<title>Flagstop</title>'; then
        open http://127.0.0.1:8765/
        exit 0
      fi
      sleep 0.2
    done
    echo "Flagstop did not start. Check port 8765 and /usr/bin/python3." >&2
    exit 1
    ;;
  remove)
    launchctl bootout "$domain/$label" 2>/dev/null || true
    rm -f "$file"
    ;;
  *) echo "Usage: ./login.sh install | remove" >&2; exit 1 ;;
esac
