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

    for _ in range(25):
        targets = cdp.send("Target.getTargets").get("targetInfos") or []
        sw = [
            t
            for t in targets
            if t.get("type") == "service_worker" and ext_id in (t.get("url") or "")
        ]
        if sw:
            attached = cdp.send(
                "Target.attachToTarget",
                {"targetId": sw[0]["targetId"], "flatten": True},
            )
            sid = attached["sessionId"]
            try:
                res = cdp.send(
                    "Runtime.evaluate",
                    {"expression": expression, "awaitPromise": True, "returnByValue": True},
                    session_id=sid,
                )
                return (res.get("result") or {}).get("value")
            finally:
                try:
                    cdp.send("Target.detachFromTarget", {"sessionId": sid})
                except Exception:
                    pass
        time.sleep(0.2)
    raise AssertionError(f"Service worker not found for extension {ext_id}")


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
        _eval_in_extension_sw(
            state.cdp,
            first_id,
            "chrome.storage.local.set({savedConfig: 'keep_across_reload'})",
        )
        stored_before = _eval_in_extension_sw(
            state.cdp, first_id, "chrome.storage.local.get('savedConfig')"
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
