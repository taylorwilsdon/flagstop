#!/bin/bash
# Optional, per-user login service (macOS LaunchAgent or Linux systemd user unit).
# No root or package manager needed.
set -eu
root="$(cd "$(dirname "$0")" && pwd)"
url="http://127.0.0.1:8765/"
os="$(uname -s)"

is_running() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 1 "$url" 2>/dev/null | grep -q '<title>Flagstop</title>'
  else
    python3 -c 'import sys, urllib.request; sys.exit(0 if "<title>Flagstop</title>" in urllib.request.urlopen("http://127.0.0.1:8765/", timeout=1).read().decode("utf-8", "ignore") else 1)' 2>/dev/null
  fi
}

wait_and_open() {
  for attempt in {1..30}; do
    if is_running; then
      if [ "$os" = "Darwin" ]; then
        open "$url"
      elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$url" >/dev/null 2>&1 &
      else
        echo "Flagstop is running at $url"
      fi
      return 0
    fi
    sleep 0.2
  done
  return 1
}

if [ "$os" = "Darwin" ]; then
  label=local.flagstop.sessions
  domain="gui/$(id -u)"
  file="$HOME/Library/LaunchAgents/$label.plist"
  case "${1:-}" in
    install)
      mkdir -p "$(dirname "$file")"
      /usr/bin/python3 - "$file" "$label" "$root" <<'PY'
import plistlib, sys
_, file, label, root = sys.argv
with open(file, "wb") as out:
    plistlib.dump(dict(Label=label, ProgramArguments=["/usr/bin/python3", "-m", "flagstop"],
                       WorkingDirectory=root,
                       KeepAlive=True, ThrottleInterval=30), out)
PY
      launchctl bootout "$domain/$label" 2>/dev/null || true
      launchctl bootstrap "$domain" "$file"
      if wait_and_open; then
        exit 0
      fi
      echo "Flagstop did not start. Check port 8765 and /usr/bin/python3." >&2
      exit 1
      ;;
    remove)
      launchctl bootout "$domain/$label" 2>/dev/null || true
      rm -f "$file"
      ;;
    *) echo "Usage: ./login.sh install | remove" >&2; exit 1 ;;
  esac
elif [ "$os" = "Linux" ]; then
  unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  unit_file="$unit_dir/flagstop.service"
  case "${1:-}" in
    install)
      py="$(command -v python3 || true)"
      if [ -z "$py" ]; then
        echo "python3 not found on PATH." >&2
        exit 1
      fi
      if ! command -v systemctl >/dev/null 2>&1; then
        echo "systemctl is not available. Run ./flagstop.sh or python3 -m flagstop --open instead." >&2
        exit 1
      fi
      mkdir -p "$unit_dir"
      cat > "$unit_file" <<EOF
[Unit]
Description=Flagstop local session dashboard
After=default.target

[Service]
Type=simple
WorkingDirectory="$root"
ExecStart="$py" -m flagstop
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
      systemctl --user daemon-reload
      systemctl --user enable flagstop.service
      systemctl --user restart flagstop.service
      if wait_and_open; then
        exit 0
      fi
      echo "Flagstop did not start. Check port 8765 and 'systemctl --user status flagstop.service'." >&2
      exit 1
      ;;
    remove)
      if command -v systemctl >/dev/null 2>&1; then
        systemctl --user disable --now flagstop.service 2>/dev/null || true
      fi
      rm -f "$unit_file"
      if command -v systemctl >/dev/null 2>&1; then
        systemctl --user daemon-reload 2>/dev/null || true
      fi
      ;;
    *) echo "Usage: ./login.sh install | remove" >&2; exit 1 ;;
  esac
else
  echo "Unsupported OS: $os. On Windows, use login.cmd install | remove." >&2
  exit 1
fi
