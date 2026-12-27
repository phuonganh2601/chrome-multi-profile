"""Offscreen PySide6 GUI smoke tests."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from cmp_app.constants import MAX_PROFILES
from cmp_app.models import ProfileConfig, ProxyType
from cmp_app.proxy.manager import ProxyBridgeManager
from cmp_app.storage.config_store import ConfigStore
from cmp_app.ui.main_window import MainWindow
from cmp_app.ui.profile_dialog import ProfileDialog
from cmp_app.ui.settings_dialog import SettingsDialog


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_main_window_and_dialogs_smoke(qapp, tmp_path: Path) -> None:
    store = ConfigStore(data_dir=tmp_path)
    win = MainWindow(config_store=store)
    try:
        assert len(win._config.profiles) == 1
        assert win.sidebar.add_btn.isEnabled()

        # Add profiles up to MAX_PROFILES (10)
        while len(win._config.profiles) < MAX_PROFILES:
            store.add_profile(
                win._config,
                ProfileConfig(name=f"Profile {len(win._config.profiles) + 1}"),
            )
        win._refresh_all_ui()
        assert len(win._config.profiles) == MAX_PROFILES
        assert not win.sidebar.add_btn.isEnabled()

        # ProfileDialog quick-paste test
        pm = ProxyBridgeManager()
        try:
            dlg = ProfileDialog(pm, parent=win)
            dlg.quick_paste_edit.setText("ssh://admin:s3cr3t@10.0.0.5:2222")
            dlg._on_quick_parse()
            parsed_proxy = dlg._build_proxy_config()
            assert parsed_proxy.proxy_type == ProxyType.SSH
            assert parsed_proxy.host == "10.0.0.5"
            assert parsed_proxy.port == 2222
            assert parsed_proxy.username == "admin"
            assert parsed_proxy.password == "s3cr3t"
            dlg.close()
        finally:
            pm.shutdown()

        # SettingsDialog instantiation
        sdlg = SettingsDialog(win._config, store.data_dir, parent=win)
        assert sdlg.branch_edit.text() == "main"
        sdlg.close()

        # Verify custom app icon & SVG button icons render cleanly
        from cmp_app.ui.icons import get_app_icon, get_icon

        assert not get_app_icon().isNull()
        assert not get_icon("git_pull").isNull()
        assert not get_icon("reload_page").isNull()
        assert not get_icon("close").isNull()
        assert not get_icon("copy").isNull()
    finally:
        win.close()


def test_add_duplicate_persist_and_tab_close_button(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cmp_app.models import ProxyConfig

    store = ConfigStore(data_dir=tmp_path)
    win = MainWindow(config_store=store)
    try:
        # Configure Profile 1 with custom URL & SSH proxy
        win._config.profiles[0].startup_url = "https://example.com/app"
        win._config.profiles[0].proxy = ProxyConfig(
            proxy_type=ProxyType.SSH,
            host="10.0.0.8",
            port=22,
            username="ssh_u",
            password="ssh_secret_password",
            enabled=True,
        )
        store.save(win._config)

        # Duplicate Profile 1 via MainWindow.duplicate_profile (auto-accept dialog)
        monkeypatch.setattr(ProfileDialog, "exec", lambda self: 1)
        win.duplicate_profile(win._config.profiles[0].id)
        qapp.processEvents()

        assert len(win._config.profiles) == 2
        assert win.sidebar._list_layout.count() - 1 == 2
        cloned = win._config.profiles[1]
        assert cloned.id != win._config.profiles[0].id
        assert cloned.name == "Profile 1 (Copy)"
        assert cloned.startup_url == "https://example.com/app"
        assert cloned.proxy.host == "10.0.0.8"
        assert cloned.proxy.password == "ssh_secret_password"

        # Verify custom close button widget helper
        close_holder = win._make_tab_close_button(cloned.id)
        assert close_holder is not None
    finally:
        win.close()

    # Reopen MainWindow from disk -> both profiles must persist!
    win2 = MainWindow(config_store=ConfigStore(data_dir=tmp_path))
    try:
        assert [p.name for p in win2._config.profiles] == ["Profile 1", "Profile 1 (Copy)"]
        assert win2._config.profiles[1].proxy.password == "ssh_secret_password"
    finally:
        win2.close()
