"""Unit tests for the 1-Click Self-Updater (manifest check, SHA-256 verification, staging, scripts)."""

from __future__ import annotations

import hashlib
import http.server
import json
import platform
import subprocess
import sys
import tarfile
import threading
import zipfile
from functools import partial
from pathlib import Path

import pytest

from cmp_app import updater
from cmp_app.constants import APP_NAME


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


def _serve_dir(directory: Path):
    handler = partial(_QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_current_asset_key_all_platforms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert updater.current_asset_key() == "windows-x64"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    assert updater.current_asset_key() == "linux-x64"

    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    assert updater.current_asset_key() == "linux-arm64"


def test_check_download_verify_and_stage_tar_gz(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Build a fake packaged Linux archive in serve_root
    serve_root = tmp_path / "server"
    serve_root.mkdir()
    pkg_src = tmp_path / "pkg_src" / APP_NAME
    (pkg_src / "_internal").mkdir(parents=True)
    (pkg_src / APP_NAME).write_text("#!/bin/sh\necho new\n", encoding="utf-8")
    (pkg_src / "_internal" / "marker.txt").write_text("v2", encoding="utf-8")

    tar_path = serve_root / f"{APP_NAME}-linux-x64.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(pkg_src, arcname=APP_NAME)

    sha256 = hashlib.sha256(tar_path.read_bytes()).hexdigest()
    server, port = _serve_dir(serve_root)
    try:
        manifest = {
            "version": "1.0.0",
            "commit": "abc9999",
            "build_time": "2026-12-28T15:00:00Z",
            "changelog": "feat: 1-click update",
            "assets": {
                "linux-x64": {
                    "name": tar_path.name,
                    "url": f"http://127.0.0.1:{port}/{tar_path.name}",
                    "sha256": sha256,
                    "size": tar_path.stat().st_size,
                }
            },
        }
        (serve_root / "version.json").write_text(json.dumps(manifest), encoding="utf-8")

        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(platform, "machine", lambda: "x86_64")
        monkeypatch.setattr(updater, "BUILD_COMMIT", "old1111")
        monkeypatch.setattr(sys, "frozen", True, raising=False)

        info = updater.check_for_update(f"http://127.0.0.1:{port}/version.json")
        assert info.error == ""
        assert info.available is True
        assert info.latest_commit == "abc9999"
        assert info.sha256 == sha256

        # Download & stage succeeds with valid SHA-256
        staged = updater.download_and_stage_update(info)
        assert (staged / APP_NAME).is_file()
        assert (staged / "_internal" / "marker.txt").read_text(encoding="utf-8") == "v2"

        # Same commit -> no update available
        monkeypatch.setattr(updater, "BUILD_COMMIT", "abc9999")
        info_same = updater.check_for_update(f"http://127.0.0.1:{port}/version.json")
        assert info_same.available is False

        # Corrupted SHA-256 must fail loudly
        info.sha256 = "0" * 64
        with pytest.raises(RuntimeError, match="SHA-256"):
            updater.download_and_stage_update(info)
    finally:
        server.shutdown()


def test_download_and_stage_zip_for_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve_root = tmp_path / "server"
    serve_root.mkdir()
    zip_path = serve_root / f"{APP_NAME}-windows-x64.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(f"{APP_NAME}/{APP_NAME}.exe", b"MZ-fake-exe")
        zf.writestr(f"{APP_NAME}/_internal/data.bin", b"ok")

    sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    server, port = _serve_dir(serve_root)
    try:
        monkeypatch.setattr(sys, "platform", "win32")
        info = updater.UpdateInfo(
            available=True,
            current_version="1.0.0",
            current_commit="old1111",
            latest_version="1.0.0",
            latest_commit="new2222",
            asset_key="windows-x64",
            asset_name=zip_path.name,
            download_url=f"http://127.0.0.1:{port}/{zip_path.name}",
            sha256=sha256,
            size_bytes=zip_path.stat().st_size,
            is_frozen=True,
        )
        staged = updater.download_and_stage_update(info)
        assert (staged / f"{APP_NAME}.exe").is_file()
        assert (staged / "_internal" / "data.bin").read_bytes() == b"ok"
    finally:
        server.shutdown()


def test_build_updater_scripts_linux_and_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = tmp_path / "staging" / APP_NAME
    install = tmp_path / "install"
    staged.mkdir(parents=True)
    install.mkdir(parents=True)

    # Linux bash script syntax check
    monkeypatch.setattr(sys, "platform", "linux")
    sh_script = updater.build_updater_script(staged, install, tmp_path, old_pid=999999)
    assert sh_script.name == "apply_update.sh"
    res = subprocess.run(["bash", "-n", str(sh_script)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    # Windows .bat script check
    monkeypatch.setattr(sys, "platform", "win32")
    bat_script = updater.build_updater_script(staged, install, tmp_path, old_pid=999999)
    assert bat_script.name == "apply_update.bat"
    text = bat_script.read_text(encoding="utf-8")
    assert "robocopy.exe" in text and "/MIR" in text and f"{APP_NAME}.exe" in text
    assert "findstr.exe" in text and "ping.exe" in text and "tasklist.exe" in text
    assert "| find " not in text and "timeout /t" not in text
