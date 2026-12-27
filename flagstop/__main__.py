import sys
from pathlib import Path

if not __package__:  # Run as a directory: `python3 flagstop` or `uv run flagstop`.
    sys.path[0] = str(Path(__file__).resolve().parents[1])

from flagstop.server import main  # noqa: E402

main()
