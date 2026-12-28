"""Tests for ConfigStore, Fernet secret encryption, and MAX_PROFILES=10 enforcement."""

from __future__ import annotations

from pathlib import Path

import pytest

from cmp_app.constants import MAX_PROFILES
from cmp_app.models import ProfileConfig, ProxyConfig, ProxyType
from cmp_app.storage.config_store import ConfigStore, MaxProfilesReachedError


def test_secrets_are_encrypted_at_rest(tmp_path: Path) -> None:
    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    assert len(cfg.profiles) == 1

    cfg.extension.github_token = "ghp_super_secret_pat_123456789"
    cfg.profiles[0].proxy = ProxyConfig(
        proxy_type=ProxyType.SOCKS5,
        host="10.0.0.1",
        port=1080,
        username="alice",
        password="my_secret_proxy_password",
        enabled=True,
    )
    store.save(cfg)

    raw_json = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert "ghp_super_secret_pat_123456789" not in raw_json
    assert "my_secret_proxy_password" not in raw_json
    assert '"enc:' in raw_json

    reloaded = store.load()
    assert reloaded.extension.github_token == "ghp_super_secret_pat_123456789"
    assert reloaded.profiles[0].proxy.password == "my_secret_proxy_password"
    assert reloaded.profiles[0].proxy.proxy_type == ProxyType.SOCKS5


def test_max_profiles_cap_enforced(tmp_path: Path) -> None:
    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()

    while len(cfg.profiles) < MAX_PROFILES:
        store.add_profile(cfg, ProfileConfig(name=f"Profile {len(cfg.profiles) + 1}"))

    assert len(cfg.profiles) == MAX_PROFILES

    with pytest.raises(MaxProfilesReachedError):
        store.add_profile(cfg, ProfileConfig(name="Profile 11"))

    # Deleting one allows adding again
    removed_id = cfg.profiles[-1].id
    store.delete_profile(cfg, removed_id)
    assert len(cfg.profiles) == MAX_PROFILES - 1
    store.add_profile(cfg, ProfileConfig(name="Profile 10 Replacement"))
    assert len(cfg.profiles) == MAX_PROFILES


def test_save_fallback_when_os_replace_raises_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()

    def _always_denied(_src, _dst):
        raise PermissionError("Simulated Windows Defender lock")

    monkeypatch.setattr("os.replace", _always_denied)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    store.add_profile(cfg, ProfileConfig(name="Profile Saved Via Fallback"))
    reloaded = store.load()
    assert [p.name for p in reloaded.profiles] == ["Profile 1", "Profile Saved Via Fallback"]


def test_clean_subprocess_env_restores_ld_library_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from cmp_app.constants import clean_subprocess_env

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    # Case 1: LD_LIBRARY_PATH_ORIG present -> restored cleanly
    env1 = clean_subprocess_env(
        {
            "LD_LIBRARY_PATH": "/tmp/app/_internal:/usr/custom/lib",
            "LD_LIBRARY_PATH_ORIG": "/usr/custom/lib",
        }
    )
    assert env1["LD_LIBRARY_PATH"] == "/usr/custom/lib"

    # Case 2: LD_LIBRARY_PATH_ORIG absent -> LD_LIBRARY_PATH removed completely
    env2 = clean_subprocess_env({"LD_LIBRARY_PATH": "/tmp/app/_internal"})
    assert "LD_LIBRARY_PATH" not in env2


def test_chrome_throttle_hidden_tabs_flags_toggle(tmp_path: Path) -> None:
    from cmp_app.browser.process_manager import BrowserProcessManager
    from cmp_app.proxy.manager import ProxyBridgeManager

    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    pm = ProxyBridgeManager()
    try:
        mgr = BrowserProcessManager(store, pm)
        prof = cfg.profiles[0]

        # Default: throttle_hidden_tabs=True -> do NOT pass the 3 anti-throttling flags
        assert cfg.throttle_hidden_tabs is True
        args_throttled, *_ = mgr._build_chrome_command(
            chrome_bin="/usr/bin/google-chrome",
            app_config=cfg,
            profile=prof,
            user_data_dir=tmp_path / "p1",
            local_proxy_port=18080,
            wm_class="cmp_p1",
        )
        assert "--disable-background-timer-throttling" not in args_throttled
        assert "--disable-renderer-backgrounding" not in args_throttled
        assert "--disable-backgrounding-occluded-windows" not in args_throttled
        assert "--window-size=700,860" in args_throttled

        # Disabled: throttle_hidden_tabs=False -> pass all 3 anti-throttling flags
        cfg.throttle_hidden_tabs = False
        cfg.portrait_width = 800
        args_unthrottled, *_ = mgr._build_chrome_command(
            chrome_bin="/usr/bin/google-chrome",
            app_config=cfg,
            profile=prof,
            user_data_dir=tmp_path / "p1",
            local_proxy_port=18080,
            wm_class="cmp_p1",
        )
        assert "--disable-background-timer-throttling" in args_unthrottled
        assert "--disable-renderer-backgrounding" in args_unthrottled
        assert "--disable-backgrounding-occluded-windows" in args_unthrottled
        assert "--window-size=800,860" in args_unthrottled
    finally:
        pm.shutdown()


def test_cft_platform_key_arm64_and_x64(monkeypatch: pytest.MonkeyPatch) -> None:
    import platform
    import sys
    from cmp_app.browser.discovery import _cft_platform_key

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    assert _cft_platform_key() == "linux-arm64"

    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    assert _cft_platform_key() == "linux64"

    monkeypatch.setattr(sys, "platform", "win32")
    assert _cft_platform_key() == "win64"
