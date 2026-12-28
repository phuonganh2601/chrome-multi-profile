"""Cross-platform Chrome/Chromium binary detection and Chrome for Testing downloader."""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from cmp_app.constants import clean_subprocess_env, get_browsers_root

CFT_ENDPOINTS_URL = (
    "https://googlechromelabs.github.io/chrome-for-testing/"
    "last-known-good-versions-with-downloads.json"
)


@dataclass
class BrowserBinaryInfo:
    name: str
    path: str
    version: str = ""
    is_chrome_for_testing: bool = False


def _probe_version(binary_path: str) -> str:
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.run(
            [binary_path, "--version"],
            env=clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=creationflags,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out
    except Exception:
        return ""


def detect_browsers(data_dir: Path | None = None) -> list[BrowserBinaryInfo]:
    """Detect installed Chrome for Testing, Google Chrome, Chromium, and Edge binaries."""
    candidates: list[tuple[str, str, bool]] = []
    browsers_root = get_browsers_root(data_dir)

    # 1. Previously downloaded Chrome for Testing inside app data dir
    if sys.platform == "win32":
        for exe in browsers_root.glob("**/chrome.exe"):
            candidates.append(("Chrome for Testing (Downloaded)", str(exe), True))
    else:
        for exe in browsers_root.glob("**/chrome"):
            if exe.is_file() and os.access(exe, os.X_OK):
                candidates.append(("Chrome for Testing (Downloaded)", str(exe), True))

    # 2. System-installed browsers
    if sys.platform == "win32":
        env_dirs = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        win_rel_paths = [
            ("Google Chrome", r"Google\Chrome\Application\chrome.exe", False),
            ("Chromium", r"Chromium\Application\chrome.exe", True),
            ("Brave Browser", r"BraveSoftware\Brave-Browser\Application\brave.exe", False),
            ("Microsoft Edge", r"Microsoft\Edge\Application\msedge.exe", False),
        ]
        for base in env_dirs:
            if not base:
                continue
            for label, rel, is_cft in win_rel_paths:
                full = Path(base) / rel
                if full.is_file():
                    candidates.append((label, str(full), is_cft))
    else:
        linux_bins = [
            ("Google Chrome", "google-chrome", False),
            ("Google Chrome Stable", "google-chrome-stable", False),
            ("Chromium", "chromium", True),
            ("Chromium Browser", "chromium-browser", True),
            ("Brave Browser", "brave-browser", False),
        ]
        for label, cmd, is_cft in linux_bins:
            found = shutil.which(cmd)
            if found:
                candidates.append((label, found, is_cft))
        for fixed_label, fixed_path, is_cft in [
            ("Google Chrome", "/usr/bin/google-chrome", False),
            ("Chromium", "/usr/bin/chromium", True),
            ("Chromium (Snap)", "/snap/bin/chromium", True),
        ]:
            if Path(fixed_path).is_file():
                candidates.append((fixed_label, fixed_path, is_cft))

    # Deduplicate by resolved path
    seen: set[str] = set()
    results: list[BrowserBinaryInfo] = []
    for name, path_str, is_cft in candidates:
        try:
            resolved = str(Path(path_str).resolve())
        except OSError:
            resolved = path_str
        if resolved in seen:
            continue
        seen.add(resolved)
        version = _probe_version(path_str)
        results.append(
            BrowserBinaryInfo(
                name=name,
                path=path_str,
                version=version,
                is_chrome_for_testing=is_cft,
            )
        )
    return results


def _cft_platform_key() -> str:
    """Return the Chrome for Testing platform key for the current OS and CPU architecture."""
    if sys.platform == "win32":
        return "win64"
    machine = platform.machine().lower()
    if machine in ("aarch64", "arm64"):
        return "linux-arm64"
    return "linux64"


def download_chrome_for_testing(
    dest_root: Path | None = None,
    progress_cb: Callable[[str, int], None] | None = None,
) -> Path:
    """Download the latest Stable Chrome for Testing build for Windows or Linux (x64 & arm64)."""
    platform_key = _cft_platform_key()
    target_root = get_browsers_root(dest_root)

    if progress_cb:
        progress_cb("Đang lấy thông tin phiên bản Chrome for Testing...", 5)

    with urllib.request.urlopen(CFT_ENDPOINTS_URL, timeout=30) as resp:
        manifest = json.loads(resp.read().decode("utf-8"))

    stable = manifest["channels"]["Stable"]
    version = stable["version"]
    downloads = stable["downloads"]["chrome"]
    dl_url = ""
    for item in downloads:
        if item.get("platform") == platform_key:
            dl_url = item["url"]
            break
    if not dl_url:
        raise RuntimeError(f"Không tìm thấy bản tải Chrome for Testing cho nền tảng {platform_key}.")

    version_dir = target_root / f"cft-{version}-{platform_key}"
    exe_rel = (
        Path(f"chrome-{platform_key}") / "chrome.exe"
        if sys.platform == "win32"
        else Path(f"chrome-{platform_key}") / "chrome"
    )
    final_exe = version_dir / exe_rel
    if final_exe.is_file():
        if progress_cb:
            progress_cb(f"Chrome for Testing {version} đã sẵn sàng.", 100)
        return final_exe

    version_dir.mkdir(parents=True, exist_ok=True)
    zip_path = version_dir / f"chrome-{platform_key}.zip"

    if progress_cb:
        progress_cb(f"Đang tải Chrome for Testing {version} ({platform_key})...", 10)

    with urllib.request.urlopen(dl_url, timeout=180) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        with open(zip_path, "wb") as out_f:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
                downloaded += len(chunk)
                if progress_cb and total > 0:
                    pct = 10 + int((downloaded / total) * 75)
                    progress_cb(
                        f"Đang tải Chrome for Testing {version}: "
                        f"{downloaded // (1024 * 1024)} / {total // (1024 * 1024)} MB",
                        min(pct, 85),
                    )

    if progress_cb:
        progress_cb("Đang giải nén Chrome for Testing...", 88)

    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(version_dir)
    try:
        zip_path.unlink()
    except OSError:
        pass

    if not final_exe.is_file():
        raise RuntimeError(f"Giải nén xong nhưng không tìm thấy binary tại {final_exe}")

    if sys.platform != "win32":
        # Restore executable bits on Linux binaries extracted by zipfile
        chrome_folder = final_exe.parent
        for bin_name in (
            "chrome",
            "chrome_crashpad_handler",
            "chrome-sandbox",
            "nacl_helper",
        ):
            candidate = chrome_folder / bin_name
            if candidate.is_file():
                candidate.chmod(candidate.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    if progress_cb:
        progress_cb(f"Đã cài đặt Chrome for Testing {version} thành công!", 100)
    return final_exe
