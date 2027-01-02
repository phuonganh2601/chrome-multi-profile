"""Lifecycle manager for up to 10 Chrome App-Mode profiles with CDP extension loading & hot-reloading."""

from __future__ import annotations

import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable
import uuid

from cmp_app.browser.cdp_client import CdpClient, CdpError
from cmp_app.browser.cdp_pipe import PipeLaunchedProcess, launch_chrome_with_cdp_pipe
from cmp_app.browser.discovery import detect_browsers
from cmp_app.constants import MAX_PROFILES, clean_subprocess_env
from cmp_app.github_ext.sync_manager import GitHubExtensionSync
from cmp_app.models import AppConfig, ExtensionLoadMode, ProfileConfig
from cmp_app.proxy.manager import ProxyBridgeManager
from cmp_app.storage.config_store import ConfigStore


class ProfileStatus(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    ERROR = "error"


@dataclass
class ProfileRuntimeState:
    profile_id: str
    status: ProfileStatus = ProfileStatus.STOPPED
    pid: int = 0
    local_proxy_port: int = 0
    cdp_port: int = 0
    extension_id: str = ""
    wm_class: str = ""
    error_message: str = ""
    pipe_proc: PipeLaunchedProcess | None = None
    ws_popen: subprocess.Popen[bytes] | None = None
    cdp: CdpClient | None = None


@dataclass
class ExitedProfileInfo:
    profile_id: str
    exit_code: int | None = None


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _deep_merge(target: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    for key, val in updates.items():
        if isinstance(val, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], val)
        else:
            target[key] = val
    return target


def apply_chrome_profile_preferences(user_data_dir: Path) -> Path:
    """Apply lightweight Chrome Preferences (disable translate, spellcheck, password/passkey/autofill prompts)."""
    default_dir = user_data_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"

    prefs: dict[str, Any] = {}
    if prefs_path.is_file():
        try:
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prefs = loaded
        except Exception:
            prefs = {}

    overrides: dict[str, Any] = {
        "translate": {"enabled": False},
        "translate_blocked_languages": [],
        "browser": {
            "enable_spellchecking": False,
            "has_seen_welcome_page": True,
        },
        "spellcheck": {
            "dictionaries": [],
            "use_spelling_service": False,
        },
        "autocorrect": {"enabled": False},
        # Disable password-save popups, auto-signin prompts, and biometric/Hello verification
        "credentials_enable_service": False,
        "credentials_enable_autosignin": False,
        "profile": {
            "password_manager_enabled": False,
            "default_content_setting_values": {
                "notifications": 2,
            },
        },
        "password_manager": {
            "biometric_authentication_before_filling": False,
        },
        "autofill": {
            "profile_enabled": False,
            "credit_card_enabled": False,
        },
        "signin": {
            "allowed": False,
            "allowed_on_next_startup": False,
        },
        "sync_promo": {
            "show_on_first_run_allowed": False,
        },
        # Prevent Chrome Download Bubble completion popup from sticking over embedded App-Mode tabs
        "download_bubble": {
            "partial_view_enabled": False,
        },
    }
    _deep_merge(prefs, overrides)

    serialized = json.dumps(prefs, ensure_ascii=False, separators=(",", ":"))
    fd, tmp_path = tempfile.mkstemp(prefix=".prefs_", suffix=".tmp", dir=str(default_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
        os.replace(tmp_path, prefs_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return prefs_path


class BrowserProcessManager:
    """Manages launching, stopping, proxy-bridging, and reloading extensions across profiles."""

    def __init__(
        self,
        config_store: ConfigStore,
        proxy_manager: ProxyBridgeManager,
        log_cb: Callable[[str], None] | None = None,
    ) -> None:
        self._config_store = config_store
        self._proxy_manager = proxy_manager
        self._log_cb = log_cb or (lambda _msg: None)
        self._lock = threading.RLock()
        self._states: dict[str, ProfileRuntimeState] = {}

    def _log(self, msg: str) -> None:
        self._log_cb(msg)

    def get_state(self, profile_id: str) -> ProfileRuntimeState:
        with self._lock:
            state = self._states.get(profile_id)
            if state is None:
                state = ProfileRuntimeState(profile_id=profile_id)
                self._states[profile_id] = state
            return state

    def is_running(self, profile_id: str) -> bool:
        with self._lock:
            state = self._states.get(profile_id)
            if state is None or state.status != ProfileStatus.RUNNING:
                return False
            if state.pipe_proc is not None and state.pipe_proc.poll() is not None:
                return False
            if state.ws_popen is not None and state.ws_popen.poll() is not None:
                return False
            return True

    def list_running_ids(self) -> list[str]:
        with self._lock:
            return [pid for pid in list(self._states) if self.is_running(pid)]

    def poll_exited_profiles_detailed(self) -> list[ExitedProfileInfo]:
        """Detect profiles whose Chrome process exited unexpectedly or lost its CDP pipe."""
        exited: list[ExitedProfileInfo] = []
        with self._lock:
            for profile_id, state in list(self._states.items()):
                if state.status != ProfileStatus.RUNNING:
                    continue
                rc: int | None = None
                dead = False
                if state.pipe_proc is not None:
                    rc = state.pipe_proc.poll()
                    dead = rc is not None
                elif state.ws_popen is not None:
                    rc = state.ws_popen.poll()
                    dead = rc is not None
                if not dead and state.cdp is not None and not state.cdp.is_connected:
                    dead = True
                if dead:
                    self._cleanup_state_locked(state)
                    exited.append(ExitedProfileInfo(profile_id=profile_id, exit_code=rc))
        return exited

    def poll_exited_profiles(self) -> list[str]:
        """Detect profiles whose Chrome windows were closed externally and clean up resources."""
        return [info.profile_id for info in self.poll_exited_profiles_detailed()]

    def _resolve_chrome_binary(self, app_config: AppConfig) -> str:
        if app_config.chrome_binary_path and Path(app_config.chrome_binary_path).is_file():
            return app_config.chrome_binary_path
        detected = detect_browsers(self._config_store.data_dir)
        if not detected:
            raise FileNotFoundError(
                "Không tìm thấy trình duyệt Chrome/Chromium. "
                "Vui lòng vào Settings chọn đường dẫn Chrome hoặc bấm 'Tải Chrome for Testing'."
            )
        return detected[0].path

    def _build_chrome_command(
        self,
        *,
        chrome_bin: str,
        app_config: AppConfig,
        profile: ProfileConfig,
        user_data_dir: Path,
        local_proxy_port: int,
        wm_class: str,
        ext_path_str: str = "",
        headless: bool = False,
    ) -> tuple[list[str], bool, int, bool, str]:
        """Build the Chrome CLI argument vector along with (use_pipe, cdp_port, start_hidden, target_url)."""
        target_url = profile.startup_url.strip() or "https://www.google.com"

        disabled_features = ",".join(
            [
                "Translate",
                "TranslateUI",
                "OptimizationHints",
                "MediaRouter",
                "DialMediaRouteProvider",
                "AutofillServerCommunication",
                "WebAuthenticationConditionalUI",
                "WebAuthenticationPasskeyUpgrade",
                "PasswordGeneration",
            ]
        )

        cmd: list[str] = [
            chrome_bin,
            f"--user-data-dir={user_data_dir}",
            f"--proxy-server=http://127.0.0.1:{local_proxy_port}",
            "--proxy-bypass-list=<-loopback>",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-domain-reliability",
            "--disable-breakpad",
            "--disable-crash-reporter",
            "--disable-client-side-phishing-detection",
            "--no-pings",
            "--disable-notifications",
            "--disable-translate",
            f"--disable-features={disabled_features}",
            "--process-per-site",
        ]

        if not app_config.throttle_hidden_tabs:
            # User explicitly opted into full-speed background execution for hidden tabs
            cmd.extend(
                [
                    "--disable-background-timer-throttling",
                    "--disable-renderer-backgrounding",
                    "--disable-backgrounding-occluded-windows",
                ]
            )

        start_hidden = (not headless) and bool(app_config.embed_browsers)
        if headless:
            cmd.append("--headless=new")
            cmd.append(target_url)
        else:
            # App mode renders pure HTML viewport with no address bar or internal Chrome tabs
            cmd.append(f"--app={target_url}")
            if start_hidden:
                # Keep unattached Chrome off-screen until reparented into its Qt tab
                init_w = max(380, min(1600, int(app_config.portrait_width)))
                cmd.append("--window-position=-32000,-32000")
                cmd.append(f"--window-size={init_w},860")
            if sys.platform.startswith("linux"):
                # Prevent SIGBUS / renderer crashes when /dev/shm is small on Ubuntu VPS
                cmd.append("--disable-dev-shm-usage")
                cmd.append("--ozone-platform=x11")
                cmd.append(f"--class={wm_class}")

        use_pipe = app_config.extension_load_mode == ExtensionLoadMode.CDP_PIPE
        cdp_port = 0
        if use_pipe:
            cmd.extend(["--remote-debugging-pipe", "--enable-unsafe-extension-debugging"])
        else:
            cdp_port = _find_free_port()
            cmd.append(f"--remote-debugging-port={cdp_port}")
            if ext_path_str:
                cmd.append(f"--load-extension={ext_path_str}")

        if profile.extra_args.strip():
            try:
                cmd.extend(shlex.split(profile.extra_args))
            except ValueError:
                pass

        return cmd, use_pipe, cdp_port, start_hidden, target_url

    def start_profile(
        self,
        app_config: AppConfig,
        profile: ProfileConfig,
        *,
        headless: bool = False,
    ) -> ProfileRuntimeState:
        with self._lock:
            if self.is_running(profile.id):
                return self._states[profile.id]
            running_count = len(self.list_running_ids())
            if running_count >= MAX_PROFILES:
                raise RuntimeError(f"Đã đạt tối đa {MAX_PROFILES} profile chạy đồng thời.")

            chrome_bin = self._resolve_chrome_binary(app_config)
            user_data_dir = self._config_store.get_profile_user_data_dir(profile.id)

            # Enforce disabled Translate, Spellcheck, and Autocorrect in Chrome Preferences
            apply_chrome_profile_preferences(user_data_dir)

            # Always start a local proxy bridge so users can hot-swap Direct <-> Proxy live
            local_proxy_port = self._proxy_manager.start_bridge(profile.id, profile.proxy)
            wm_class = f"cmp-profile-{profile.id}"

            ext_info = GitHubExtensionSync.inspect_extension(app_config.extension)
            ext_path_str = str(ext_info.resolved_path) if ext_info.valid else ""
            cmd, use_pipe, cdp_port, start_hidden, target_url = self._build_chrome_command(
                chrome_bin=chrome_bin,
                app_config=app_config,
                profile=profile,
                user_data_dir=user_data_dir,
                local_proxy_port=local_proxy_port,
                wm_class=wm_class,
                ext_path_str=ext_path_str,
                headless=headless,
            )

            state = ProfileRuntimeState(
                profile_id=profile.id,
                status=ProfileStatus.STARTING,
                local_proxy_port=local_proxy_port,
                cdp_port=cdp_port,
                wm_class=wm_class,
            )
            self._states[profile.id] = state

        self._log(
            f"[{profile.name}] Khởi chạy Chrome App Mode -> {target_url} "
            f"(Proxy: {profile.proxy.display_summary()}, Bridge: 127.0.0.1:{local_proxy_port})..."
        )

        try:
            env = clean_subprocess_env()
            if use_pipe:
                pipe_proc = launch_chrome_with_cdp_pipe(
                    cmd, env=env, start_hidden=start_hidden
                )
                cdp = CdpClient.from_pipe(pipe_proc.write_stream, pipe_proc.read_stream)
                state.pipe_proc = pipe_proc
                state.pid = pipe_proc.pid
                state.cdp = cdp
            else:
                popen_kwargs: dict[str, Any] = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                    "env": env,
                }
                if sys.platform == "win32" and start_hidden:
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    si.wShowWindow = 4  # SW_SHOWNOACTIVATE
                    popen_kwargs["startupinfo"] = si
                ws_popen = subprocess.Popen(cmd, **popen_kwargs)
                cdp = CdpClient.from_websocket_port(cdp_port, timeout=15.0)
                state.ws_popen = ws_popen
                state.pid = ws_popen.pid
                state.cdp = cdp

            version_info = cdp.wait_ready(timeout=15.0)
            self._log(
                f"[{profile.name}] Chrome đã sẵn sàng (PID {state.pid}, "
                f"{version_info.get('product', 'Chrome')})."
            )

            if use_pipe and ext_path_str:
                try:
                    ext_id = cdp.load_unpacked_extension(ext_path_str)
                    state.extension_id = ext_id
                    self._log(
                        f"[{profile.name}] Đã nạp extension '{ext_info.name}' "
                        f"v{ext_info.version} (ID: {ext_id})."
                    )
                except CdpError as exc:
                    self._log(f"[{profile.name}] Cảnh báo nạp extension thất bại: {exc}")
            elif not ext_path_str and app_config.extension.shared_dir:
                self._log(
                    f"[{profile.name}] Chưa nạp extension: {ext_info.error or 'không hợp lệ'}."
                )

            try:
                cdp.enable_crash_observer(timeout=2.0)
            except Exception:
                pass

            state.status = ProfileStatus.RUNNING
            return state
        except Exception as exc:
            state.status = ProfileStatus.ERROR
            state.error_message = str(exc)
            self._cleanup_state_locked(state, keep_error=True)
            raise

    @staticmethod
    def _build_reload_payload(
        profile: ProfileConfig,
        *,
        source: str,
        extension_id: str = "",
        ext_name: str = "",
        ext_version: str = "",
        git_changed: bool | None = None,
        old_commit: str = "",
        new_commit: str = "",
        commit_message: str = "",
        page_reloaded: bool = False,
    ) -> dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        return {
            "reloaded": True,
            "source": source,
            "profileId": profile.id,
            "profileName": profile.name,
            "extensionId": extension_id,
            "extensionName": ext_name,
            "extensionVersion": ext_version,
            "gitChanged": git_changed,
            "oldCommit": old_commit,
            "newCommit": new_commit,
            "commitMessage": commit_message,
            "pageReloaded": bool(page_reloaded),
            "timestamp": int(now_dt.timestamp() * 1000),
            "isoTime": now_dt.isoformat(),
        }

    def reload_page(
        self,
        profile: ProfileConfig,
        *,
        app_config: AppConfig | None = None,
    ) -> int:
        """Reload open HTML page(s) inside a running profile and notify the extension."""
        with self._lock:
            state = self._states.get(profile.id)
            if not self.is_running(profile.id) or state is None or state.cdp is None:
                return 0
            cdp = state.cdp
            ext_id = state.extension_id

        token = uuid.uuid4().hex
        stamped = cdp.stamp_pre_reload_token(token)
        count = cdp.reload_open_pages()
        self._log(f"[{profile.name}] Đã tải lại trang web ({count} tab).")
        if count > 0:
            ext_name = ""
            ext_ver = ""
            if app_config is not None:
                ext_info = GitHubExtensionSync.inspect_extension(app_config.extension)
                if ext_info.valid:
                    ext_name = ext_info.name
                    ext_ver = ext_info.version
            payload = self._build_reload_payload(
                profile,
                source="page_reload",
                extension_id=ext_id,
                ext_name=ext_name,
                ext_version=ext_ver,
                page_reloaded=True,
            )
            ok, sig_msg = cdp.dispatch_extension_reload_signal(
                payload,
                extension_id=ext_id,
                wait_ready_timeout=12.0,
                ignore_window_token=token if stamped else "",
            )
            self._log(f"[{profile.name}] {'[OK]' if ok else '[Cảnh báo]'} {sig_msg}")
        return count

    def get_page_title(self, profile_id: str) -> str:
        """Read the active page title from Chrome via CDP."""
        with self._lock:
            state = self._states.get(profile_id)
            if not self.is_running(profile_id) or state is None or state.cdp is None:
                return ""
            cdp = state.cdp
        info = cdp.get_active_page_info()
        return info.get("title", "")

    def measure_chrome_top_inset(self, profile_id: str) -> int | None:
        """Measure Chrome App-Mode's internal titlebar height in physical pixels via CDP."""
        with self._lock:
            state = self._states.get(profile_id)
            if not self.is_running(profile_id) or state is None or state.cdp is None:
                return None
            cdp = state.cdp
        return cdp.measure_chrome_top_inset_px()

    def has_pending_crash_event(self, profile_id: str) -> bool:
        """Fast, non-blocking check whether Chrome already emitted Inspector/Target.targetCrashed."""
        with self._lock:
            state = self._states.get(profile_id)
            if state is None or state.cdp is None:
                return False
            return state.cdp.has_crashed_target_event()

    def check_profile_renderer_health(self, profile_id: str) -> tuple[bool, str]:
        """Probe whether a running profile's active web renderer is still responsive."""
        with self._lock:
            state = self._states.get(profile_id)
            if not self.is_running(profile_id) or state is None or state.cdp is None:
                return True, ""
            cdp = state.cdp
        ok, reason = cdp.is_page_responsive(timeout=4.0)
        if ok:
            # Ensure passive Inspector.enable observer stays attached after navigations or startup
            cdp.enable_crash_observer(timeout=2.0)
        return ok, reason

    def notify_crash_recovery(
        self,
        profile_id: str,
        payload: dict[str, Any],
        *,
        wait_ready_timeout: float = 15.0,
    ) -> tuple[bool, str]:
        """Deliver crash-recovery signal to the web page localStorage (+ CustomEvent & extension storage)."""
        with self._lock:
            state = self._states.get(profile_id)
            if not self.is_running(profile_id) or state is None or state.cdp is None:
                return False, "Profile chưa chạy để gửi tín hiệu khôi phục."
            cdp = state.cdp
            ext_id = state.extension_id
        cdp.enable_crash_observer(timeout=2.0)
        return cdp.dispatch_crash_recovery_signal(
            payload,
            extension_id=ext_id,
            wait_ready_timeout=wait_ready_timeout,
        )

    def recover_renderer_crash(
        self,
        profile: ProfileConfig,
        payload: dict[str, Any],
        *,
        wait_ready_timeout: float = 18.0,
    ) -> tuple[bool, str]:
        """Reload/reopen a crashed Aw-Snap tab in-place (Tier 1+2 verified) and notify the extension."""
        with self._lock:
            state = self._states.get(profile.id)
            if not self.is_running(profile.id) or state is None or state.cdp is None:
                return False, f"[{profile.name}] Chrome đã dừng trong lúc khôi phục tab."
            cdp = state.cdp
            ext_id = state.extension_id

        reloaded = cdp.recover_web_page(profile.startup_url)
        if not reloaded:
            return False, f"[{profile.name}] Không thể hồi phục tab bị crash bằng CDP (cần khởi động lại Chrome)."

        ok, sig_msg = cdp.dispatch_crash_recovery_signal(
            payload,
            extension_id=ext_id,
            wait_ready_timeout=wait_ready_timeout,
        )
        return (
            True,
            f"[{profile.name}] Đã tự tải lại tab bị crash. {sig_msg}"
            if ok
            else f"[{profile.name}] Đã tự tải lại tab bị crash ({sig_msg}).",
        )

    def reload_extension(
        self,
        app_config: AppConfig,
        profile: ProfileConfig,
        *,
        source: str = "reload_single",
        git_changed: bool | None = None,
        old_commit: str = "",
        new_commit: str = "",
        commit_message: str = "",
    ) -> tuple[bool, str]:
        """Reload shared extension on a single running profile without closing Chrome, then signal extension."""
        with self._lock:
            state = self._states.get(profile.id)
            if not self.is_running(profile.id) or state is None or state.cdp is None:
                return False, f"[{profile.name}] Profile chưa chạy."
            cdp = state.cdp

        ext_info = GitHubExtensionSync.inspect_extension(app_config.extension)
        if not ext_info.valid:
            return False, f"[{profile.name}] Extension không hợp lệ: {ext_info.error}"

        ext_path = str(ext_info.resolved_path)
        try:
            should_reload_pages = bool(app_config.extension.auto_reload_tabs_after_ext_reload)
            pre_reload_token = uuid.uuid4().hex if should_reload_pages else ""
            stamped = cdp.stamp_pre_reload_token(pre_reload_token) if pre_reload_token else False

            if cdp.mode == "pipe":
                new_id = cdp.reload_extension_via_pipe(ext_path, state.extension_id)
                state.extension_id = new_id
                reloaded_pages = cdp.reload_open_pages() if should_reload_pages else 0
                base_msg = (
                    f"[{profile.name}] Reload extension '{ext_info.name}' v{ext_info.version} "
                    f"thành công (ID: {new_id}, F5 {reloaded_pages} tab)."
                )
            else:
                count = cdp.reload_extension_via_extensions_page(state.extension_id)
                reloaded_pages = cdp.reload_open_pages() if should_reload_pages else 0
                base_msg = (
                    f"[{profile.name}] Reload {count} unpacked extension thành công "
                    f"(F5 {reloaded_pages} tab)."
                )

            if reloaded_pages == 0:
                time.sleep(0.35)

            payload = self._build_reload_payload(
                profile,
                source=source,
                extension_id=state.extension_id,
                ext_name=ext_info.name,
                ext_version=ext_info.version,
                git_changed=git_changed,
                old_commit=old_commit,
                new_commit=new_commit or ext_info.git_commit,
                commit_message=commit_message,
                page_reloaded=reloaded_pages > 0,
            )
            sig_ok, sig_msg = cdp.dispatch_extension_reload_signal(
                payload,
                extension_id=state.extension_id,
                wait_ready_timeout=30.0 if reloaded_pages > 0 else 2.5,
                ignore_window_token=pre_reload_token if (stamped and reloaded_pages > 0) else "",
            )
            self._log(base_msg)
            self._log(f"[{profile.name}] {'[OK]' if sig_ok else '[Cảnh báo]'} {sig_msg}")
            return True, base_msg
        except Exception as exc:
            err = f"[{profile.name}] Reload extension thất bại: {exc}"
            self._log(err)
            return False, err

    def wait_for_profile_page_load(
        self,
        profile: ProfileConfig,
        *,
        timeout: float = 30.0,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        """Wait for a running profile's startup page to finish loading (readyState === 'complete')."""
        with self._lock:
            state = self._states.get(profile.id)
            if not self.is_running(profile.id) or state is None or state.cdp is None:
                return False, "Profile chưa chạy."
            cdp = state.cdp
        ok, detail = cdp.wait_for_page_load(
            startup_url=profile.startup_url,
            timeout=timeout,
            cancel_event=cancel_event,
        )
        if ok:
            try:
                cdp.enable_crash_observer(timeout=2.0)
            except Exception:
                pass
        return ok, detail

    def reload_all_extensions(
        self,
        app_config: AppConfig,
        *,
        source: str = "reload_all",
        git_changed: bool | None = None,
        old_commit: str = "",
        new_commit: str = "",
        commit_message: str = "",
        delay_seconds: float | None = None,
        progress_cb: Callable[[str], None] | None = None,
        wake_cb: Callable[[str, bool], None] | None = None,
        focus_cb: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, tuple[bool, str]]:
        """Reload shared extension sequentially: show profile, wait page complete + delay_seconds (including last)."""
        running_set = set(self.list_running_ids())
        targets = [p for p in app_config.profiles if p.id in running_set]
        if not targets:
            return {}

        wait_sec = (
            float(app_config.batch_delay_seconds)
            if delay_seconds is None
            else max(0.0, float(delay_seconds))
        )
        total = len(targets)
        results: dict[str, tuple[bool, str]] = {}

        for idx, prof in enumerate(targets, start=1):
            if cancel_event is not None and cancel_event.is_set():
                self._log("Đã hủy hàng đợi reload hàng loạt.")
                break

            if focus_cb is not None:
                try:
                    focus_cb(prof.id)
                except Exception:
                    pass
            elif wake_cb is not None:
                try:
                    wake_cb(prof.id, True)
                except Exception:
                    pass

            if progress_cb is not None:
                progress_cb(
                    f"Reload hàng loạt ({idx}/{total}): Đang reload & chờ tải xong '{prof.name}'..."
                )

            try:
                res = self.reload_extension(
                    app_config,
                    prof,
                    source=source,
                    git_changed=git_changed,
                    old_commit=old_commit,
                    new_commit=new_commit,
                    commit_message=commit_message,
                )
                results[prof.id] = res
            finally:
                is_last = idx >= total
                if wait_sec > 0 and (cancel_event is None or not cancel_event.is_set()):
                    secs_int = int(round(wait_sec))
                    if is_last:
                        msg = (
                            f"Reload hàng loạt ({idx}/{total}): '{prof.name}' đã tải xong — "
                            f"chờ {secs_int}s hoàn tất đăng nhập rồi về Tổng quan..."
                        )
                    else:
                        next_name = targets[idx].name
                        msg = (
                            f"Reload hàng loạt ({idx}/{total}): '{prof.name}' đã tải xong — "
                            f"chờ {secs_int}s trước khi reload '{next_name}'..."
                        )
                    self._log(msg)
                    if progress_cb is not None:
                        progress_cb(msg)

                    # Sleep in 1s slices (or wait on cancel_event) so Stop All / Close cancels immediately
                    remaining = wait_sec
                    while remaining > 0:
                        step = min(1.0, remaining)
                        if cancel_event is not None:
                            if cancel_event.wait(timeout=step):
                                break
                        else:
                            time.sleep(step)
                        remaining -= step

                if wake_cb is not None:
                    try:
                        wake_cb(prof.id, False)
                    except Exception:
                        pass

        return results

    def hot_update_proxy(self, profile: ProfileConfig) -> None:
        """Apply updated proxy settings immediately to a running profile's bridge."""
        if self.is_running(profile.id):
            port = self._proxy_manager.update_bridge(profile.id, profile.proxy)
            if port:
                self._log(
                    f"[{profile.name}] Đã đổi proxy nóng -> {profile.proxy.display_summary()} "
                    f"(Bridge 127.0.0.1:{port})."
                )

    def stop_profile(self, profile_id: str) -> None:
        with self._lock:
            state = self._states.get(profile_id)
            if state is None:
                return
            self._cleanup_state_locked(state)

    def stop_all(self) -> None:
        with self._lock:
            for profile_id in list(self._states.keys()):
                self._cleanup_state_locked(self._states[profile_id])

    def _cleanup_state_locked(
        self, state: ProfileRuntimeState, *, keep_error: bool = False
    ) -> None:
        if state.cdp is not None:
            try:
                state.cdp.close_browser()
            except Exception:
                pass
            state.cdp = None

        if state.pipe_proc is not None:
            try:
                if state.pipe_proc.poll() is None:
                    time.sleep(0.25)
                    if state.pipe_proc.poll() is None:
                        state.pipe_proc.terminate()
                        time.sleep(0.3)
                        if state.pipe_proc.poll() is None:
                            state.pipe_proc.kill()
            except Exception:
                pass
            state.pipe_proc.close_handles()
            state.pipe_proc = None

        if state.ws_popen is not None:
            try:
                if state.ws_popen.poll() is None:
                    state.ws_popen.terminate()
                    try:
                        state.ws_popen.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        state.ws_popen.kill()
            except Exception:
                pass
            state.ws_popen = None

        self._proxy_manager.stop_bridge(state.profile_id)
        state.pid = 0
        state.local_proxy_port = 0
        state.cdp_port = 0
        state.extension_id = ""
        if not keep_error:
            state.status = ProfileStatus.STOPPED
            state.error_message = ""
