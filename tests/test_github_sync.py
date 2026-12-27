"""Tests for GitHubExtensionSync using local bare git repos, subfolder resolution, and PAT redaction."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from cmp_app.github_ext.sync_manager import GitHubExtensionSync
from cmp_app.models import ExtensionConfig


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def _create_bare_ext_remote(base: Path, subfolder: str = "") -> tuple[Path, Path]:
    bare = base / "remote.git"
    work = base / "upstream_work"
    bare.mkdir()
    work.mkdir()
    _git(["init", "--bare", "-b", "main"], cwd=bare)
    _git(["init", "-b", "main"], cwd=work)
    _git(["config", "user.email", "test@example.com"], cwd=work)
    _git(["config", "user.name", "Test"], cwd=work)
    _git(["remote", "add", "origin", str(bare)], cwd=work)

    ext_dir = work / subfolder if subfolder else work
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "manifest.json").write_text(
        json.dumps({"manifest_version": 3, "name": "Demo Ext", "version": "1.0.0"}),
        encoding="utf-8",
    )
    _git(["add", "."], cwd=work)
    _git(["commit", "-m", "Initial v1.0.0"], cwd=work)
    _git(["push", "-u", "origin", "main"], cwd=work)
    return bare, work


def test_clone_pull_and_subfolder_inspection(tmp_path: Path) -> None:
    bare, work = _create_bare_ext_remote(tmp_path, subfolder="dist")
    shared_dir = tmp_path / "shared_ext"

    cfg = ExtensionConfig(
        shared_dir=str(shared_dir),
        github_repo_url=str(bare),
        github_branch="main",
        github_token="ghp_test_secret_token_999",
        subfolder="dist",
    )

    # First sync -> clone
    res1 = GitHubExtensionSync.sync(cfg)
    assert res1.ok, res1.error
    assert res1.extension_info is not None
    assert res1.extension_info.valid is True
    assert res1.extension_info.name == "Demo Ext"
    assert res1.extension_info.version == "1.0.0"

    # Push v1.1.0 upstream
    (work / "dist" / "manifest.json").write_text(
        json.dumps({"manifest_version": 3, "name": "Demo Ext", "version": "1.1.0"}),
        encoding="utf-8",
    )
    _git(["add", "."], cwd=work)
    _git(["commit", "-m", "Bump to v1.1.0"], cwd=work)
    _git(["push", "origin", "main"], cwd=work)

    # Second sync -> pull
    res2 = GitHubExtensionSync.sync(cfg)
    assert res2.ok, res2.error
    assert res2.changed is True
    assert res2.extension_info is not None
    assert res2.extension_info.version == "1.1.0"
    assert res2.commit_message == "Bump to v1.1.0"

    # Ensure PAT is NEVER written to .git/config or logs
    git_cfg = (shared_dir / ".git" / "config").read_text(encoding="utf-8")
    assert "ghp_test_secret_token_999" not in git_cfg
    assert "ghp_test_secret_token_999" not in "\n".join(res2.logs)


def test_sanitize_and_redact_token() -> None:
    clean = GitHubExtensionSync.sanitize_repo_url(
        "https://ghp_leak123@github.com/org/private-ext.git"
    )
    assert clean == "https://github.com/org/private-ext.git"

    redacted = GitHubExtensionSync._redact(
        "Error authenticating with ghp_leak123 on repo", "ghp_leak123"
    )
    assert "ghp_leak123" not in redacted
    assert "***" in redacted
