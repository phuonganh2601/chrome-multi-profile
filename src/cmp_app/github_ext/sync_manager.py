"""Private GitHub repository clone/pull manager with safe PAT authentication."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from cmp_app.constants import clean_subprocess_env
from cmp_app.models import ExtensionConfig


@dataclass
class ExtensionInfo:
    resolved_path: Path
    exists: bool = False
    valid: bool = False
    name: str = ""
    version: str = ""
    manifest_version: int = 0
    git_branch: str = ""
    git_commit: str = ""
    git_message: str = ""
    error: str = ""


@dataclass
class SyncResult:
    ok: bool
    changed: bool = False
    old_commit: str = ""
    new_commit: str = ""
    commit_message: str = ""
    extension_info: ExtensionInfo | None = None
    logs: list[str] = field(default_factory=list)
    error: str = ""


class GitHubExtensionSync:
    """Handles cloning/pulling a shared extension folder from a (Private) GitHub repo."""

    @staticmethod
    def is_git_available() -> bool:
        return shutil.which("git") is not None

    @staticmethod
    def resolve_extension_path(ext_config: ExtensionConfig) -> Path:
        base = Path(ext_config.shared_dir).expanduser().resolve() if ext_config.shared_dir else Path()
        if ext_config.subfolder.strip():
            return (base / ext_config.subfolder.strip()).resolve()
        return base

    @staticmethod
    def sanitize_repo_url(url: str) -> str:
        """Strip any embedded credentials from an HTTPS repo URL."""
        cleaned = url.strip()
        if not cleaned or not cleaned.startswith(("http://", "https://")):
            return cleaned
        parts = urlsplit(cleaned)
        if "@" in parts.netloc:
            host = parts.netloc.rsplit("@", 1)[1]
            return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
        return cleaned

    @classmethod
    def _redact(cls, text: str, token: str) -> str:
        if not text:
            return ""
        out = text
        if token:
            out = out.replace(token, "***")
            basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
            out = out.replace(basic, "***")
        return out

    @classmethod
    def _build_git_cmd(
        cls,
        args: list[str],
        *,
        token: str = "",
        use_auth: bool = False,
    ) -> list[str]:
        cmd = ["git"]
        if use_auth and token:
            basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
            cmd.extend(["-c", f"http.extraheader=AUTHORIZATION: basic {basic}"])
        cmd.extend(args)
        return cmd

    @classmethod
    def _run_git(
        cls,
        args: list[str],
        *,
        cwd: Path | None = None,
        token: str = "",
        use_auth: bool = False,
        timeout: int = 90,
    ) -> tuple[int, str]:
        env = clean_subprocess_env()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "never"
        cmd = cls._build_git_cmd(args, token=token, use_auth=use_auth)
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        combined = "\n".join(p for p in (proc.stdout.strip(), proc.stderr.strip()) if p)
        return proc.returncode, cls._redact(combined, token)

    @classmethod
    def inspect_extension(cls, ext_config: ExtensionConfig) -> ExtensionInfo:
        if not ext_config.shared_dir.strip():
            return ExtensionInfo(
                resolved_path=Path(),
                exists=False,
                valid=False,
                error="Chưa cấu hình thư mục extension dùng chung.",
            )

        repo_root = Path(ext_config.shared_dir).expanduser().resolve()
        ext_path = cls.resolve_extension_path(ext_config)
        info = ExtensionInfo(resolved_path=ext_path, exists=ext_path.exists())

        # Read git metadata if repo_root is a git repository
        if (repo_root / ".git").exists() and cls.is_git_available():
            rc, out = cls._run_git(["rev-parse", "--short", "HEAD"], cwd=repo_root)
            if rc == 0:
                info.git_commit = out.strip()
            rc, out = cls._run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root)
            if rc == 0:
                info.git_branch = out.strip()
            rc, out = cls._run_git(["log", "-1", "--pretty=%s"], cwd=repo_root)
            if rc == 0:
                info.git_message = out.strip()

        manifest_file = ext_path / "manifest.json"
        if not manifest_file.is_file():
            info.valid = False
            info.error = f"Không tìm thấy manifest.json tại {ext_path}"
            return info

        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            info.name = str(manifest.get("name", "Unnamed Extension"))
            info.version = str(manifest.get("version", "0.0.0"))
            info.manifest_version = int(manifest.get("manifest_version", 0) or 0)
            info.valid = info.manifest_version in (2, 3)
            if not info.valid:
                info.error = f"manifest_version không hợp lệ: {info.manifest_version}"
        except Exception as exc:
            info.valid = False
            info.error = f"Lỗi đọc manifest.json: {exc}"
        return info

    @classmethod
    def test_connection(cls, repo_url: str, branch: str, token: str = "") -> tuple[bool, str]:
        if not cls.is_git_available():
            return False, "Không tìm thấy lệnh 'git' trên hệ thống. Vui lòng cài đặt Git."
        clean_url = cls.sanitize_repo_url(repo_url)
        if not clean_url:
            return False, "URL repository GitHub đang trống."

        target_branch = branch.strip() or "main"
        use_auth = bool(token) and clean_url.startswith(("http://", "https://"))
        try:
            rc, out = cls._run_git(
                ["ls-remote", "--heads", clean_url, target_branch],
                token=token,
                use_auth=use_auth,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return False, "Hết thời gian kết nối tới GitHub (timeout)."
        except Exception as exc:
            return False, cls._redact(str(exc), token)

        if rc != 0:
            return False, f"Kết nối thất bại: {out or 'Kiểm tra lại URL repo hoặc GitHub PAT.'}"
        if not out.strip():
            return (
                False,
                f"Kết nối được repo nhưng không tìm thấy nhánh '{target_branch}'.",
            )
        sha = out.strip().split()[0][:8]
        return True, f"Kết nối thành công! Nhánh '{target_branch}' ở commit {sha}."

    @classmethod
    def sync(cls, ext_config: ExtensionConfig) -> SyncResult:
        """Clone (first time) or pull latest commits from the configured GitHub repo."""
        logs: list[str] = []
        if not cls.is_git_available():
            return SyncResult(
                ok=False,
                error="Không tìm thấy 'git' trên hệ thống. Vui lòng cài đặt Git trước.",
            )

        clean_url = cls.sanitize_repo_url(ext_config.github_repo_url)
        if not clean_url:
            return SyncResult(ok=False, error="Chưa cấu hình URL GitHub repository.")
        if not ext_config.shared_dir.strip():
            return SyncResult(ok=False, error="Chưa cấu hình thư mục extension dùng chung.")

        repo_root = Path(ext_config.shared_dir).expanduser().resolve()
        branch = ext_config.github_branch.strip() or "main"
        token = ext_config.github_token.strip()
        use_auth = bool(token) and clean_url.startswith(("http://", "https://"))

        old_commit = ""
        is_git_repo = (repo_root / ".git").exists()

        try:
            if not is_git_repo:
                repo_root.mkdir(parents=True, exist_ok=True)
                has_entries = any(repo_root.iterdir())
                if not has_entries:
                    logs.append(f"Cloning {clean_url} (nhánh {branch}) vào {repo_root}...")
                    rc, out = cls._run_git(
                        ["clone", "--branch", branch, "--single-branch", clean_url, str(repo_root)],
                        token=token,
                        use_auth=use_auth,
                    )
                    if out:
                        logs.append(out)
                    if rc != 0:
                        return SyncResult(
                            ok=False,
                            logs=logs,
                            error=f"Git clone thất bại: {out}",
                        )
                elif ext_config.force_reset_on_pull:
                    logs.append(f"Khởi tạo git và đồng bộ cứng từ {clean_url} ({branch})...")
                    for git_args, needs_auth in [
                        (["init"], False),
                        (["remote", "add", "origin", clean_url], False),
                        (["fetch", "origin", branch], use_auth),
                        (["checkout", "-f", "-B", branch, f"origin/{branch}"], False),
                    ]:
                        rc, out = cls._run_git(
                            git_args, cwd=repo_root, token=token, use_auth=needs_auth
                        )
                        if out:
                            logs.append(out)
                        if rc != 0:
                            return SyncResult(ok=False, logs=logs, error=f"Git sync thất bại: {out}")
                else:
                    return SyncResult(
                        ok=False,
                        logs=logs,
                        error=(
                            f"Thư mục '{repo_root}' không trống và không phải git repo. "
                            "Hãy chọn thư mục trống hoặc bật tùy chọn 'Force reset khi pull'."
                        ),
                    )
            else:
                rc, out = cls._run_git(["rev-parse", "--short", "HEAD"], cwd=repo_root)
                if rc == 0:
                    old_commit = out.strip()

                # Keep remote origin URL clean (no embedded PAT) and synced with Settings
                rc_url, cur_url = cls._run_git(["remote", "get-url", "origin"], cwd=repo_root)
                if rc_url != 0:
                    cls._run_git(["remote", "add", "origin", clean_url], cwd=repo_root)
                elif cur_url.strip() != clean_url:
                    cls._run_git(["remote", "set-url", "origin", clean_url], cwd=repo_root)

                logs.append(f"Fetching origin/{branch}...")
                rc, out = cls._run_git(
                    ["fetch", "origin", branch],
                    cwd=repo_root,
                    token=token,
                    use_auth=use_auth,
                )
                if out:
                    logs.append(out)
                if rc != 0:
                    return SyncResult(ok=False, logs=logs, error=f"Git fetch thất bại: {out}")

                if ext_config.force_reset_on_pull:
                    rc, out = cls._run_git(
                        ["checkout", "-f", "-B", branch, f"origin/{branch}"], cwd=repo_root
                    )
                    if out:
                        logs.append(out)
                    if rc != 0:
                        return SyncResult(ok=False, logs=logs, error=f"Git reset thất bại: {out}")
                else:
                    rc, out = cls._run_git(["checkout", branch], cwd=repo_root)
                    if rc != 0:
                        rc, out = cls._run_git(
                            ["checkout", "-B", branch, f"origin/{branch}"], cwd=repo_root
                        )
                        if rc != 0:
                            return SyncResult(
                                ok=False, logs=logs, error=f"Không thể chuyển nhánh {branch}: {out}"
                            )
                    rc, out = cls._run_git(
                        ["merge", "--ff-only", f"origin/{branch}"], cwd=repo_root
                    )
                    if out:
                        logs.append(out)
                    if rc != 0:
                        return SyncResult(
                            ok=False,
                            logs=logs,
                            error=(
                                f"Git fast-forward pull thất bại: {out}. "
                                "Bạn có thể bật 'Force reset khi pull' trong Settings."
                            ),
                        )

            # Optional post-pull command (e.g., npm run build)
            if ext_config.post_pull_command.strip():
                logs.append(f"Đang chạy lệnh sau pull: {ext_config.post_pull_command}")
                creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                proc = subprocess.run(
                    ext_config.post_pull_command,
                    cwd=str(repo_root),
                    env=clean_subprocess_env(),
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    creationflags=creationflags,
                )
                cmd_out = "\n".join(p for p in (proc.stdout.strip(), proc.stderr.strip()) if p)
                if cmd_out:
                    logs.append(cls._redact(cmd_out, token))
                if proc.returncode != 0:
                    return SyncResult(
                        ok=False,
                        logs=logs,
                        error=f"Lệnh sau pull thất bại (exit {proc.returncode}): {cmd_out}",
                    )

            info = cls.inspect_extension(ext_config)
            changed = (not old_commit) or (info.git_commit != old_commit)
            if not info.valid:
                return SyncResult(
                    ok=False,
                    changed=changed,
                    old_commit=old_commit,
                    new_commit=info.git_commit,
                    commit_message=info.git_message,
                    extension_info=info,
                    logs=logs,
                    error=info.error,
                )

            return SyncResult(
                ok=True,
                changed=changed,
                old_commit=old_commit,
                new_commit=info.git_commit,
                commit_message=info.git_message,
                extension_info=info,
                logs=logs,
            )
        except subprocess.TimeoutExpired:
            return SyncResult(ok=False, logs=logs, error="Lệnh Git vượt quá thời gian chờ (timeout).")
        except Exception as exc:
            return SyncResult(ok=False, logs=logs, error=cls._redact(str(exc), token))
