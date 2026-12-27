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
    finally:
        win.close()
