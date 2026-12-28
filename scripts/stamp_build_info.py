#!/usr/bin/env python3
"""Stamp src/cmp_app/_build_info.py with current git commit and UTC build time before packaging."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "src" / "cmp_app" / "_build_info.py"
APP_VERSION = "1.0.0"


def _resolve_commit() -> str:
    env_sha = (os.environ.get("GITHUB_SHA") or "").strip()
    if env_sha:
        return env_sha[:7]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short=7", "HEAD"], cwd=str(ROOT), text=True
        ).strip()
        if out:
            return out
    except Exception:
        pass
    return "dev"


def main() -> None:
    commit = _resolve_commit()
    build_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    content = (
        '"""Build metadata stamped automatically during CI/release packaging."""\n\n'
        "from __future__ import annotations\n\n"
        f'APP_VERSION = "{APP_VERSION}"\n'
        f'BUILD_COMMIT = "{commit}"\n'
        f'BUILD_TIME = "{build_time}"\n'
    )
    TARGET.write_text(content, encoding="utf-8")
    print(f"Stamped {TARGET}: version={APP_VERSION}, commit={commit}, time={build_time}")


if __name__ == "__main__":
    main()
