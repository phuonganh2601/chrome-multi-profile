"""Top-level launcher script for running from source or PyInstaller bundle."""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running directly via `python main.py` without editable install
_SRC_DIR = Path(__file__).resolve().parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from cmp_app.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
