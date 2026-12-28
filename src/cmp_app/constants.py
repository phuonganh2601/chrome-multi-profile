"""Application-wide constants and default paths."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "ChromeMultiProfile"
APP_TITLE = "Chrome Multi-Profile Manager"
MAX_PROFILES = 10
GITHUB_REPO = "phuonganh2601/chrome-multi-profile"
UPDATE_RELEASE_TAG = "latest"
UPDATE_MANIFEST_URL = (
    f"https://github.com/{GITHUB_REPO}/releases/download/{UPDATE_RELEASE_TAG}/version.json"
)

PROFILE_COLORS = [
    "#3B82F6",  # Blue
    "#10B981",  # Emerald
    "#F59E0B",  # Amber
    "#EF4444",  # Red
    "#8B5CF6",  # Violet
    "#EC4899",  # Pink
    "#06B6D4",  # Cyan
    "#F97316",  # Orange
    "#84CC16",  # Lime
    "#14B8A6",  # Teal
]


def get_app_data_dir() -> Path:
    """Return platform-appropriate persistent data directory for the app."""
    env_override = os.environ.get("CMP_DATA_DIR")
    if env_override:
        base = Path(env_override).expanduser().resolve()
    elif sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local_appdata) / APP_NAME
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        base = Path(xdg_data) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_profiles_root(data_dir: Path | None = None) -> Path:
    root = (data_dir or get_app_data_dir()) / "profiles"
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_browsers_root(data_dir: Path | None = None) -> Path:
    root = (data_dir or get_app_data_dir()) / "browsers"
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_default_shared_extension_dir(data_dir: Path | None = None) -> Path:
    root = (data_dir or get_app_data_dir()) / "shared_extension"
    root.mkdir(parents=True, exist_ok=True)
    return root


def clean_subprocess_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment safe for spawning external OS binaries from a PyInstaller bundle.

    On Linux, PyInstaller's bootloader prepends `_internal/` to `LD_LIBRARY_PATH` and saves the
    original value in `LD_LIBRARY_PATH_ORIG`. Restoring it prevents external host binaries
    (like `/usr/bin/google-chrome` or `git`) from loading mismatched bundled shared libraries.
    """
    env = dict(os.environ if base_env is None else base_env)
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        lp_orig = env.get("LD_LIBRARY_PATH_ORIG")
        if lp_orig is not None:
            env["LD_LIBRARY_PATH"] = lp_orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env
