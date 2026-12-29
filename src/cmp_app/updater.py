"""1-Click Self-Updater backed by public GitHub Releases (Windows x64, Ubuntu x64 & ARM64)."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from cmp_app._build_info import APP_VERSION, BUILD_COMMIT, BUILD_TIME
from cmp_app.constants import APP_NAME, UPDATE_MANIFEST_URL, clean_subprocess_env


@dataclass
class UpdateInfo:
    available: bool
    current_version: str
    current_commit: str
    latest_version: str = ""
    latest_commit: str = ""
    build_time: str = ""
    changelog: str = ""
    asset_key: str = ""
    asset_name: str = ""
    download_url: str = ""
    sha256: str = ""
    size_bytes: int = 0
    is_frozen: bool = False
    error: str = ""


def current_asset_key() -> str:
    """Return release asset key matching the current OS and CPU architecture."""
    if sys.platform == "win32":
        return "windows-x64"
    machine = platform.machine().lower()
    if machine in ("aarch64", "arm64"):
        return "linux-arm64"
    return "linux-x64"


def is_frozen_build() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_install_dir() -> Path | None:
    """Return the installation folder containing the packaged executable, or None when running from source."""
    if not is_frozen_build():
        return None
    return Path(sys.executable).resolve().parent


def current_build_label() -> str:
    """Concise human-readable label for the running app version/commit."""
    commit = (BUILD_COMMIT or "dev").strip()
    if commit and commit != "dev":
        return f"v{APP_VERSION} ({commit})"
    return f"v{APP_VERSION} (dev)"


def check_for_update(
    manifest_url: str = UPDATE_MANIFEST_URL,
    *,
    timeout: float = 10.0,
) -> UpdateInfo:
    """Fetch version.json from the public GitHub Release and compare with the running build."""
    asset_key = current_asset_key()
    frozen = is_frozen_build()
    base = UpdateInfo(
        available=False,
        current_version=APP_VERSION,
        current_commit=BUILD_COMMIT,
        asset_key=asset_key,
        is_frozen=frozen,
    )

    sep = "&" if "?" in manifest_url else "?"
    url = f"{manifest_url}{sep}t={int(time.time())}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"{APP_NAME}-Updater/{APP_VERSION}",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            base.error = "Chưa tìm thấy bản phát hành (GitHub Release 'latest') trên máy chủ."
        else:
            base.error = f"Lỗi HTTP {exc.code} khi kiểm tra cập nhật."
        return base
    except Exception as exc:
        base.error = f"Không thể kết nối máy chủ cập nhật: {exc}"
        return base

    latest_commit = str(data.get("commit", "") or "").strip()
    latest_version = str(data.get("version", "") or APP_VERSION).strip()
    build_time = str(data.get("build_time", "") or "").strip()
    changelog = str(data.get("changelog", "") or "").strip()
    assets = data.get("assets") or {}
    asset = assets.get(asset_key)

    if not isinstance(asset, dict) or not asset.get("url"):
        base.latest_version = latest_version
        base.latest_commit = latest_commit
        base.error = f"Bản phát hành chưa có gói tải cho nền tảng '{asset_key}'."
        return base

    base.latest_version = latest_version
    base.latest_commit = latest_commit
    base.build_time = build_time
    base.changelog = changelog
    base.asset_name = str(asset.get("name") or f"{APP_NAME}-{asset_key}")
    base.download_url = str(asset.get("url") or "")
    base.sha256 = str(asset.get("sha256") or "").strip().lower()
    try:
        base.size_bytes = int(asset.get("size") or 0)
    except (TypeError, ValueError):
        base.size_bytes = 0

    cur_commit = (BUILD_COMMIT or "").strip().lower()
    rem_commit = latest_commit.lower()
    if rem_commit and cur_commit and cur_commit != "dev":
        base.available = rem_commit != cur_commit
    elif rem_commit and cur_commit == "dev":
        # Running from source: expose info cleanly; UI notes git pull instead of binary swap
        base.available = True
    else:
        base.available = False

    return base


def _safe_extract_zip(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            if dest_resolved != target and dest_resolved not in target.parents:
                raise RuntimeError(f"Đường dẫn không hợp lệ trong file zip: {member.filename}")
        zf.extractall(dest_dir)


def _safe_extract_tar_gz(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tf:
        for member in tf.getmembers():
            target = (dest_dir / member.name).resolve()
            if dest_resolved != target and dest_resolved not in target.parents:
                raise RuntimeError(f"Đường dẫn không hợp lệ trong file tar.gz: {member.name}")
        try:
            tf.extractall(dest_dir, filter="data")
        except TypeError:
            tf.extractall(dest_dir)


def _locate_staged_app_dir(staging_dir: Path) -> Path:
    """Locate the directory containing the packaged app executable inside staging_dir."""
    exe_name = f"{APP_NAME}.exe" if sys.platform == "win32" else APP_NAME
    if (staging_dir / exe_name).is_file():
        return staging_dir
    nested = staging_dir / APP_NAME
    if (nested / exe_name).is_file():
        return nested
    for candidate in staging_dir.rglob(exe_name):
        if candidate.is_file():
            return candidate.parent
    raise RuntimeError(f"Không tìm thấy tập tin chạy '{exe_name}' sau khi giải nén gói cập nhật.")


def download_and_stage_update(
    info: UpdateInfo,
    progress_cb: Callable[[str, int], None] | None = None,
) -> Path:
    """Download update archive, verify SHA-256 checksum, and extract into a temporary staging folder."""
    if not info.download_url:
        raise RuntimeError("Thiếu đường dẫn tải gói cập nhật.")

    work_dir = Path(tempfile.mkdtemp(prefix="cmp_update_"))
    archive_name = info.asset_name or (
        f"{APP_NAME}-windows-x64.zip" if sys.platform == "win32" else f"{APP_NAME}-{info.asset_key}.tar.gz"
    )
    archive_path = work_dir / archive_name
    staging_dir = work_dir / "staging"
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        if progress_cb:
            progress_cb(f"Đang tải {archive_name}...", 5)

        req = urllib.request.Request(
            info.download_url,
            headers={"User-Agent": f"{APP_NAME}-Updater/{APP_VERSION}"},
        )
        hasher = hashlib.sha256()
        with urllib.request.urlopen(req, timeout=180) as resp, open(archive_path, "wb") as out:
            total = int(resp.headers.get("Content-Length") or info.size_bytes or 0)
            downloaded = 0
            while True:
                chunk = resp.read(128 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                hasher.update(chunk)
                downloaded += len(chunk)
                if progress_cb and total > 0:
                    pct = 5 + int((downloaded / total) * 75)
                    mb_done = downloaded / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    progress_cb(
                        f"Đang tải bản mới ({mb_done:.1f} / {mb_tot:.1f} MB)...",
                        min(80, pct),
                    )

        digest = hasher.hexdigest().lower()
        if info.sha256 and digest != info.sha256.lower():
            raise RuntimeError(
                "Kiểm tra SHA-256 không khớp (gói tải về có thể bị lỗi mạng). "
                "Vui lòng thử lại."
            )

        if progress_cb:
            progress_cb("Đang giải nén và kiểm tra gói cập nhật...", 85)

        if archive_name.lower().endswith(".zip"):
            _safe_extract_zip(archive_path, staging_dir)
        elif archive_name.lower().endswith((".tar.gz", ".tgz")):
            _safe_extract_tar_gz(archive_path, staging_dir)
        else:
            raise RuntimeError(f"Định dạng gói cập nhật không được hỗ trợ: {archive_name}")

        staged_app_dir = _locate_staged_app_dir(staging_dir)

        if progress_cb:
            progress_cb("Đã sẵn sàng cài đặt bản mới...", 98)
        return staged_app_dir
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise


def build_updater_script(
    staged_app_dir: Path,
    install_dir: Path,
    work_root: Path,
    old_pid: int,
) -> Path:
    """Create the OS-specific external replacement script inside work_root."""
    if sys.platform == "win32":
        script_path = work_root / "apply_update.bat"
        exe_path = install_dir / f"{APP_NAME}.exe"
        script_content = (
            "@echo off\r\n"
            "setlocal EnableExtensions\r\n"
            f'set "OLD_PID={old_pid}"\r\n'
            f'set "SRC_DIR={staged_app_dir}"\r\n'
            f'set "DST_DIR={install_dir}"\r\n'
            f'set "APP_EXE={exe_path}"\r\n'
            f'set "WORK_ROOT={work_root}"\r\n'
            'set "LOG_FILE=%TEMP%\\cmp_update_last.log"\r\n'
            'set "SYS32=%SystemRoot%\\System32"\r\n'
            "\r\n"
            '>"%LOG_FILE%" echo [%DATE% %TIME%] Starting update for PID %OLD_PID%...\r\n'
            "set /a TRIES=0\r\n"
            ":wait_exit\r\n"
            '"%SYS32%\\tasklist.exe" /FI "PID eq %OLD_PID%" /NH 2>NUL | "%SYS32%\\findstr.exe" /C:"%OLD_PID%" >NUL\r\n'
            "if errorlevel 1 goto do_copy\r\n"
            "set /a TRIES+=1\r\n"
            "if %TRIES% GEQ 30 goto do_copy\r\n"
            '"%SYS32%\\ping.exe" -n 2 127.0.0.1 >NUL\r\n'
            "goto wait_exit\r\n"
            "\r\n"
            ":do_copy\r\n"
            '"%SYS32%\\ping.exe" -n 2 127.0.0.1 >NUL\r\n'
            '>>"%LOG_FILE%" echo Mirroring "%SRC_DIR%" -> "%DST_DIR%"\r\n'
            '"%SYS32%\\robocopy.exe" "%SRC_DIR%" "%DST_DIR%" /MIR /R:5 /W:1 /NFL /NDL /NJH /NJS /NP >>"%LOG_FILE%" 2>&1\r\n'
            "if errorlevel 8 goto fail\r\n"
            '>>"%LOG_FILE%" echo Update OK. Launching "%APP_EXE%"\r\n'
            'start "" /D "%DST_DIR%" "%APP_EXE%"\r\n'
            'start "" /B "%SYS32%\\cmd.exe" /c "%SYS32%\\ping.exe -n 4 127.0.0.1 >NUL & rmdir /s /q "%WORK_ROOT%" >NUL 2>&1"\r\n'
            "exit /b 0\r\n"
            "\r\n"
            ":fail\r\n"
            '>>"%LOG_FILE%" echo Robocopy failed (code %ERRORLEVEL%). Relaunching previous app.\r\n'
            'start "" /D "%DST_DIR%" "%APP_EXE%"\r\n'
            "exit /b 1\r\n"
        )
        script_path.write_text(script_content, encoding="utf-8")
        return script_path

    # Linux / POSIX bash updater script
    script_path = work_root / "apply_update.sh"
    q_src = shlex.quote(str(staged_app_dir))
    q_dst = shlex.quote(str(install_dir))
    q_work = shlex.quote(str(work_root))
    q_app_name = shlex.quote(APP_NAME)
    script_content = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"OLD_PID={int(old_pid)}\n"
        f"SRC_DIR={q_src}\n"
        f"DST_DIR={q_dst}\n"
        f"WORK_ROOT={q_work}\n"
        f"APP_BIN={q_app_name}\n"
        "\n"
        "# Clean any inherited PyInstaller LD_LIBRARY_PATH before relaunching\n"
        "unset LD_LIBRARY_PATH LD_LIBRARY_PATH_ORIG || true\n"
        "\n"
        "# Wait up to 30s for the old app process to exit cleanly\n"
        "for _ in $(seq 1 60); do\n"
        '  if ! kill -0 "$OLD_PID" 2>/dev/null; then\n'
        "    break\n"
        "  fi\n"
        "  sleep 0.5\n"
        "done\n"
        "sleep 0.4\n"
        "\n"
        "HAD_SHORTCUT=0\n"
        'if [ -f "${HOME}/Desktop/${APP_BIN}.desktop" ] || [ -f "${HOME}/.local/share/applications/${APP_BIN}.desktop" ]; then\n'
        "  HAD_SHORTCUT=1\n"
        "fi\n"
        "\n"
        "# Replace contents inside DST_DIR while preserving DST_DIR itself\n"
        'mkdir -p "$DST_DIR"\n'
        'rm -rf "$DST_DIR/_internal" "$DST_DIR/$APP_BIN" "$DST_DIR/${APP_BIN}.desktop" "$DST_DIR/create_desktop_shortcut.sh" "$DST_DIR/app_icon.png"\n'
        'cp -a "$SRC_DIR/." "$DST_DIR/"\n'
        'chmod +x "$DST_DIR/$APP_BIN" 2>/dev/null || true\n'
        'chmod +x "$DST_DIR/${APP_BIN}.desktop" 2>/dev/null || true\n'
        'chmod +x "$DST_DIR/create_desktop_shortcut.sh" 2>/dev/null || true\n'
        "\n"
        'if [ "$HAD_SHORTCUT" -eq 1 ] && [ -x "$DST_DIR/create_desktop_shortcut.sh" ]; then\n'
        '  "$DST_DIR/create_desktop_shortcut.sh" >/dev/null 2>&1 || true\n'
        "fi\n"
        "\n"
        'cd "$DST_DIR"\n'
        'nohup "$DST_DIR/$APP_BIN" >/dev/null 2>&1 &\n'
        "sleep 1\n"
        'rm -rf "$WORK_ROOT" || true\n'
    )
    script_path.write_text(script_content, encoding="utf-8")
    os.chmod(script_path, 0o755)
    return script_path


def launch_updater_and_replace(
    staged_app_dir: Path,
    install_dir: Path,
    *,
    old_pid: int | None = None,
) -> Path:
    """Spawn the detached updater script that replaces install_dir after this process exits."""
    pid = int(old_pid or os.getpid())
    # Locate the cmp_update_* work root (parent of 'staging')
    work_root = staged_app_dir
    for p in (staged_app_dir, *staged_app_dir.parents):
        if p.name.startswith("cmp_update_"):
            work_root = p
            break
    script_path = build_updater_script(staged_app_dir, install_dir, work_root, pid)

    if sys.platform == "win32":
        # IMPORTANT: Do NOT combine CREATE_NO_WINDOW with DETACHED_PROCESS — Win32 forbids
        # mixing them and causes piped child tools (like find/tasklist) to spawn visible black
        # console windows. CREATE_NO_WINDOW + SW_HIDE keeps the entire .bat pipeline invisible.
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        cmd_exe = os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe"
        )
        subprocess.Popen(
            [cmd_exe, "/c", str(script_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=si,
            creationflags=creationflags,
            close_fds=True,
        )
    else:
        subprocess.Popen(
            ["bash", str(script_path)],
            env=clean_subprocess_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    return script_path


def _format_build_meta() -> tuple[str, str, str]:
    return APP_VERSION, BUILD_COMMIT, BUILD_TIME
