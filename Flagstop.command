#!/bin/zsh
cd "${0:A:h}" || exit 1
if curl -fsS --max-time 2 http://127.0.0.1:8765/ 2>/dev/null | grep -q '<title>Flagstop</title>'; then
  open http://127.0.0.1:8765/
else
  exec python3 flagstop.py --open
fi
