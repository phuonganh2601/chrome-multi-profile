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
    from PySide6.QtCore import Qt
    from cmp_app.ui.main_window import _format_web_tab_title

    store = ConfigStore(data_dir=tmp_path)
    win = MainWindow(config_store=store)
    try:
        assert len(win._config.profiles) == 1
        assert win.dashboard_tab.add_btn.isEnabled()

        # Add profiles up to MAX_PROFILES (10)
        while len(win._config.profiles) < MAX_PROFILES:
            store.add_profile(
                win._config,
                ProfileConfig(name=f"Profile {len(win._config.profiles) + 1}"),
            )
        win._refresh_all_ui()
        assert len(win._config.profiles) == MAX_PROFILES
        assert not win.dashboard_tab.add_btn.isEnabled()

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
        assert sdlg.portrait_width_spin.value() == 700
        assert sdlg.throttle_hidden_chk.isChecked() is True
        sdlg.close()

        # Verify frameless 42px TabBar, Windows-11 46x41 controls, Portrait 700px at (0, 0)
        assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
        assert win.title_tab_bar.height() == 42
        assert win.min_btn.width() > win.min_btn.height()
        assert win.max_btn.width() == 46 and win.close_btn.width() == 46
        assert win.minimumWidth() <= 380
        assert win.width() == 700
        assert win.pos().x() == 0 and win.pos().y() == 0
        assert win._is_portrait is True
        assert not win.portrait_tab_btn.isHidden()
        assert win.tab_bar.isHidden()
        assert not win.log_drawer.isVisible()

        # Open 4 profile tabs: Portrait shows 1 full-width tab + Dropdown + [<][>] buttons, Landscape shows tab_bar + 1/3 width H-scroll
        p_ids = [p.id for p in win._config.profiles[:4]]
        for p in win._config.profiles[:4]:
            win._register_browser_tab(p)
        win.tab_bar.setCurrentIndex(0)
        win._activate_profile_tab(0)
        assert win.visible_profile_ids() == [p_ids[0]]
        assert "(1/4)" in win.portrait_tab_btn.text()
        assert not win.portrait_tab_prev_btn.isHidden()
        assert not win.portrait_tab_next_btn.isHidden()
        assert not win.portrait_tab_close_btn.isHidden()
        assert win._tabs_by_profile[p_ids[0]].maximumWidth() > 700  # freely resizable in portrait
        assert (
            win.browser_scroll.horizontalScrollBarPolicy()
            == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        # Verify Portrait [<] and [>] tab jump navigation (wrap-around + jump from Home)
        win.navigate_next_profile_tab()
        assert win.visible_profile_ids() == [p_ids[1]]
        assert "(2/4)" in win.portrait_tab_btn.text()
        win.navigate_prev_profile_tab()
        assert win.visible_profile_ids() == [p_ids[0]]
        win.navigate_prev_profile_tab()  # wrap 0 -> 3
        assert win.visible_profile_ids() == [p_ids[3]]
        assert "(4/4)" in win.portrait_tab_btn.text()
        win.navigate_next_profile_tab()  # wrap 3 -> 0
        assert win.visible_profile_ids() == [p_ids[0]]
        win.show_dashboard()
        assert win._home_active is True
        win.navigate_next_profile_tab()  # from Home -> first tab
        assert win._home_active is False
        assert win.visible_profile_ids() == [p_ids[0]]
        win.show_dashboard()
        win.navigate_prev_profile_tab()  # from Home -> last tab
        assert win._home_active is False
        assert win.visible_profile_ids() == [p_ids[3]]

        win.toggle_orientation()
        assert win._is_portrait is False
        assert win.portrait_tab_btn.isHidden()
        assert win.portrait_tab_prev_btn.isHidden()
        assert win.portrait_tab_next_btn.isHidden()
        assert win.portrait_tab_close_btn.isHidden()
        assert not win.tab_bar.isHidden()
        assert (
            win.browser_scroll.horizontalScrollBarPolicy()
            == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        expected_pane_w = win.landscape_pane_width()
        assert len(win.visible_profile_ids()) == 4
        for pid in p_ids:
            assert win._tabs_by_profile[pid].minimumWidth() == expected_pane_w
            assert win._tabs_by_profile[pid].maximumWidth() == expected_pane_w

        # Switch back to Portrait -> returns to 700px at (0, 0) with 1 visible pane & Dropdown + [<][>] visible
        win.tab_bar.setCurrentIndex(3)
        win._activate_profile_tab(3)
        win.toggle_orientation()
        assert win._is_portrait is True
        assert win.width() == 700
        assert win.visible_profile_ids() == [p_ids[3]]
        assert "(4/4)" in win.portrait_tab_btn.text()
        assert not win.portrait_tab_btn.isHidden()
        assert not win.portrait_tab_prev_btn.isHidden()
        assert not win.portrait_tab_next_btn.isHidden()
        assert win.tab_bar.isHidden()

        # Verify manual 1:1 right-edge resize tracks cursor delta accurately (no jump to max right)
        from PySide6.QtCore import QPoint, QRect

        win.setGeometry(QRect(0, 0, 700, 800))
        win._manual_resize_edges = Qt.Edge.RightEdge
        win._manual_resize_origin = QPoint(699, 300)
        win._manual_resize_start_geom = QRect(win.geometry())
        win._apply_manual_resize(QPoint(779, 300))  # +80px right
        assert win.width() == 780
        win._apply_manual_resize(QPoint(599, 300))  # -100px left from start
        assert win.width() == 600
        win._manual_resize_edges = Qt.Edge(0)

        # Verify manual 1:1 window drag keeps exact cursor offset (never jumps window top-left to cursor)
        win.move(100, 50)
        win._start_window_drag(QPoint(420, 70))  # grip at local (320, 20)
        assert win._manual_drag_offset == QPoint(320, 20)
        win._update_window_drag(QPoint(520, 120))  # move cursor +100,+50
        assert win.pos() == QPoint(200, 100)
        win._end_window_drag()
        assert win._manual_drag_offset is None
        win._apply_portrait_geometry()

        # Verify Pull/Reload live status banner helpers
        win.dashboard_tab.set_pull_busy(True)
        assert not win.dashboard_tab.pull_reload_btn.isEnabled()
        win.dashboard_tab.set_sync_feedback("Đã cập nhật mới", state="ok")
        assert win.dashboard_tab.sync_feedback_lbl.text() == "Đã cập nhật mới"
        win.dashboard_tab.set_pull_busy(False)
        assert win.dashboard_tab.pull_reload_btn.isEnabled()

        # Clean up test-registered tabs -> [<][>] hidden when 0 tabs open
        for pid in list(win._tabs_by_profile.keys()):
            win._remove_browser_tab(pid)
        assert win.portrait_tab_prev_btn.isHidden()
        assert win.portrait_tab_next_btn.isHidden()

        # Verify web-title tab label formatting
        assert _format_web_tab_title("Tôn Thái", "Profile 1") == "Tôn Thái"
        assert _format_web_tab_title("", "Profile 1") == "Profile 1"
        assert _format_web_tab_title("about:blank", "Profile 1") == "Profile 1"
        assert _format_web_tab_title("A" * 30, "Profile 1").endswith("…")

        # Verify custom app icon & SVG button icons render cleanly
        from cmp_app.ui.icons import get_app_icon, get_icon

        assert not get_app_icon().isNull()
        assert not get_icon("git_pull").isNull()
        assert not get_icon("reload_page").isNull()
        assert not get_icon("close").isNull()
        assert not get_icon("copy").isNull()
        assert not get_icon("more").isNull()
        assert not get_icon("portrait").isNull()
        assert not get_icon("landscape").isNull()
        assert not get_icon("win_min").isNull()
        assert not get_icon("win_max").isNull()
        assert not get_icon("win_restore").isNull()
        assert not get_icon("chevron_down").isNull()
        assert not get_icon("chevron_left").isNull()
        assert not get_icon("chevron_right").isNull()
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
        assert win.dashboard_tab._list_layout.count() == 2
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


def test_profile_and_settings_dialogs_save_real_enums_to_disk(qapp, tmp_path: Path) -> None:
    from cmp_app.models import ExtensionLoadMode

    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    pm = ProxyBridgeManager()
    try:
        # 1. Edit Profile 1 via real ProfileDialog._on_save() with SOCKS5 proxy
        pdlg = ProfileDialog(pm, profile=cfg.profiles[0])
        pdlg.name_edit.setText("Profile 1 Updated")
        pdlg.quick_paste_edit.setText("socks5://u1:p1@1.2.3.4:1080")
        pdlg._on_quick_parse()
        pdlg._on_save()
        updated = pdlg.get_profile()
        assert type(updated.proxy.proxy_type) is ProxyType
        store.update_profile(cfg, updated)
        pdlg.close()

        # 2. Add Profile 2 via real ProfileDialog._on_save() with SSH proxy
        pdlg2 = ProfileDialog(pm, default_name="Profile 2 SSH")
        pdlg2.quick_paste_edit.setText("ssh://root:pw22@5.6.7.8:22")
        pdlg2._on_quick_parse()
        pdlg2._on_save()
        created = pdlg2.get_profile()
        assert type(created.proxy.proxy_type) is ProxyType
        store.add_profile(cfg, created)
        pdlg2.close()

        # 3. Save Settings via real SettingsDialog._on_save()
        sdlg = SettingsDialog(cfg, store.data_dir)
        sdlg.repo_url_edit.setText("https://github.com/org/private-ext.git")
        sdlg.token_edit.setText("github_pat_example_123")
        sdlg.load_mode_combo.setCurrentIndex(1)
        sdlg.portrait_width_spin.setValue(760)
        sdlg.throttle_hidden_chk.setChecked(False)
        sdlg.auto_reload_crash_chk.setChecked(False)
        assert sdlg.batch_delay_spin.value() == 5
        sdlg.batch_delay_spin.setValue(15)
        sdlg._on_save()
        saved_cfg = sdlg.get_config()
        assert type(saved_cfg.extension_load_mode) is ExtensionLoadMode
        assert saved_cfg.portrait_width == 760
        assert saved_cfg.throttle_hidden_tabs is False
        assert saved_cfg.auto_reload_on_crash is False
        assert saved_cfg.batch_delay_seconds == 15
        store.save(saved_cfg)
        sdlg.close()
    finally:
        pm.shutdown()

    reloaded = store.load()
    assert [p.name for p in reloaded.profiles] == ["Profile 1 Updated", "Profile 2 SSH"]
    assert reloaded.profiles[0].proxy.proxy_type is ProxyType.SOCKS5
    assert reloaded.profiles[1].proxy.proxy_type is ProxyType.SSH
    assert reloaded.extension_load_mode is ExtensionLoadMode.LOAD_EXTENSION_FLAG
    assert reloaded.extension.github_token == "github_pat_example_123"
    assert reloaded.portrait_width == 760
    assert reloaded.throttle_hidden_tabs is False
    assert reloaded.auto_reload_on_crash is False
    assert reloaded.batch_delay_seconds == 15


def test_crash_recovery_watchdog_and_backoff(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cmp_app.browser.process_manager import ExitedProfileInfo

    store = ConfigStore(data_dir=tmp_path)
    win = MainWindow(config_store=store)
    try:
        prof = win._config.profiles[0]
        assert win._config.auto_reload_on_crash is True

        # 1. Backoff increases linearly up to 10s and caps at 5 crashes within 120s window
        t0 = 1000.0
        for expected_idx in range(1, 6):
            allowed, backoff_ms, total = win._record_crash_and_get_backoff(
                prof.id, now=t0 + expected_idx
            )
            assert allowed is True
            assert backoff_ms == min(10000, 2000 * expected_idx)
            assert total == expected_idx
        allowed6, _, total6 = win._record_crash_and_get_backoff(prof.id, now=t0 + 10.0)
        assert allowed6 is False
        assert total6 == 5
        # After 120s window expires, auto-recovery is allowed again
        allowed_later, backoff_later, total_later = win._record_crash_and_get_backoff(
            prof.id, now=t0 + 200.0
        )
        assert allowed_later is True
        assert backoff_later == 2000
        assert total_later == 6

        # Reset history for clean tick simulation
        win._crash_history.clear()
        win._total_crash_counts.clear()

        # 2. Unexpected process exit schedules auto-restart and keeps tab open
        scheduled: list[tuple[str, dict]] = []
        monkeypatch.setattr(
            win,
            "_restart_crashed_profile",
            lambda p, payload: scheduled.append((p.id, payload)),
        )
        from PySide6.QtCore import QTimer

        monkeypatch.setattr(QTimer, "singleShot", lambda _ms, fn: fn())

        win._register_browser_tab(prof)
        monkeypatch.setattr(
            win._browser_manager,
            "poll_exited_profiles_detailed",
            lambda: [ExitedProfileInfo(profile_id=prof.id, exit_code=-9)],
        )
        win._on_tick()
        assert prof.id in win._tabs_by_profile
        assert len(scheduled) == 1
        assert scheduled[0][0] == prof.id
        assert scheduled[0][1]["crashed"] is True
        assert scheduled[0][1]["reason"] == "process_crash"
        assert scheduled[0][1]["exitCode"] == -9
        assert scheduled[0][1]["profileId"] == prof.id
        assert scheduled[0][1]["crashCount"] == 1

        # 3. Intentional stop_profile must NOT trigger crash recovery
        scheduled.clear()
        win._recovering_profiles.clear()
        win._stopping_profiles.add(prof.id)
        win._on_tick()
        assert scheduled == []
        assert prof.id not in win._tabs_by_profile

        # 4. Hidden tab instant targetCrashed detection & Aw-Snap title detection
        win._stopping_profiles.clear()
        win._crash_history.clear()
        win._total_crash_counts.clear()
        win._register_browser_tab(prof)
        win.show_dashboard()  # tab is now hidden!
        renderer_triggers: list[tuple[str, str]] = []
        monkeypatch.setattr(win._browser_manager, "poll_exited_profiles_detailed", lambda: [])
        monkeypatch.setattr(win._browser_manager, "is_running", lambda pid: pid == prof.id)
        monkeypatch.setattr(win._browser_manager, "has_pending_crash_event", lambda pid: pid == prof.id)
        monkeypatch.setattr(
            win,
            "_handle_renderer_crash",
            lambda p, reason: renderer_triggers.append((p.id, reason)),
        )
        win._on_tick()
        assert renderer_triggers == [(prof.id, "target_crashed")]

        # Aw, Snap! window title also triggers immediately even without pending CDP event
        renderer_triggers.clear()
        monkeypatch.setattr(win._browser_manager, "has_pending_crash_event", lambda _pid: False)
        monkeypatch.setattr(win._tabs_by_profile[prof.id], "get_window_title", lambda: "Aw, Snap!")
        win._on_tick()
        assert renderer_triggers == [(prof.id, "aw_snap_title")]
    finally:
        win.close()


def test_sequential_batch_start_and_reload_queues(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox
    from cmp_app.browser.process_manager import ProfileRuntimeState, ProfileStatus
    from cmp_app.github_ext.sync_manager import GitHubExtensionSync, SyncResult

    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    assert cfg.batch_delay_seconds == 5  # new default is 5s
    cfg.profiles[0].name = "P1"
    p2 = store.add_profile(cfg, ProfileConfig(name="P2"))
    p3 = store.add_profile(cfg, ProfileConfig(name="P3"))
    cfg.extension.github_repo_url = "https://github.com/example/ext.git"
    store.save(cfg)

    win = MainWindow(config_store=store)
    try:
        # Guard: completion of Start All, Reload All, Pull & Reload, and Reload Single must NOT show QMessageBox!
        def _forbid_popup(*args, **kwargs):
            raise AssertionError(f"Unexpected blocking QMessageBox popup: {args}")

        monkeypatch.setattr(QMessageBox, "information", _forbid_popup)
        monkeypatch.setattr(QMessageBox, "warning", _forbid_popup)

        events: list[tuple] = []

        # Run workers synchronously so we assert exact sequential order deterministically
        def _sync_run_worker(fn, on_ok=None, on_err=None, *args, **kwargs):
            try:
                res = fn(*args, **kwargs)
                if on_ok:
                    on_ok(res)
            except Exception as exc:
                if on_err:
                    on_err(str(exc))
            return None

        def _sync_run_batch_reload(task_fn, *, on_ok, on_err):
            try:
                res = task_fn(
                    lambda msg: win.dashboard_tab.set_sync_feedback(msg, state="info"),
                    win._set_profile_wake_from_worker,
                    win._focus_profile_tab_by_id,
                )
                on_ok(res)
            except Exception as exc:
                on_err(str(exc))
            return None

        monkeypatch.setattr(win, "_run_worker", _sync_run_worker)
        monkeypatch.setattr(win, "_run_batch_reload_worker", _sync_run_batch_reload)
        monkeypatch.setattr(win, "_poll_cdp_page_title", lambda _pid: None)

        def _fake_start(app_config, profile, **_kw):
            # Must be visibly displaying THIS profile tab while starting!
            assert win._home_active is False
            assert win.visible_profile_ids() == [profile.id]
            events.append(("start", profile.name))
            return ProfileRuntimeState(profile_id=profile.id, status=ProfileStatus.RUNNING, pid=100)

        def _fake_wait_load(profile, timeout=30.0, cancel_event=None):
            assert win._home_active is False
            assert win.visible_profile_ids() == [profile.id]
            events.append(("wait_load", profile.name))
            return True, "https://example.com"

        monkeypatch.setattr(win._browser_manager, "start_profile", _fake_start)
        monkeypatch.setattr(win._browser_manager, "wait_for_profile_page_load", _fake_wait_load)

        delays_scheduled: list[int] = []

        def _fake_single_shot(ms: int, fn):
            if ms >= 1000:
                # Tab must still be visibly shown during the post-load delay (even for the last profile!)
                assert win._home_active is False
                delays_scheduled.append(ms)
                events.append(("delay_ms", ms))
            fn()

        monkeypatch.setattr(QTimer, "singleShot", _fake_single_shot)

        # 1. Start All runs strictly sequentially, shows each loading tab + waits 5s (including P3),
        #    and automatically returns to Home (_home_active == True) at the end!
        assert win._home_active is True
        win.start_all_profiles()
        assert win._home_active is True
        assert win._batch_start_active is False
        assert delays_scheduled == [5000, 5000, 5000]
        assert events == [
            ("start", "P1"),
            ("wait_load", "P1"),
            ("delay_ms", 5000),
            ("start", "P2"),
            ("wait_load", "P2"),
            ("delay_ms", 5000),
            ("start", "P3"),
            ("wait_load", "P3"),
            ("delay_ms", 5000),
        ]

        # 2. Reload All & Pull & Reload focus each tab sequentially, wait delay (including last),
        #    return to Home at the end, and show status banner WITHOUT any QMessageBox popup!
        reload_events: list[tuple] = []
        focused_during_reload: list[str] = []
        running_ids = [cfg.profiles[0].id, p2.id, p3.id]
        monkeypatch.setattr(win._browser_manager, "list_running_ids", lambda: list(running_ids))

        def _fake_reload_ext(app_config, profile, **kwargs):
            assert win._home_active is False
            assert win.visible_profile_ids() == [profile.id]
            focused_during_reload.append(profile.id)
            reload_events.append(("reload", profile.name, kwargs.get("source")))
            return True, f"[{profile.name}] OK"

        monkeypatch.setattr(win._browser_manager, "reload_extension", _fake_reload_ext)
        win._config.batch_delay_seconds = 0  # fast deterministic check via MainWindow

        win.reload_all_extensions()
        assert win._home_active is True  # returned to Home!
        assert focused_during_reload == running_ids
        assert reload_events == [
            ("reload", "P1", "reload_all"),
            ("reload", "P2", "reload_all"),
            ("reload", "P3", "reload_all"),
        ]
        assert "3/3" in win.dashboard_tab.sync_feedback_lbl.text()

        # Pull & Reload also focuses sequentially, returns Home, and pops NO QMessageBox
        reload_events.clear()
        focused_during_reload.clear()
        monkeypatch.setattr(
            GitHubExtensionSync,
            "sync",
            staticmethod(
                lambda _ext: SyncResult(
                    ok=True,
                    changed=True,
                    old_commit="1111111",
                    new_commit="2222222",
                    commit_message="feat: test",
                )
            ),
        )
        win.pull_github_and_reload_all()
        assert win._home_active is True
        assert focused_during_reload == running_ids
        assert reload_events == [
            ("reload", "P1", "pull_and_reload"),
            ("reload", "P2", "pull_and_reload"),
            ("reload", "P3", "pull_and_reload"),
        ]
        assert "2222222" in win.dashboard_tab.sync_feedback_lbl.text()

        # Single reload_single_extension also uses status banner, NO QMessageBox
        win._focus_profile_tab_by_id(running_ids[0])
        win.reload_single_extension(running_ids[0])
        assert "P1" in win.dashboard_tab.sync_feedback_lbl.text()

        # 3. Direct manager focus_cb & cancel_event check
        reload_events.clear()
        cancel_ev = threading.Event()

        def _cancel_after_p1(app_config, profile, **kwargs):
            reload_events.append(("reload", profile.name))
            cancel_ev.set()
            return True, "OK"

        monkeypatch.setattr(win._browser_manager, "reload_extension", _cancel_after_p1)
        res_cancelled = win._browser_manager.reload_all_extensions(
            win._config,
            source="reload_all",
            delay_seconds=10.0,
            cancel_event=cancel_ev,
        )
        assert reload_events == [("reload", "P1")]
        assert list(res_cancelled.keys()) == [running_ids[0]]
    finally:
        win.close()
