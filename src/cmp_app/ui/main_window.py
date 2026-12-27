"""Main window optimized for Portrait (0,0) default with floating overlay Profile Drawer."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.embedder import create_window_embedder
from cmp_app.browser.process_manager import (
    BrowserProcessManager,
    ProfileRuntimeState,
    ProfileStatus,
)
from cmp_app.constants import APP_TITLE, MAX_PROFILES, PROFILE_COLORS
from cmp_app.github_ext.sync_manager import GitHubExtensionSync, SyncResult
from cmp_app.models import AppConfig, ProfileConfig
from cmp_app.proxy.manager import ProxyBridgeManager, ProxyTestResult
from cmp_app.storage.config_store import ConfigStore, MaxProfilesReachedError
from cmp_app.ui.browser_tab import EmbeddedBrowserTab
from cmp_app.ui.dashboard_tab import DashboardTab
from cmp_app.ui.icons import get_app_icon, get_dot_icon, get_icon
from cmp_app.ui.profile_dialog import ProfileDialog
from cmp_app.ui.profile_sidebar import ProfileSidebar
from cmp_app.ui.settings_dialog import SettingsDialog
from cmp_app.ui.workers import FunctionWorker


class MainWindow(QMainWindow):
    """Primary desktop window defaulting to Portrait mode at (0, 0) with overlay Profile Drawer."""

    def __init__(self, config_store: ConfigStore | None = None) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        app_icon = get_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setMinimumSize(380, 520)

        self._config_store = config_store or ConfigStore()
        self._config: AppConfig = self._config_store.load()
        self._proxy_manager = ProxyBridgeManager()
        self._embedder = create_window_embedder()
        self._browser_manager = BrowserProcessManager(
            self._config_store, self._proxy_manager, log_cb=self._threadsafe_log
        )

        self._tabs_by_profile: dict[str, EmbeddedBrowserTab] = {}
        self._workers: set[FunctionWorker] = set()
        self._pending_logs: list[str] = []
        self._is_portrait: bool = True
        self._log_visible: bool = False

        self._build_ui()
        self._apply_portrait_geometry()

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(800)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

        self._refresh_all_ui()
        self.append_log("Ứng dụng Chrome Multi-Profile Manager đã sẵn sàng (chế độ dọc tại 0,0).")

    def _apply_portrait_geometry(self) -> None:
        """Default startup layout: compact vertical portrait window pinned at top-left (0, 0)."""
        self._is_portrait = True
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(540, max(380, avail.width()))
            target_h = max(620, avail.height())
            self.resize(target_w, target_h)
            self.move(0, 0)
        else:
            self.resize(540, 920)
            self.move(0, 0)
        self._update_layout_button()

    def _apply_landscape_geometry(self) -> None:
        """Switch to comfortable horizontal landscape window size."""
        self._is_portrait = False
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(1320, avail.width())
            target_h = min(860, avail.height())
            self.resize(target_w, target_h)
        else:
            self.resize(1320, 860)
        self._update_layout_button()

    def toggle_orientation(self) -> None:
        if self._is_portrait:
            self._apply_landscape_geometry()
        else:
            self._apply_portrait_geometry()

    def _update_layout_button(self) -> None:
        if self._is_portrait:
            self.layout_btn.setIcon(get_icon("landscape", size=15))
            self.layout_btn.setToolTip("Chuyển sang chế độ Ngang (Landscape)")
        else:
            self.layout_btn.setIcon(get_icon("portrait", size=15))
            self.layout_btn.setToolTip("Chuyển về chế độ Dọc (Portrait tại góc 0,0)")

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # --- Minimal Top Bar (fits smoothly down to 380px width) ---
        self.top_bar = QFrame()
        self.top_bar.setStyleSheet(
            "QFrame { background-color: #1E293B; border-bottom: 1px solid #334155; }"
        )
        self.top_bar.setFixedHeight(44)
        tb_layout = QHBoxLayout(self.top_bar)
        tb_layout.setContentsMargins(8, 6, 8, 6)
        tb_layout.setSpacing(6)

        self.profiles_btn = QPushButton("Profiles (0/10)")
        self.profiles_btn.setIcon(get_icon("sidebar", size=15))
        self.profiles_btn.setIconSize(QSize(15, 15))
        self.profiles_btn.setFixedHeight(32)
        self.profiles_btn.setToolTip("Mở ngăn kéo quản lý Profile (hiển thị đè lên web)")
        self.profiles_btn.clicked.connect(self.toggle_profile_drawer)
        tb_layout.addWidget(self.profiles_btn)

        self.pull_reload_btn = QPushButton("Pull && Reload")
        self.pull_reload_btn.setIcon(get_icon("git_pull", size=15))
        self.pull_reload_btn.setIconSize(QSize(15, 15))
        self.pull_reload_btn.setFixedHeight(32)
        self.pull_reload_btn.setProperty("variant", "primary")
        self.pull_reload_btn.setToolTip(
            "Pull phiên bản mới nhất từ Private GitHub và reload extension trên toàn bộ profile đang chạy"
        )
        self.pull_reload_btn.clicked.connect(self.pull_github_and_reload_all)
        tb_layout.addWidget(self.pull_reload_btn)

        tb_layout.addStretch()

        self.layout_btn = QPushButton()
        self.layout_btn.setIcon(get_icon("landscape", size=15))
        self.layout_btn.setIconSize(QSize(15, 15))
        self.layout_btn.setProperty("iconOnly", "true")
        self.layout_btn.setFixedSize(32, 32)
        self.layout_btn.clicked.connect(self.toggle_orientation)
        tb_layout.addWidget(self.layout_btn)

        self.menu_btn = QPushButton()
        self.menu_btn.setIcon(get_icon("more", size=15))
        self.menu_btn.setIconSize(QSize(15, 15))
        self.menu_btn.setProperty("iconOnly", "true")
        self.menu_btn.setFixedSize(32, 32)
        self.menu_btn.setToolTip("Thêm chức năng (Reload All, Mở/Đóng tất cả, Log, Cài đặt)")
        self.menu_btn.clicked.connect(self._open_main_menu)
        tb_layout.addWidget(self.menu_btn)

        main_layout.addWidget(self.top_bar)

        # --- Full-width Workspace + Collapsible Log (hidden by default) ---
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(4, 4, 4, 4)
        body_layout.setSpacing(4)

        self.vertical_splitter = QSplitter(Qt.Orientation.Vertical)

        self.tab_widget = QTabWidget()
        self.tab_widget.setTabsClosable(False)
        self.tab_widget.setMovable(True)
        self.tab_widget.setUsesScrollButtons(True)
        self.tab_widget.setIconSize(QSize(14, 14))
        self.tab_widget.currentChanged.connect(self._on_active_tab_changed)

        self.dashboard_tab = DashboardTab(embedder_available=self._embedder.is_available())
        self.tab_widget.addTab(self.dashboard_tab, get_icon("home", size=14), "Tổng quan")

        # Bottom collapsible Activity Log drawer (HIDDEN by default to maximize portrait height)
        self.log_drawer = QWidget()
        log_layout = QVBoxLayout(self.log_drawer)
        log_layout.setContentsMargins(2, 2, 2, 2)
        log_layout.setSpacing(4)

        log_header = QHBoxLayout()
        log_title = QLabel("Nhật ký hoạt động")
        log_title.setStyleSheet("font-weight: 600; font-size: 12px; color: #94A3B8;")
        clear_log_btn = QPushButton("Xóa log")
        clear_log_btn.setProperty("variant", "ghost")
        clear_log_btn.setFixedHeight(24)
        hide_log_btn = QPushButton()
        hide_log_btn.setIcon(get_icon("close", color="#94A3B8", size=12))
        hide_log_btn.setIconSize(QSize(12, 12))
        hide_log_btn.setProperty("iconOnly", "true")
        hide_log_btn.setProperty("variant", "ghost")
        hide_log_btn.setFixedSize(24, 24)
        hide_log_btn.setToolTip("Ẩn Nhật ký")
        hide_log_btn.clicked.connect(lambda: self._set_log_visible(False))
        log_header.addWidget(log_title)
        log_header.addStretch()
        log_header.addWidget(clear_log_btn)
        log_header.addWidget(hide_log_btn)
        log_layout.addLayout(log_header)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        self.log_view.setStyleSheet(
            "font-family: 'Consolas', 'Ubuntu Mono', monospace; font-size: 12px;"
        )
        clear_log_btn.clicked.connect(self.log_view.clear)
        log_layout.addWidget(self.log_view)
        self.log_drawer.setVisible(False)

        self.vertical_splitter.addWidget(self.tab_widget)
        self.vertical_splitter.addWidget(self.log_drawer)
        self.vertical_splitter.setStretchFactor(0, 1)
        self.vertical_splitter.setStretchFactor(1, 0)
        self.vertical_splitter.setSizes([760, 150])

        body_layout.addWidget(self.vertical_splitter)
        main_layout.addWidget(body, 1)

        # --- Floating Overlay Profile Drawer (hidden by default, overlays web view) ---
        self.sidebar = ProfileSidebar(parent=self)
        self.sidebar.add_profile_clicked.connect(self.open_add_profile_dialog)
        self.sidebar.start_or_focus_profile.connect(self._on_drawer_start_or_focus)
        self.sidebar.stop_profile.connect(self.stop_profile)
        self.sidebar.reload_profile_extension.connect(self.reload_single_extension)
        self.sidebar.duplicate_profile.connect(self.duplicate_profile)
        self.sidebar.edit_profile.connect(self.open_edit_profile_dialog)
        self.sidebar.delete_profile.connect(self.delete_profile)

    # --- Floating Overlay Drawer & Main Menu ---

    def toggle_profile_drawer(self) -> None:
        if self.sidebar.isVisible():
            self.sidebar.hide()
            return
        self._show_profile_drawer()

    def _show_profile_drawer(self) -> None:
        anchor = self.top_bar.mapToGlobal(QPoint(6, self.top_bar.height() + 4))
        drawer_w = min(330, max(290, self.width() - 16))
        drawer_h = max(300, self.height() - self.top_bar.height() - 14)
        self.sidebar.show_anchored(anchor, drawer_w, drawer_h)

    def _on_drawer_start_or_focus(self, profile_id: str) -> None:
        self.sidebar.hide()
        self.start_or_focus_profile(profile_id)

    def _open_main_menu(self) -> None:
        menu = QMenu(self)

        act_reload_all = QAction(
            get_icon("refresh", size=14), "Reload All Extensions (không pull)", menu
        )
        act_reload_all.triggered.connect(self.reload_all_extensions)
        menu.addAction(act_reload_all)

        act_start_all = QAction(get_icon("play", size=14), "Mở tất cả Profile", menu)
        act_start_all.triggered.connect(self.start_all_profiles)
        menu.addAction(act_start_all)

        act_stop_all = QAction(get_icon("stop", size=14), "Đóng tất cả Profile", menu)
        act_stop_all.triggered.connect(self.stop_all_profiles)
        menu.addAction(act_stop_all)

        menu.addSeparator()

        act_log = QAction(get_icon("terminal", size=14), "Hiện Nhật ký (Log)", menu)
        act_log.setCheckable(True)
        act_log.setChecked(self._log_visible)
        act_log.toggled.connect(self._set_log_visible)
        menu.addAction(act_log)

        act_settings = QAction(
            get_icon("settings", size=14), "Cài đặt (Chrome && Private GitHub)...", menu
        )
        act_settings.triggered.connect(self.open_settings_dialog)
        menu.addAction(act_settings)

        pos = self.menu_btn.mapToGlobal(
            QPoint(self.menu_btn.width() - menu.sizeHint().width(), self.menu_btn.height() + 2)
        )
        menu.exec(pos)

    def _set_log_visible(self, visible: bool) -> None:
        self._log_visible = bool(visible)
        self.log_drawer.setVisible(self._log_visible)

    # --- Logging & Worker helpers ---

    def _threadsafe_log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._pending_logs.append(f"[{ts}] {message}")

    def append_log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{ts}] {message}")

    def _run_worker(self, fn, on_ok=None, on_err=None, *args, **kwargs) -> FunctionWorker:
        worker = FunctionWorker(fn, *args, **kwargs)
        self._workers.add(worker)

        def _cleanup() -> None:
            self._workers.discard(worker)
            worker.deleteLater()

        if on_ok:
            worker.finished_ok.connect(on_ok)
        if on_err:
            worker.failed.connect(on_err)
        else:
            worker.failed.connect(lambda err: self.append_log(f"[Lỗi] {err}"))
        worker.finished.connect(_cleanup)
        worker.start()
        return worker

    def _make_tab_close_button(self, profile_id: str) -> QWidget:
        """Create a crisp, vertically centered 20x20 SVG X button with clean right padding."""
        holder = QWidget()
        holder.setStyleSheet("background-color: transparent;")
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(6, 0, 4, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn = QPushButton()
        btn.setIcon(get_icon("close", color="#CBD5E1", size=12))
        btn.setIconSize(QSize(12, 12))
        btn.setFixedSize(20, 20)
        btn.setProperty("tabClose", "true")
        btn.setToolTip("Đóng profile này")
        btn.clicked.connect(lambda _checked=False, pid=profile_id: self.stop_profile(pid))
        lay.addWidget(btn)
        return holder

    # --- UI Refresh ---

    def _find_profile(self, profile_id: str) -> ProfileConfig | None:
        for p in self._config.profiles:
            if p.id == profile_id:
                return p
        return None

    def _refresh_all_ui(self) -> None:
        statuses = {
            p.id: self._browser_manager.get_state(p.id).status for p in self._config.profiles
        }
        self.sidebar.refresh(self._config.profiles, statuses)

        running_count = len(self._browser_manager.list_running_ids())
        self.profiles_btn.setText(f"Profiles ({len(self._config.profiles)}/{MAX_PROFILES})")

        ext_info = GitHubExtensionSync.inspect_extension(self._config.extension)
        self.dashboard_tab.update_summary(self._config, running_count, ext_info)

    def _on_tick(self) -> None:
        if self._pending_logs:
            batch = self._pending_logs[:]
            self._pending_logs.clear()
            for line in batch:
                self.log_view.appendPlainText(line)

        exited = self._browser_manager.poll_exited_profiles()
        for profile_id in exited:
            prof = self._find_profile(profile_id)
            name = prof.name if prof else profile_id
            self.append_log(f"[{name}] Cửa sổ Chrome đã đóng.")
            self._remove_browser_tab(profile_id)

        if exited:
            self._refresh_all_ui()

        for profile_id, tab in self._tabs_by_profile.items():
            tab.update_proxy_stats(self._proxy_manager.get_stats(profile_id))

    # --- Profile CRUD ---

    def open_add_profile_dialog(self) -> None:
        was_open = self.sidebar.isVisible()
        self.sidebar.hide()
        if len(self._config.profiles) >= MAX_PROFILES:
            QMessageBox.information(
                self,
                "Đã đạt giới hạn",
                f"Chương trình hỗ trợ tối đa {MAX_PROFILES} profile.",
            )
            return
        next_num = len(self._config.profiles) + 1
        color = PROFILE_COLORS[(next_num - 1) % len(PROFILE_COLORS)]
        dlg = ProfileDialog(
            self._proxy_manager,
            default_name=f"Profile {next_num}",
            default_color=color,
            parent=self,
        )
        if dlg.exec():
            try:
                created = self._config_store.add_profile(self._config, dlg.get_profile())
                self.append_log(
                    f"Đã thêm profile '{created.name}' (Proxy: {created.proxy.display_summary()})."
                )
                self._refresh_all_ui()
                if was_open:
                    self._show_profile_drawer()
                    self.sidebar.scroll_to_bottom()
            except MaxProfilesReachedError as exc:
                QMessageBox.warning(self, "Giới hạn Profile", str(exc))
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể lưu profile mới: {exc}")
                QMessageBox.critical(
                    self, "Lỗi lưu Profile", f"Không thể lưu profile vào config.json:\n{exc}"
                )

    def duplicate_profile(self, profile_id: str) -> None:
        """Clone an existing profile (new unique ID + copied URL/Proxy/Flags) and open editor."""
        was_open = self.sidebar.isVisible()
        self.sidebar.hide()
        if len(self._config.profiles) >= MAX_PROFILES:
            QMessageBox.information(
                self,
                "Đã đạt giới hạn",
                f"Chương trình hỗ trợ tối đa {MAX_PROFILES} profile.",
            )
            return
        orig = self._find_profile(profile_id)
        if orig is None:
            return

        next_color = PROFILE_COLORS[len(self._config.profiles) % len(PROFILE_COLORS)]
        cloned = copy.deepcopy(orig)
        cloned.id = uuid.uuid4().hex[:10]
        cloned.name = f"{orig.name} (Copy)"
        cloned.color_tag = next_color

        dlg = ProfileDialog(
            self._proxy_manager,
            profile=cloned,
            dialog_title=f"Sao chép Profile từ: {orig.name}",
            parent=self,
        )
        if dlg.exec():
            try:
                created = self._config_store.add_profile(self._config, dlg.get_profile())
                self.append_log(
                    f"Đã sao chép '{orig.name}' -> '{created.name}' "
                    f"(Proxy: {created.proxy.display_summary()})."
                )
                self._refresh_all_ui()
                if was_open:
                    self._show_profile_drawer()
                    self.sidebar.scroll_to_bottom()
            except MaxProfilesReachedError as exc:
                QMessageBox.warning(self, "Giới hạn Profile", str(exc))
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể sao chép profile: {exc}")
                QMessageBox.critical(
                    self, "Lỗi sao chép Profile", f"Không thể lưu profile sao chép:\n{exc}"
                )

    def open_edit_profile_dialog(self, profile_id: str) -> None:
        was_open = self.sidebar.isVisible()
        self.sidebar.hide()
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        dlg = ProfileDialog(self._proxy_manager, profile=prof, parent=self)
        if dlg.exec():
            try:
                updated = dlg.get_profile()
                self._config_store.update_profile(self._config, updated)
                self._browser_manager.hot_update_proxy(updated)
                tab = self._tabs_by_profile.get(updated.id)
                if tab is not None:
                    tab.update_profile_info(updated)
                    idx = self.tab_widget.indexOf(tab)
                    if idx >= 0:
                        self.tab_widget.setTabText(idx, self._tab_title_for(updated))
                        self.tab_widget.setTabIcon(idx, get_dot_icon(updated.color_tag))
                self.append_log(
                    f"Đã cập nhật profile '{updated.name}' (Proxy: {updated.proxy.display_summary()})."
                )
                self._refresh_all_ui()
                if was_open:
                    self._show_profile_drawer()
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể cập nhật profile: {exc}")
                QMessageBox.critical(self, "Lỗi cập nhật Profile", str(exc))

    def delete_profile(self, profile_id: str) -> None:
        was_open = self.sidebar.isVisible()
        self.sidebar.hide()
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        if self._browser_manager.is_running(profile_id):
            QMessageBox.warning(
                self, "Profile đang chạy", "Vui lòng đóng profile này trước khi xóa."
            )
            return
        reply = QMessageBox.question(
            self,
            "Xác nhận xóa Profile",
            f"Bạn có chắc muốn xóa profile '{prof.name}' khỏi danh sách?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                self._config_store.delete_profile(self._config, profile_id)
                self.append_log(f"Đã xóa profile '{prof.name}'.")
                self._refresh_all_ui()
                if was_open:
                    self._show_profile_drawer()
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể xóa profile: {exc}")
                QMessageBox.critical(self, "Lỗi xóa Profile", str(exc))

    # --- Settings ---

    def open_settings_dialog(self) -> None:
        self.sidebar.hide()
        dlg = SettingsDialog(self._config, self._config_store.data_dir, parent=self)
        if dlg.exec():
            try:
                new_cfg = dlg.get_config()
                self._config.chrome_binary_path = new_cfg.chrome_binary_path
                self._config.extension_load_mode = new_cfg.extension_load_mode
                self._config.embed_browsers = new_cfg.embed_browsers
                self._config.extension = new_cfg.extension
                self._config_store.save(self._config)
                self.append_log("Đã lưu cấu hình Chrome & Private GitHub Extension.")
                self._refresh_all_ui()
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể lưu cài đặt: {exc}")
                QMessageBox.critical(self, "Lỗi lưu Cài đặt", str(exc))

    # --- Browser Lifecycle & Tab Embedding ---

    def _tab_title_for(self, profile: ProfileConfig) -> str:
        return profile.name

    def start_or_focus_profile(self, profile_id: str) -> None:
        if profile_id in self._tabs_by_profile:
            tab = self._tabs_by_profile[profile_id]
            self.tab_widget.setCurrentWidget(tab)
            return

        prof = self._find_profile(profile_id)
        if prof is None:
            return

        tab = EmbeddedBrowserTab(
            prof,
            embedder=self._embedder,
            auto_embed=self._config.embed_browsers,
        )
        tab.reload_page_requested.connect(self.reload_profile_page)
        tab.reload_extension_requested.connect(self.reload_single_extension)
        tab.check_proxy_requested.connect(self.check_profile_proxy)
        tab.edit_proxy_requested.connect(self.open_edit_profile_dialog)
        tab.stop_profile_requested.connect(self.stop_profile)
        tab.log_message.connect(self.append_log)

        self._tabs_by_profile[prof.id] = tab
        idx = self.tab_widget.addTab(
            tab, get_dot_icon(prof.color_tag), self._tab_title_for(prof)
        )
        self.tab_widget.tabBar().setTabButton(
            idx,
            self.tab_widget.tabBar().ButtonPosition.RightSide,
            self._make_tab_close_button(prof.id),
        )
        self.tab_widget.setCurrentIndex(idx)

        def _on_started(state: ProfileRuntimeState) -> None:
            tab_ref = self._tabs_by_profile.get(prof.id)
            if tab_ref is not None:
                tab_ref.attach_process(state.pid, state.wm_class)
            self._refresh_all_ui()

        def _on_start_err(err: str) -> None:
            self.append_log(f"[Lỗi] [{prof.name}] Không thể mở Chrome: {err}")
            self._remove_browser_tab(prof.id)
            self._refresh_all_ui()
            QMessageBox.critical(self, f"Lỗi mở {prof.name}", err)

        self._run_worker(
            self._browser_manager.start_profile,
            on_ok=_on_started,
            on_err=_on_start_err,
            app_config=self._config,
            profile=prof,
        )
        self._refresh_all_ui()

    def start_all_profiles(self) -> None:
        self.sidebar.hide()
        for prof in self._config.profiles:
            if not self._browser_manager.is_running(prof.id) and prof.id not in self._tabs_by_profile:
                self.start_or_focus_profile(prof.id)

    def stop_profile(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        name = prof.name if prof else profile_id
        self._remove_browser_tab(profile_id)

        def _done(_res=None) -> None:
            self.append_log(f"[{name}] Đã dừng profile và giải phóng proxy bridge.")
            self._refresh_all_ui()

        self._run_worker(self._browser_manager.stop_profile, on_ok=_done, profile_id=profile_id)

    def stop_all_profiles(self) -> None:
        self.sidebar.hide()
        for pid in list(self._tabs_by_profile.keys()):
            self._remove_browser_tab(pid)

        def _done(_res=None) -> None:
            self.append_log("Đã dừng tất cả các profile Chrome đang chạy.")
            self._refresh_all_ui()

        self._run_worker(self._browser_manager.stop_all, on_ok=_done)

    def _remove_browser_tab(self, profile_id: str) -> None:
        tab = self._tabs_by_profile.pop(profile_id, None)
        if tab is not None:
            tab.cleanup()
            idx = self.tab_widget.indexOf(tab)
            if idx >= 0:
                self.tab_widget.removeTab(idx)
            tab.deleteLater()

    def _on_active_tab_changed(self, index: int) -> None:
        active_widget = self.tab_widget.widget(index)
        for tab in self._tabs_by_profile.values():
            tab.set_tab_active(tab is active_widget)

    # --- Page Reload, Extension Reload & GitHub Pull ---

    def reload_profile_page(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        self._run_worker(self._browser_manager.reload_page, profile=prof)

    def reload_single_extension(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        self.append_log(f"[{prof.name}] Đang reload extension...")

        def _done(res: tuple[bool, str]) -> None:
            ok, msg = res
            if not ok:
                QMessageBox.warning(self, f"Reload Extension — {prof.name}", msg)
            self._refresh_all_ui()

        self._run_worker(
            self._browser_manager.reload_extension,
            on_ok=_done,
            app_config=self._config,
            profile=prof,
        )

    def reload_all_extensions(self) -> None:
        running = self._browser_manager.list_running_ids()
        if not running:
            self.append_log("Không có profile nào đang chạy để reload extension.")
            return
        self.append_log(f"Đang reload extension cho {len(running)} profile đang chạy...")

        def _done(results: dict[str, tuple[bool, str]]) -> None:
            ok_cnt = sum(1 for ok, _ in results.values() if ok)
            self.append_log(
                f"Hoàn tất reload extension: {ok_cnt}/{len(results)} profile thành công."
            )
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self.append_log(f"[Lỗi] Reload All thất bại: {err}")

        self._run_worker(
            self._browser_manager.reload_all_extensions,
            on_ok=_done,
            on_err=_err,
            app_config=self._config,
        )

    def pull_github_and_reload_all(self) -> None:
        if not self._config.extension.github_repo_url.strip():
            QMessageBox.information(
                self,
                "Chưa cấu hình GitHub",
                "Vui lòng vào Cài đặt → Extension & Private GitHub để nhập URL repo và GitHub Token (PAT).",
            )
            self.open_settings_dialog()
            return

        self.pull_reload_btn.setEnabled(False)
        self.append_log("Đang pull phiên bản extension mới nhất từ GitHub...")

        def _task() -> tuple[SyncResult, dict[str, tuple[bool, str]]]:
            sync_res = GitHubExtensionSync.sync(self._config.extension)
            reload_res: dict[str, tuple[bool, str]] = {}
            if sync_res.ok and self._browser_manager.list_running_ids():
                reload_res = self._browser_manager.reload_all_extensions(self._config)
            return sync_res, reload_res

        def _done(payload: tuple[SyncResult, dict[str, tuple[bool, str]]]) -> None:
            self.pull_reload_btn.setEnabled(True)
            sync_res, reload_res = payload
            for line in sync_res.logs:
                self.append_log(f"  [git] {line}")
            if not sync_res.ok:
                self.append_log(f"[Lỗi] Pull GitHub thất bại: {sync_res.error}")
                QMessageBox.warning(self, "Pull GitHub thất bại", sync_res.error)
            else:
                info = sync_res.extension_info
                ver_txt = f"{info.name} v{info.version}" if info else "Extension"
                self.append_log(
                    f"[OK] Pull GitHub thành công: {ver_txt} ({sync_res.new_commit})."
                )
                if reload_res:
                    ok_cnt = sum(1 for ok, _ in reload_res.values() if ok)
                    self.append_log(
                        f"Đã tự động reload extension cho {ok_cnt}/{len(reload_res)} profile đang chạy."
                    )
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self.pull_reload_btn.setEnabled(True)
            self.append_log(f"[Lỗi] Pull & Reload thất bại: {err}")

        self._run_worker(_task, on_ok=_done, on_err=_err)

    def check_profile_proxy(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        self.append_log(f"[{prof.name}] Đang kiểm tra IP đầu ra ({prof.proxy.display_summary()})...")

        def _done(res: ProxyTestResult) -> None:
            if res.ok:
                loc = f" ({res.country})" if res.country else ""
                isp = f" · {res.isp}" if res.isp else ""
                msg = f"[{prof.name}] IP đầu ra: {res.ip}{loc}{isp} — {res.latency_ms} ms"
                self.append_log(f"[OK] {msg}")
                QMessageBox.information(self, f"Check IP — {prof.name}", msg)
            else:
                msg = f"[{prof.name}] Kiểm tra proxy thất bại: {res.error}"
                self.append_log(f"[Lỗi] {msg}")
                QMessageBox.warning(self, f"Check IP — {prof.name}", msg)

        self._run_worker(self._proxy_manager.test_proxy, on_ok=_done, proxy=prof.proxy)

    # --- Shutdown ---

    def closeEvent(self, event: QCloseEvent) -> None:
        self._tick_timer.stop()
        self.sidebar.hide()
        for pid in list(self._tabs_by_profile.keys()):
            self._remove_browser_tab(pid)
        self._browser_manager.stop_all()
        self._proxy_manager.shutdown()
        super().closeEvent(event)
