"""Real Google Chrome CDP Pipe integration test: load and hot-reload an MV3 extension."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cmp_app.browser.process_manager import (
    BrowserProcessManager,
    ProfileStatus,
    apply_chrome_profile_preferences,
)
from cmp_app.models import AppConfig, ExtensionConfig, ExtensionLoadMode, ProfileConfig
from cmp_app.proxy.manager import ProxyBridgeManager
from cmp_app.storage.config_store import ConfigStore


def test_profile_preferences_disable_translate_and_spellcheck(tmp_path: Path) -> None:
    user_data = tmp_path / "profile_1"
    default_dir = user_data / "Default"
    default_dir.mkdir(parents=True)
    # Preserve unrelated existing preference keys
    (default_dir / "Preferences").write_text(
        json.dumps({"profile": {"name": "Existing"}, "translate": {"enabled": True}}),
        encoding="utf-8",
    )

    prefs_file = apply_chrome_profile_preferences(user_data)
    data = json.loads(prefs_file.read_text(encoding="utf-8"))
    assert data["profile"]["name"] == "Existing"
    assert data["translate"]["enabled"] is False
    assert data["browser"]["enable_spellchecking"] is False
    assert data["spellcheck"]["use_spelling_service"] is False
    assert data["spellcheck"]["dictionaries"] == []
    assert data["autocorrect"]["enabled"] is False
    assert data["credentials_enable_service"] is False
    assert data["credentials_enable_autosignin"] is False
    assert data["profile"]["password_manager_enabled"] is False
    assert data["profile"]["default_content_setting_values"]["notifications"] == 2
    assert data["password_manager"]["biometric_authentication_before_filling"] is False
    assert data["autofill"]["profile_enabled"] is False
    assert data["autofill"]["credit_card_enabled"] is False
    assert data["signin"]["allowed"] is False
    assert data["download_bubble"]["partial_view_enabled"] is False


def _find_chrome() -> str | None:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def test_reload_extension_via_pipe_never_uninstalls() -> None:
    """Ensure reload_extension_via_pipe reloads in-place without calling Extensions.uninstall."""
    from cmp_app.browser.cdp_client import CdpClient

    sent: list[tuple[str, dict | None]] = []
    client = CdpClient()

    def _fake_send(method: str, params=None, **_kwargs):
        sent.append((method, params))
        if method == "Extensions.loadUnpacked":
            return {"id": "a" * 32}
        return {}

    client.send = _fake_send  # type: ignore[method-assign]
    new_id = client.reload_extension_via_pipe("/tmp/shared_ext", previous_extension_id="a" * 32)
    assert new_id == "a" * 32
    assert [m for m, _ in sent] == ["Extensions.loadUnpacked"]


def _eval_in_extension_sw(cdp, ext_id: str, expression: str):
    import time

    last_err: Exception | None = None
    for _ in range(25):
        targets = cdp.send("Target.getTargets", timeout=3.0).get("targetInfos") or []
        sw = [
            t
            for t in targets
            if t.get("type") == "service_worker" and ext_id in (t.get("url") or "")
        ]
        if sw:
            sid = ""
            try:
                attached = cdp.send(
                    "Target.attachToTarget",
                    {"targetId": sw[0]["targetId"], "flatten": True},
                    timeout=3.0,
                )
                sid = attached["sessionId"]
                res = cdp.send(
                    "Runtime.evaluate",
                    {"expression": expression, "awaitPromise": True, "returnByValue": True},
                    session_id=sid,
                    timeout=4.0,
                )
                return (res.get("result") or {}).get("value")
            except Exception as exc:
                last_err = exc
            finally:
                if sid:
                    try:
                        cdp.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                    except Exception:
                        pass
        time.sleep(0.25)
    raise AssertionError(f"Service worker eval failed for extension {ext_id}: {last_err}")


@pytest.mark.skipif(_find_chrome() is None, reason="Google Chrome / Chromium not installed")
def test_real_chrome_cdp_pipe_load_and_hot_reload_mv3_extension(tmp_path: Path) -> None:
    chrome_bin = _find_chrome()
    assert chrome_bin is not None

    ext_dir = tmp_path / "shared_ext"
    ext_dir.mkdir()
    manifest_file = ext_dir / "manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "CMP Test Extension",
                "version": "1.0.0",
                "permissions": ["storage"],
                "background": {"service_worker": "bg.js"},
            }
        ),
        encoding="utf-8",
    )
    (ext_dir / "bg.js").write_text("self.__TEST_VER = '1.0.0';\n", encoding="utf-8")

    store = ConfigStore(data_dir=tmp_path / "app_data")
    proxy_mgr = ProxyBridgeManager()
    logs: list[str] = []
    browser_mgr = BrowserProcessManager(store, proxy_mgr, log_cb=logs.append)

    profile = ProfileConfig(
        name="Integration Profile 1",
        startup_url="about:blank",
        extra_args="--no-sandbox --disable-gpu",
    )
    app_cfg = AppConfig(
        chrome_binary_path=chrome_bin,
        extension_load_mode=ExtensionLoadMode.CDP_PIPE,
        extension=ExtensionConfig(shared_dir=str(ext_dir), auto_reload_tabs_after_ext_reload=True),
        profiles=[profile],
    )

    try:
        state = browser_mgr.start_profile(app_cfg, profile, headless=True)
        assert state.status == ProfileStatus.RUNNING
        assert state.pid > 0
        assert state.local_proxy_port > 0
        assert len(state.extension_id) == 32, f"Expected 32-char Chrome ext ID, got: {state.extension_id!r}, logs={logs}"
        first_id = state.extension_id

        # Save user settings in chrome.storage.local before reloading
        set_ok = _eval_in_extension_sw(
            state.cdp,
            first_id,
            "(async () => { await chrome.storage.local.set({savedConfig: 'keep_across_reload'}); return true; })()",
        )
        assert set_ok is True
        stored_before = _eval_in_extension_sw(
            state.cdp,
            first_id,
            "(async () => await chrome.storage.local.get('savedConfig'))()",
        )
        assert stored_before == {"savedConfig": "keep_across_reload"}

        # Simulate updating extension files after git pull
        manifest_file.write_text(
            json.dumps(
                {
                    "manifest_version": 3,
                    "name": "CMP Test Extension",
                    "version": "1.0.1",
                    "permissions": ["storage"],
                    "background": {"service_worker": "bg.js"},
                }
            ),
            encoding="utf-8",
        )
        (ext_dir / "bg.js").write_text("self.__TEST_VER = '1.0.1';\n", encoding="utf-8")

        ok, msg = browser_mgr.reload_extension(app_cfg, profile)
        assert ok, f"Reload failed: {msg}"
        assert "1.0.1" in msg
        assert state.extension_id == first_id

        # Verify updated script loaded AND chrome.storage.local survived 100% intact
        loaded_ver = _eval_in_extension_sw(state.cdp, first_id, "self.__TEST_VER")
        stored_after = _eval_in_extension_sw(
            state.cdp, first_id, "chrome.storage.local.get('savedConfig')"
        )
        assert loaded_ver == "1.0.1"
        assert stored_after == {"savedConfig": "keep_across_reload"}

        # Also test reload_all_extensions
        all_res = browser_mgr.reload_all_extensions(app_cfg)
        assert profile.id in all_res
        assert all_res[profile.id][0] is True
    finally:
        browser_mgr.stop_all()
        proxy_mgr.shutdown()


@pytest.mark.skipif(_find_chrome() is None, reason="Google Chrome / Chromium not installed")
def test_real_chrome_crash_recovery_signal_localstorage_and_extension(tmp_path: Path) -> None:
    """Verify real Chrome writes cmp_crash_recovery to page localStorage, dispatches event, and sets chrome.storage.local."""
    import http.server
    import threading
    from cmp_app.browser.cdp_client import CRASH_RECOVERY_EVENT_NAME, CRASH_RECOVERY_STORAGE_KEY

    chrome_bin = _find_chrome()
    assert chrome_bin is not None

    # Local HTTP page that listens for the crash-recovery CustomEvent
    html_body = (
        "<!doctype html><html><head><title>Crash Signal Test</title></head><body>"
        "<script>"
        "window.__cmpEvents = [];"
        f"window.addEventListener({json.dumps(CRASH_RECOVERY_EVENT_NAME)}, (e) => {{"
        "  window.__cmpEvents.push(e.detail);"
        "});"
        "</script><h1>OK</h1></body></html>"
    ).encode("utf-8")

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_body)))
            self.end_headers()
            self.wfile.write(html_body)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    ext_dir = tmp_path / "shared_ext"
    ext_dir.mkdir()
    (ext_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "CMP Crash Signal Ext",
                "version": "1.0.0",
                "permissions": ["storage"],
                "background": {"service_worker": "bg.js"},
            }
        ),
        encoding="utf-8",
    )
    (ext_dir / "bg.js").write_text("self.__READY = true;\n", encoding="utf-8")

    store = ConfigStore(data_dir=tmp_path / "app_data")
    proxy_mgr = ProxyBridgeManager()
    browser_mgr = BrowserProcessManager(store, proxy_mgr)
    profile = ProfileConfig(
        name="Crash Signal Profile",
        startup_url=f"http://127.0.0.1:{port}/",
        extra_args="--no-sandbox --disable-gpu",
    )
    app_cfg = AppConfig(
        chrome_binary_path=chrome_bin,
        extension_load_mode=ExtensionLoadMode.CDP_PIPE,
        extension=ExtensionConfig(shared_dir=str(ext_dir)),
        profiles=[profile],
    )

    try:
        state = browser_mgr.start_profile(app_cfg, profile, headless=True)
        assert state.status == ProfileStatus.RUNNING
        assert state.cdp is not None

        healthy, reason = browser_mgr.check_profile_renderer_health(profile.id)
        assert healthy is True, f"Expected healthy renderer, got {reason}"

        payload = {
            "crashed": True,
            "reason": "process_crash",
            "exitCode": -9,
            "profileId": profile.id,
            "profileName": profile.name,
            "crashCount": 2,
            "timestamp": 1735689600000,
            "isoTime": "2027-01-01T00:00:00+00:00",
        }
        ok, msg = browser_mgr.notify_crash_recovery(profile.id, payload, wait_ready_timeout=15.0)
        assert ok is True, f"notify_crash_recovery failed: {msg}"

        # Read back both localStorage and window.__cmpEvents directly from the live Chrome page
        pages = state.cdp._find_web_page_targets(timeout=5.0)
        assert pages
        attached = state.cdp.send(
            "Target.attachToTarget",
            {"targetId": pages[0]["targetId"], "flatten": True},
        )
        sid = attached["sessionId"]
        try:
            check = state.cdp.send(
                "Runtime.evaluate",
                {
                    "expression": (
                        f"({{ ls: JSON.parse(localStorage.getItem({json.dumps(CRASH_RECOVERY_STORAGE_KEY)}) || 'null'), "
                        "events: window.__cmpEvents })"
                    ),
                    "returnByValue": True,
                },
                session_id=sid,
            )
            val = (check.get("result") or {}).get("value")
            assert val["ls"] == payload
            assert val["events"] == [payload]
        finally:
            state.cdp.send("Target.detachFromTarget", {"sessionId": sid})

        # Also verify chrome.storage.local inside the extension's MV3 service worker received it
        ext_stored = _eval_in_extension_sw(
            state.cdp,
            state.extension_id,
            f"(async () => await chrome.storage.local.get({json.dumps(CRASH_RECOVERY_STORAGE_KEY)}))()",
        )
        assert ext_stored == {CRASH_RECOVERY_STORAGE_KEY: payload}
    finally:
        browser_mgr.stop_all()
        proxy_mgr.shutdown()
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(_find_chrome() is None, reason="Google Chrome / Chromium not installed")
def test_real_chrome_extension_reload_and_page_f5_dispatch_signal(tmp_path: Path) -> None:
    """Verify Pull & Reload (even when gitChanged=False) and page F5 deliver cmp_extension_reloaded on the NEW document."""
    import http.server
    import threading
    from cmp_app.browser.cdp_client import (
        EXTENSION_RELOAD_EVENT_NAME,
        EXTENSION_RELOAD_STORAGE_KEY,
    )

    chrome_bin = _find_chrome()
    assert chrome_bin is not None

    load_counter = {"n": 0}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            load_counter["n"] += 1
            cur_load = load_counter["n"]
            body = (
                "<!doctype html><html><head><title>Reload Signal Test</title></head><body>"
                "<script>"
                f"window.__loadNum = {cur_load};"
                "window.__reloadEvents = [];"
                f"window.addEventListener({json.dumps(EXTENSION_RELOAD_EVENT_NAME)}, (e) => {{"
                "  window.__reloadEvents.push(e.detail);"
                "});"
                "</script><h1>Loaded</h1></body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    ext_dir = tmp_path / "shared_ext"
    ext_dir.mkdir()
    manifest_file = ext_dir / "manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "CMP Reload Signal Ext",
                "version": "1.0.0",
                "permissions": ["storage"],
                "background": {"service_worker": "bg.js"},
            }
        ),
        encoding="utf-8",
    )
    (ext_dir / "bg.js").write_text("self.__VER = '1.0.0';\n", encoding="utf-8")

    store = ConfigStore(data_dir=tmp_path / "app_data")
    proxy_mgr = ProxyBridgeManager()
    browser_mgr = BrowserProcessManager(store, proxy_mgr)
    profile = ProfileConfig(
        name="Reload Signal Profile",
        startup_url=f"http://127.0.0.1:{port}/",
        extra_args="--no-sandbox --disable-gpu",
    )
    app_cfg = AppConfig(
        chrome_binary_path=chrome_bin,
        extension_load_mode=ExtensionLoadMode.CDP_PIPE,
        extension=ExtensionConfig(shared_dir=str(ext_dir), auto_reload_tabs_after_ext_reload=True),
        profiles=[profile],
    )

    def _read_page_state(cdp):
        pages = cdp._find_web_page_targets(timeout=5.0)
        assert pages
        attached = cdp.send(
            "Target.attachToTarget",
            {"targetId": pages[0]["targetId"], "flatten": True},
        )
        sid = attached["sessionId"]
        try:
            res = cdp.send(
                "Runtime.evaluate",
                {
                    "expression": (
                        f"({{ loadNum: window.__loadNum, "
                        f"ls: JSON.parse(localStorage.getItem({json.dumps(EXTENSION_RELOAD_STORAGE_KEY)}) || 'null'), "
                        "events: window.__reloadEvents })"
                    ),
                    "returnByValue": True,
                },
                session_id=sid,
            )
            return (res.get("result") or {}).get("value")
        finally:
            cdp.send("Target.detachFromTarget", {"sessionId": sid})

    try:
        state = browser_mgr.start_profile(app_cfg, profile, headless=True)
        assert state.status == ProfileStatus.RUNNING
        assert state.cdp is not None

        # Wait until initial page finished loading
        initial = None
        for _ in range(30):
            try:
                initial = _read_page_state(state.cdp)
                if initial and initial.get("loadNum"):
                    break
            except Exception:
                pass
            import time

            time.sleep(0.15)
        assert initial is not None and initial["loadNum"] >= 1

        # 1. Pull & Reload with new commit -> page reloads & NEW document receives signal
        manifest_file.write_text(
            json.dumps(
                {
                    "manifest_version": 3,
                    "name": "CMP Reload Signal Ext",
                    "version": "1.0.2",
                    "permissions": ["storage"],
                    "background": {"service_worker": "bg.js"},
                }
            ),
            encoding="utf-8",
        )
        (ext_dir / "bg.js").write_text("self.__VER = '1.0.2';\n", encoding="utf-8")

        res_map = browser_mgr.reload_all_extensions(
            app_cfg,
            source="pull_and_reload",
            git_changed=True,
            old_commit="111aaaa",
            new_commit="222bbbb",
            commit_message="Update handler",
        )
        assert res_map[profile.id][0] is True

        after_pull = _read_page_state(state.cdp)
        assert after_pull["loadNum"] > initial["loadNum"]
        ls_pull = after_pull["ls"]
        assert ls_pull["reloaded"] is True
        assert ls_pull["source"] == "pull_and_reload"
        assert ls_pull["profileId"] == profile.id
        assert ls_pull["extensionVersion"] == "1.0.2"
        assert ls_pull["gitChanged"] is True
        assert ls_pull["oldCommit"] == "111aaaa"
        assert ls_pull["newCommit"] == "222bbbb"
        assert ls_pull["commitMessage"] == "Update handler"
        assert ls_pull["pageReloaded"] is True
        assert after_pull["events"] == [ls_pull]

        ext_stored = _eval_in_extension_sw(
            state.cdp,
            state.extension_id,
            f"(async () => await chrome.storage.local.get({json.dumps(EXTENSION_RELOAD_STORAGE_KEY)}))()",
        )
        assert ext_stored == {EXTENSION_RELOAD_STORAGE_KEY: ls_pull}

        # 2. Pull & Reload with gitChanged=False -> STILL reloads & fires signal
        res_map2 = browser_mgr.reload_all_extensions(
            app_cfg,
            source="pull_and_reload",
            git_changed=False,
            old_commit="222bbbb",
            new_commit="222bbbb",
        )
        assert res_map2[profile.id][0] is True
        after_noop_pull = _read_page_state(state.cdp)
        assert after_noop_pull["loadNum"] > after_pull["loadNum"]
        assert after_noop_pull["ls"]["gitChanged"] is False
        assert after_noop_pull["ls"]["source"] == "pull_and_reload"
        assert after_noop_pull["events"] == [after_noop_pull["ls"]]

        # 3. Direct browser page reload (F5) -> ALSO fires cmp_extension_reloaded with source="page_reload"
        reloaded_cnt = browser_mgr.reload_page(profile, app_config=app_cfg)
        assert reloaded_cnt == 1
        after_f5 = _read_page_state(state.cdp)
        assert after_f5["loadNum"] > after_noop_pull["loadNum"]
        assert after_f5["ls"]["reloaded"] is True
        assert after_f5["ls"]["source"] == "page_reload"
        assert after_f5["ls"]["pageReloaded"] is True
        assert after_f5["events"] == [after_f5["ls"]]
    finally:
        browser_mgr.stop_all()
        proxy_mgr.shutdown()
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(_find_chrome() is None, reason="Google Chrome / Chromium not installed")
def test_real_chrome_aw_snap_observer_and_auto_recovery(tmp_path: Path) -> None:
    """Verify passive Inspector observer catches renderer SIGKILL (Aw, Snap!) in <2s and auto-recovers + signals."""
    import http.server
    import os
    import signal
    import subprocess
    import threading
    import time
    from cmp_app.browser.cdp_client import CRASH_RECOVERY_STORAGE_KEY

    chrome_bin = _find_chrome()
    assert chrome_bin is not None

    loads = {"n": 0}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            loads["n"] += 1
            body = (
                f"<!doctype html><html><head><title>AwSnap-{loads['n']}</title></head>"
                f"<body><h1>Load {loads['n']}</h1></body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    store = ConfigStore(data_dir=tmp_path / "app_data")
    proxy_mgr = ProxyBridgeManager()
    browser_mgr = BrowserProcessManager(store, proxy_mgr)
    profile = ProfileConfig(
        name="AwSnap Profile",
        startup_url=f"http://127.0.0.1:{port}/",
        extra_args="--no-sandbox --disable-gpu",
    )
    app_cfg = AppConfig(
        chrome_binary_path=chrome_bin,
        extension_load_mode=ExtensionLoadMode.CDP_PIPE,
        profiles=[profile],
    )

    try:
        state = browser_mgr.start_profile(app_cfg, profile, headless=True)
        assert state.cdp is not None

        # Wait for initial page & ensure passive crash observer is armed
        for _ in range(30):
            ok, _ = browser_mgr.check_profile_renderer_health(profile.id)
            if ok and loads["n"] >= 1:
                break
            time.sleep(0.15)
        assert loads["n"] >= 1

        # Simulate real Aw, Snap! crash by SIGKILLing this Chrome instance's renderer child process(es)
        import psutil

        rpids = [
            child.pid
            for child in psutil.Process(state.pid).children(recursive=True)
            if "--type=renderer" in " ".join(child.cmdline())
        ]
        assert rpids
        for rpid in rpids:
            try:
                os.kill(rpid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        # Passive Inspector.enable observer must catch targetCrashed almost immediately (<2s)
        caught = False
        for _ in range(40):
            if browser_mgr.has_pending_crash_event(profile.id):
                caught = True
                break
            time.sleep(0.05)
        assert caught is True, "Expected Inspector.targetCrashed event immediately after renderer SIGKILL"

        # Auto-recover & deliver cmp_crash_recovery signal
        payload = {"crashed": True, "reason": "renderer_crash:target_crashed", "crashCount": 1}
        ok, msg = browser_mgr.recover_renderer_crash(profile, payload, wait_ready_timeout=15.0)
        assert ok is True, f"recover_renderer_crash failed: {msg}"
        assert loads["n"] >= 2

        # Verify page is healthy again and localStorage has cmp_crash_recovery
        healthy, reason = browser_mgr.check_profile_renderer_health(profile.id)
        assert healthy is True, f"Expected healthy after recovery, got {reason}"
        pages = state.cdp._find_web_page_targets(timeout=5.0)
        att = state.cdp.send("Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True})
        sid = att["sessionId"]
        try:
            res = state.cdp.send(
                "Runtime.evaluate",
                {
                    "expression": f"JSON.parse(localStorage.getItem({json.dumps(CRASH_RECOVERY_STORAGE_KEY)}) || 'null')",
                    "returnByValue": True,
                },
                session_id=sid,
            )
            assert (res.get("result") or {}).get("value") == payload
        finally:
            state.cdp.send("Target.detachFromTarget", {"sessionId": sid})
    finally:
        browser_mgr.stop_all()
        proxy_mgr.shutdown()
        server.shutdown()
        server.server_close()
