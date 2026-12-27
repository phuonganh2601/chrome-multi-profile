"""Frameless MainWindow with 42px unified title/tab bar, Portrait 480px default, and Landscape 3-pane mode."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QKeySequence,
    QMouseEvent,
    QShortcut,
)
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
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.embedder import create_window_embedder
from cmp_app.browser.process_manager import (
    BrowserProcessManager,
    ProfileRuntimeState,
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
from cmp_app.ui.settings_dialog import SettingsDialog
from cmp_app.ui.workers import FunctionWorker

_RESIZE_MARGIN = 5
PORTRAIT_DEFAULT_WIDTH = 480
LANDSCAPE_MAX_PANES = 3
LANDSCAPE_MAX_PANE_WIDTH = 480


def _format_web_tab_title(web_title: str, fallback_name: str, max_len: int = 18) -> str:
    """Format a live page title concisely for tabs."""
    cleaned = (web_title or "").strip()
    if not cleaned or cleaned.lower() in ("about:blank", "untitled", "new tab"):
        cleaned = fallback_name
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


class _DragStripWidget(QWidget):
    """Draggable area inside the unified 42px tab bar that moves/maximizes the frameless window."""

    drag_requested = Signal(QPoint)
    double_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(20)
        self.setStyleSheet("background-color: transparent;")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _UnifiedTabBar(QTabBar):
    """Comfortable tab bar supporting empty-space window drag, double-click max, and right-click menus."""

    empty_drag_requested = Signal(QPoint)
    empty_double_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setMovable(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setIconSize(QSize(14, 14))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.tabAt(event.position().toPoint()) == -1:
            self.empty_drag_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.tabAt(event.position().toPoint()) == -1:
            self.empty_double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class MainWindow(QMainWindow):
    """Frameless desktop window: 42px unified bar, Portrait 480px default, Landscape up to 3x480px panes."""

    def __init__(self, config_store: ConfigStore | None = None) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        app_icon = get_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setMinimumSize(360, 480)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        self._config_store = config_store or ConfigStore()
        self._config: AppConfig = self._config_store.load()
        self._proxy_manager = ProxyBridgeManager()
        self._embedder = create_window_embedder()
        self._browser_manager = BrowserProcessManager(
            self._config_store, self._proxy_manager, log_cb=self._threadsafe_log
        )

        self._tabs_by_profile: dict[str, EmbeddedBrowserTab] = {}
        self._tab_page_titles: dict[str, str] = {}
        self._mru_order: list[str] = []
        self._landscape_visible_ids: list[str] = []
        self._workers: set[FunctionWorker] = set()
        self._pending_logs: list[str] = []
        self._is_portrait: bool = True
        self._log_visible: bool = False
        self._home_active: bool = True
        self._tick_counter: int = 0
        self._manual_drag_offset: QPoint | None = None

        self._build_ui()
        self._setup_shortcuts()
        self._apply_portrait_geometry()

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(800)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

        self._refresh_all_ui()
        self.append_log(
            f"Ứng dụng Chrome Multi-Profile Manager đã sẵn sàng (chế độ dọc {PORTRAIT_DEFAULT_WIDTH}px tại 0,0)."
        )

    # --- Window Geometry & Frameless Window Controls ---

    def _apply_portrait_geometry(self) -> None:
        """Default startup layout: 480px portrait window pinned at (0, 0), freely resizable."""
        if self.isMaximized():
            self.showNormal()
        self._is_portrait = True
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(PORTRAIT_DEFAULT_WIDTH, max(360, avail.width()))
            target_h = max(620, avail.height())
            self.resize(target_w, target_h)
            self.move(0, 0)
        else:
            self.resize(PORTRAIT_DEFAULT_WIDTH, 920)
            self.move(0, 0)
        self._sync_window_chrome_state()
        self._sync_browser_stage_layout(focus_profile_id=self._current_profile_id())

    def _apply_landscape_geometry(self) -> None:
        """Landscape mode: up to 3 parallel panes side-by-side (each <= 480px, fits 1920x1080)."""
        if self.isMaximized():
            self.showNormal()
        self._is_portrait = False
        screen = QApplication.primaryScreen()
        ideal_w = LANDSCAPE_MAX_PANES * LANDSCAPE_MAX_PANE_WIDTH + 16
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(ideal_w, avail.width())
            target_h = min(920, avail.height())
            self.resize(target_w, target_h)
        else:
            self.resize(ideal_w, 900)
        self._sync_window_chrome_state()
        self._sync_browser_stage_layout(focus_profile_id=self._current_profile_id())

    def toggle_orientation(self) -> None:
        if self._is_portrait:
            self._apply_landscape_geometry()
        else:
            self._apply_portrait_geometry()

    def toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._sync_window_chrome_state()

    def _sync_window_chrome_state(self) -> None:
        maximized = self.isMaximized()
        self._root_frame.setProperty("maximized", "true" if maximized else "false")
        self._root_frame.style().unpolish(self._root_frame)
        self._root_frame.style().polish(self._root_frame)
        if maximized:
            self._root_layout.setContentsMargins(0, 0, 0, 0)
            self.max_btn.setIcon(get_icon("win_restore", color="#CBD5E1", size=15))
            self.max_btn.setToolTip("Khôi phục kích thước cửa sổ")
        else:
            self._root_layout.setContentsMargins(3, 0, 3, 3)
            self.max_btn.setIcon(get_icon("win_max", color="#CBD5E1", size=15))
            self.max_btn.setToolTip("Phóng to cửa sổ")
        self.dashboard_tab.set_orientation_state(self._is_portrait)

    def _start_window_drag(self, global_pos: QPoint) -> None:
        if self.isMaximized():
            self.showNormal()
            self._sync_window_chrome_state()
        handle = self.windowHandle()
        if handle is not None and handle.startSystemMove():
            self._manual_drag_offset = None
            return
        self._manual_drag_offset = global_pos - self.frameGeometry().topLeft()

    def _hit_test_edges(self, local_pos: QPoint) -> Qt.Edge:
        if self.isMaximized():
            return Qt.Edge(0)
        edges = Qt.Edge(0)
        x, y = local_pos.x(), local_pos.y()
        w, h = self.width(), self.height()
        if x <= _RESIZE_MARGIN:
            edges |= Qt.Edge.LeftEdge
        elif x >= w - _RESIZE_MARGIN:
            edges |= Qt.Edge.RightEdge
        if y <= 3:
            edges |= Qt.Edge.TopEdge
        elif y >= h - _RESIZE_MARGIN:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _update_resize_cursor(self, local_pos: QPoint) -> None:
        edges = self._hit_test_edges(local_pos)
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.Type.HoverMove:
            self._update_resize_cursor(ev.position().toPoint())  # type: ignore[attr-defined]
        elif ev.type() == QEvent.Type.WindowStateChange:
            QTimer.singleShot(0, self._sync_window_chrome_state)
        return super().event(ev)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            edges = self._hit_test_edges(event.position().toPoint())
            if edges != Qt.Edge(0):
                handle = self.windowHandle()
                if handle is not None and handle.startSystemResize(edges):
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._manual_drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._manual_drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._manual_drag_offset = None
        super().mouseReleaseEvent(event)

    # --- UI Construction ---

    def _build_ui(self) -> None:
        self._root_frame = QWidget()
        self._root_frame.setObjectName("FramelessRoot")
        self._root_frame.setProperty("maximized", "false")
        self.setCentralWidget(self._root_frame)

        self._root_layout = QVBoxLayout(self._root_frame)
        self._root_layout.setContentsMargins(3, 0, 3, 3)
        self._root_layout.setSpacing(0)

        # --- Comfortable Unified 42px Title + Pinned Home + Tab Bar ---
        self.title_tab_bar = QFrame()
        self.title_tab_bar.setFixedHeight(42)
        self.title_tab_bar.setStyleSheet(
            "QFrame { background-color: #1E293B; border-bottom: 1px solid #334155; }"
        )
        bar_lay = QHBoxLayout(self.title_tab_bar)
        bar_lay.setContentsMargins(4, 0, 0, 0)
        bar_lay.setSpacing(0)

        # Pinned Home button (always visible at top-left even with 10 open profile tabs)
        self.home_btn = QPushButton()
        self.home_btn.setObjectName("PinnedHomeBtn")
        self.home_btn.setIcon(get_icon("home", color="#F8FAFC", size=17))
        self.home_btn.setIconSize(QSize(17, 17))
        self.home_btn.setFixedSize(42, 41)
        self.home_btn.setProperty("active", "true")
        self.home_btn.setToolTip("Tổng quan & Quản lý Profile (Alt+Home)")
        self.home_btn.clicked.connect(self.show_dashboard)
        bar_lay.addWidget(self.home_btn)

        self.tab_bar = _UnifiedTabBar()
        self.tab_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.tab_bar.setFixedHeight(41)
        self.tab_bar.setProperty("homeActive", "true")
        self.tab_bar.currentChanged.connect(self._on_active_tab_changed)
        self.tab_bar.tabBarClicked.connect(self._on_profile_tab_clicked)
        self.tab_bar.empty_drag_requested.connect(self._start_window_drag)
        self.tab_bar.empty_double_clicked.connect(self.toggle_maximize)
        self.tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tab_bar.customContextMenuRequested.connect(self._on_tab_bar_context_menu)
        bar_lay.addWidget(self.tab_bar, 1)

        # Always-available drag grip right before ─ □ × (works even when 10 tabs fill the bar)
        self._drag_strip = _DragStripWidget()
        self._drag_strip.setFixedSize(20, 41)
        self._drag_strip.setToolTip("Kéo để di chuyển cửa sổ (nhấp đúp để phóng to)")
        self._drag_strip.drag_requested.connect(self._start_window_drag)
        self._drag_strip.double_clicked.connect(self.toggle_maximize)
        bar_lay.addWidget(self._drag_strip, 0)

        # Windows-11-proportioned horizontal window controls (46x41px each, clean landscape hover)
        self.min_btn = QPushButton()
        self.min_btn.setIcon(get_icon("win_min", color="#CBD5E1", size=15))
        self.min_btn.setIconSize(QSize(15, 15))
        self.min_btn.setProperty("winCtrl", "true")
        self.min_btn.setFixedSize(46, 41)
        self.min_btn.setToolTip("Thu nhỏ xuống thanh tác vụ")
        self.min_btn.clicked.connect(self.showMinimized)
        bar_lay.addWidget(self.min_btn)

        self.max_btn = QPushButton()
        self.max_btn.setIcon(get_icon("win_max", color="#CBD5E1", size=15))
        self.max_btn.setIconSize(QSize(15, 15))
        self.max_btn.setProperty("winCtrl", "true")
        self.max_btn.setFixedSize(46, 41)
        self.max_btn.setToolTip("Phóng to cửa sổ")
        self.max_btn.clicked.connect(self.toggle_maximize)
        bar_lay.addWidget(self.max_btn)

        self.close_btn = QPushButton()
        self.close_btn.setIcon(get_icon("close", color="#E2E8F0", size=15))
        self.close_btn.setIconSize(QSize(15, 15))
        self.close_btn.setProperty("winCtrl", "close")
        self.close_btn.setFixedSize(46, 41)
        self.close_btn.setToolTip("Đóng chương trình")
        self.close_btn.clicked.connect(self.close)
        bar_lay.addWidget(self.close_btn)

        self._root_layout.addWidget(self.title_tab_bar)

        # --- Full-height Workspace Stack (Page 0: Dashboard, Page 1: Multi-pane Browser Stage) ---
        self.vertical_splitter = QSplitter(Qt.Orientation.Vertical)

        self.page_stack = QStackedWidget()
        self.page_stack.setContentsMargins(0, 0, 0, 0)

        self.dashboard_tab = DashboardTab(embedder_available=self._embedder.is_available())
        self.dashboard_tab.pull_reload_clicked.connect(self.pull_github_and_reload_all)
        self.dashboard_tab.reload_all_clicked.connect(self.reload_all_extensions)
        self.dashboard_tab.settings_clicked.connect(self.open_settings_dialog)
        self.dashboard_tab.start_all_clicked.connect(self.start_all_profiles)
        self.dashboard_tab.stop_all_clicked.connect(self.stop_all_profiles)
        self.dashboard_tab.toggle_orientation_clicked.connect(self.toggle_orientation)
        self.dashboard_tab.toggle_log_clicked.connect(self._set_log_visible)
        self.dashboard_tab.add_profile_clicked.connect(self.open_add_profile_dialog)
        self.dashboard_tab.start_or_focus_profile.connect(self.start_or_focus_profile)
        self.dashboard_tab.stop_profile.connect(self.stop_profile)
        self.dashboard_tab.reload_profile_extension.connect(self.reload_single_extension)
        self.dashboard_tab.duplicate_profile.connect(self.duplicate_profile)
        self.dashboard_tab.edit_profile.connect(self.open_edit_profile_dialog)
        self.dashboard_tab.delete_profile.connect(self.delete_profile)

        # Permanent stage hosting all EmbeddedBrowserTab instances without ever reparenting HWNDs
        self.browser_stage = QWidget()
        self.browser_stage.setStyleSheet("background-color: #334155;")
        self.browser_stage_layout = QHBoxLayout(self.browser_stage)
        self.browser_stage_layout.setContentsMargins(0, 0, 0, 0)
        self.browser_stage_layout.setSpacing(0)

        # Trailing spacer used ONLY in Landscape mode so 1-2 panes stay <= 480px wide
        self._stage_spacer = QWidget()
        self._stage_spacer.setStyleSheet("background-color: #0B1120;")
        self._stage_spacer.setMinimumWidth(0)
        self._stage_spacer.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._stage_spacer.setVisible(False)
        self.browser_stage_layout.addWidget(self._stage_spacer, 0)

        self.page_stack.addWidget(self.dashboard_tab)
        self.page_stack.addWidget(self.browser_stage)

        # Collapsible Activity Log drawer (hidden by default)
        self.log_drawer = QWidget()
        log_layout = QVBoxLayout(self.log_drawer)
        log_layout.setContentsMargins(4, 4, 4, 4)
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

        self.vertical_splitter.addWidget(self.page_stack)
        self.vertical_splitter.addWidget(self.log_drawer)
        self.vertical_splitter.setStretchFactor(0, 1)
        self.vertical_splitter.setStretchFactor(1, 0)
        self.vertical_splitter.setSizes([820, 150])

        self._root_layout.addWidget(self.vertical_splitter, 1)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("F5"), self, activated=self._reload_current_tab_page)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self._reload_current_tab_page)
        QShortcut(QKeySequence("Ctrl+W"), self, activated=self._close_current_profile_tab)
        QShortcut(QKeySequence("Alt+Home"), self, activated=self.show_dashboard)

    # --- Portrait / Landscape Multi-Pane Layout Engine ---

    def _set_home_active_visual(self, active: bool) -> None:
        self._home_active = active
        self.home_btn.setProperty("active", "true" if active else "false")
        self.home_btn.style().unpolish(self.home_btn)
        self.home_btn.style().polish(self.home_btn)
        self.tab_bar.setProperty("homeActive", "true" if active else "false")
        self.tab_bar.style().unpolish(self.tab_bar)
        self.tab_bar.style().polish(self.tab_bar)

    def _promote_profile_visibility(self, profile_id: str) -> None:
        """Record MRU focus and assign a slot in Landscape's 3-pane parallel view."""
        if profile_id not in self._tabs_by_profile:
            return
        if profile_id in self._mru_order:
            self._mru_order.remove(profile_id)
        self._mru_order.insert(0, profile_id)

        # Prune closed profiles first
        self._landscape_visible_ids = [
            pid for pid in self._landscape_visible_ids if pid in self._tabs_by_profile
        ]
        if profile_id in self._landscape_visible_ids:
            return
        if len(self._landscape_visible_ids) < LANDSCAPE_MAX_PANES:
            self._landscape_visible_ids.append(profile_id)
        else:
            # Replace the least-recently-used visible slot in-place so other panes stay steady
            def _mru_rank(pid: str) -> int:
                return self._mru_order.index(pid) if pid in self._mru_order else 9999

            lru_idx = max(
                range(len(self._landscape_visible_ids)),
                key=lambda i: _mru_rank(self._landscape_visible_ids[i]),
            )
            self._landscape_visible_ids[lru_idx] = profile_id

    def visible_profile_ids(self) -> list[str]:
        """Return the ordered list of profile IDs currently displayed in the browser stage."""
        if self._home_active or not self._tabs_by_profile:
            return []
        active_pid = self._current_profile_id()
        if self._is_portrait:
            return [active_pid] if active_pid in self._tabs_by_profile else []

        # Landscape mode: keep up to 3 open profiles simultaneously visible
        vis = [pid for pid in self._landscape_visible_ids if pid in self._tabs_by_profile]
        if active_pid and active_pid in self._tabs_by_profile and active_pid not in vis:
            if len(vis) < LANDSCAPE_MAX_PANES:
                vis.append(active_pid)
            else:
                vis[-1] = active_pid
        for pid in self._mru_order:
            if len(vis) >= LANDSCAPE_MAX_PANES:
                break
            if pid in self._tabs_by_profile and pid not in vis:
                vis.append(pid)
        for pid in self._tabs_by_profile:
            if len(vis) >= LANDSCAPE_MAX_PANES:
                break
            if pid not in vis:
                vis.append(pid)
        self._landscape_visible_ids = vis[:LANDSCAPE_MAX_PANES]
        return list(self._landscape_visible_ids)

    def _sync_browser_stage_layout(self, focus_profile_id: str = "") -> None:
        """Synchronize visible panes, <=480px Landscape caps, Chrome visibility, and tab accents."""
        if self._home_active or not self._tabs_by_profile:
            self.page_stack.setCurrentWidget(self.dashboard_tab)
            for tab in self._tabs_by_profile.values():
                tab.setVisible(False)
                tab.set_tab_active(False)
            self._refresh_tab_parallel_highlights(set(), "")
            return

        vis_list = self.visible_profile_ids()
        vis_set = set(vis_list)
        if not vis_set:
            self.show_dashboard()
            return

        self.page_stack.setCurrentWidget(self.browser_stage)
        self.browser_stage_layout.setSpacing(2 if len(vis_set) > 1 else 0)
        # In Portrait mode the active tab fills full window width (user-resizable);
        # in Landscape mode each pane is capped at <= 480px so trailing spacer absorbs extra width.
        self._stage_spacer.setVisible(not self._is_portrait)

        primary_pid = focus_profile_id if focus_profile_id in vis_set else (vis_list[0] if vis_list else "")

        for pid, tab in self._tabs_by_profile.items():
            if pid in vis_set:
                if self._is_portrait:
                    tab.setMinimumWidth(0)
                    tab.setMaximumWidth(16777215)
                else:
                    tab.setMinimumWidth(260)
                    tab.setMaximumWidth(LANDSCAPE_MAX_PANE_WIDTH)
                tab.setVisible(True)
                tab.set_tab_active(True, focus=(pid == primary_pid))
            else:
                tab.setVisible(False)
                tab.set_tab_active(False)

        self._refresh_tab_parallel_highlights(vis_set, primary_pid)

    def _refresh_tab_parallel_highlights(self, visible_set: set[str], primary_pid: str) -> None:
        """Highlight secondary simultaneously-visible tabs in Landscape mode so users see active panes."""
        for i in range(self.tab_bar.count()):
            pid = str(self.tab_bar.tabData(i) or "")
            if self._home_active:
                self.tab_bar.setTabTextColor(i, QColor("#94A3B8"))
            elif pid == primary_pid:
                self.tab_bar.setTabTextColor(i, QColor("#F8FAFC"))
            elif pid in visible_set and not self._is_portrait:
                self.tab_bar.setTabTextColor(i, QColor("#93C5FD"))
            else:
                self.tab_bar.setTabTextColor(i, QColor("#94A3B8"))

    def show_dashboard(self) -> None:
        """Switch to the pinned Home (Tổng quan) view and hide embedded Chrome windows."""
        self._set_home_active_visual(True)
        self._sync_browser_stage_layout()

    def _current_profile_id(self) -> str:
        if self._home_active:
            return ""
        idx = self.tab_bar.currentIndex()
        if idx < 0:
            return ""
        data = self.tab_bar.tabData(idx)
        return str(data) if data else ""

    def _reload_current_tab_page(self) -> None:
        pid = self._current_profile_id()
        if pid:
            self.reload_profile_page(pid)

    def _close_current_profile_tab(self) -> None:
        pid = self._current_profile_id()
        if pid:
            self.stop_profile(pid)

    def _set_log_visible(self, visible: bool) -> None:
        self._log_visible = bool(visible)
        self.log_drawer.setVisible(self._log_visible)
        self.dashboard_tab.set_log_checked(self._log_visible)

    # --- Per-Tab Right-Click Context Menu ---

    def _on_tab_bar_context_menu(self, local_pos: QPoint) -> None:
        idx = self.tab_bar.tabAt(local_pos)
        if idx < 0:
            return
        profile_id = str(self.tab_bar.tabData(idx) or "")
        if not profile_id:
            return
        prof = self._find_profile(profile_id)
        tab = self._tabs_by_profile.get(profile_id)
        if prof is None or tab is None:
            return

        menu = QMenu(self)

        act_f5 = QAction(get_icon("reload_page", size=14), "Tải lại trang (F5)", menu)
        act_f5.triggered.connect(lambda: self.reload_profile_page(profile_id))
        menu.addAction(act_f5)

        act_ext = QAction(get_icon("refresh", size=14), "Reload Extension (Profile này)", menu)
        act_ext.triggered.connect(lambda: self.reload_single_extension(profile_id))
        menu.addAction(act_ext)

        menu.addSeparator()

        act_ip = QAction(get_icon("globe", size=14), "Kiểm tra IP (Check IP)", menu)
        act_ip.triggered.connect(lambda: self.check_profile_proxy(profile_id))
        menu.addAction(act_ip)

        act_proxy = QAction(get_icon("sliders", size=14), "Sửa / Đổi Proxy nóng...", menu)
        act_proxy.triggered.connect(lambda: self.open_edit_profile_dialog(profile_id))
        menu.addAction(act_proxy)

        if self._embedder.is_available():
            if tab.is_embedded:
                act_dock = QAction(get_icon("detach", size=14), "Tách ra cửa sổ nổi", menu)
                act_dock.triggered.connect(tab.detach)
            else:
                act_dock = QAction(get_icon("dock", size=14), "Gắn cửa sổ vào Tab", menu)
                act_dock.triggered.connect(tab.reattach)
            menu.addAction(act_dock)

        menu.addSeparator()

        info_line = f"{prof.name} · {prof.proxy.display_summary()}"
        if tab.last_stats_text:
            info_line = f"{info_line} ({tab.last_stats_text})"
        act_info = QAction(info_line, menu)
        act_info.setEnabled(False)
        menu.addAction(act_info)

        act_close = QAction(get_icon("close", color="#FCA5A5", size=14), "Đóng tab này", menu)
        act_close.triggered.connect(lambda: self.stop_profile(profile_id))
        menu.addAction(act_close)

        menu.exec(self.tab_bar.mapToGlobal(local_pos))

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
        """Create a crisp, vertically centered 22x22 SVG X button with clean right padding."""
        holder = QWidget()
        holder.setStyleSheet("background-color: transparent;")
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(5, 0, 3, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn = QPushButton()
        btn.setIcon(get_icon("close", color="#CBD5E1", size=12))
        btn.setIconSize(QSize(12, 12))
        btn.setFixedSize(22, 22)
        btn.setProperty("tabClose", "true")
        btn.setToolTip("Đóng profile này")
        btn.clicked.connect(lambda _checked=False, pid=profile_id: self.stop_profile(pid))
        lay.addWidget(btn)
        return holder

    # --- UI Refresh & Live Tab Title Sync ---

    def _find_profile(self, profile_id: str) -> ProfileConfig | None:
        for p in self._config.profiles:
            if p.id == profile_id:
                return p
        return None

    def _tab_index_for_profile(self, profile_id: str) -> int:
        for i in range(self.tab_bar.count()):
            if str(self.tab_bar.tabData(i) or "") == profile_id:
                return i
        return -1

    def _update_profile_tab_header(self, profile_id: str, web_title: str | None = None) -> None:
        idx = self._tab_index_for_profile(profile_id)
        prof = self._find_profile(profile_id)
        tab = self._tabs_by_profile.get(profile_id)
        if idx < 0 or prof is None:
            return
        if web_title is not None and web_title.strip():
            self._tab_page_titles[profile_id] = web_title.strip()
        live_title = self._tab_page_titles.get(profile_id, "")
        label = _format_web_tab_title(live_title, prof.name)
        if self.tab_bar.tabText(idx) != label:
            self.tab_bar.setTabText(idx, label)
        self.tab_bar.setTabIcon(idx, get_dot_icon(prof.color_tag))

        tip_lines = [prof.name]
        if live_title and live_title != prof.name:
            tip_lines.append(live_title)
        tip_lines.append(f"Proxy: {prof.proxy.display_summary()}")
        if tab is not None and tab.last_stats_text:
            tip_lines.append(tab.last_stats_text)
        if not self._is_portrait and profile_id in self._landscape_visible_ids:
            tip_lines.append("Đang hiển thị song song (chế độ ngang)")
        tip_lines.append("(Chuột phải để F5 / Reload Ext / Check IP / Đổi Proxy)")
        self.tab_bar.setTabToolTip(idx, "\n".join(tip_lines))

    def _refresh_all_ui(self) -> None:
        statuses = {
            p.id: self._browser_manager.get_state(p.id).status for p in self._config.profiles
        }
        self.dashboard_tab.refresh_profiles(self._config.profiles, statuses)

        running_count = len(self._browser_manager.list_running_ids())
        ext_info = GitHubExtensionSync.inspect_extension(self._config.extension)
        self.dashboard_tab.update_summary(self._config, running_count, ext_info)

    def _on_tick(self) -> None:
        self._tick_counter += 1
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

        for profile_id, tab in list(self._tabs_by_profile.items()):
            tab.update_proxy_stats(self._proxy_manager.get_stats(profile_id))
            native_title = tab.get_window_title()
            if native_title:
                self._update_profile_tab_header(profile_id, native_title)
            elif self._tick_counter % 4 == 0 and self._browser_manager.is_running(profile_id):
                self._poll_cdp_page_title(profile_id)

    def _poll_cdp_page_title(self, profile_id: str) -> None:
        def _ok(title: str) -> None:
            if title and profile_id in self._tabs_by_profile:
                self._update_profile_tab_header(profile_id, title)

        self._run_worker(
            self._browser_manager.get_page_title,
            on_ok=_ok,
            on_err=lambda _err: None,
            profile_id=profile_id,
        )

    def _calibrate_chrome_top_crop(self, profile_id: str) -> None:
        """Calibrate Chrome App-Mode titlebar crop pixel-perfectly via CDP after embedding."""

        def _measure_once() -> None:
            if profile_id not in self._tabs_by_profile:
                return

            def _apply(inset: int | None) -> None:
                tab_ref = self._tabs_by_profile.get(profile_id)
                if tab_ref is not None and inset is not None and inset >= 0:
                    tab_ref.set_top_crop(inset)

            self._run_worker(
                self._browser_manager.measure_chrome_top_inset,
                on_ok=_apply,
                on_err=lambda _err: None,
                profile_id=profile_id,
            )

        _measure_once()
        QTimer.singleShot(1500, _measure_once)

    # --- Profile CRUD ---

    def open_add_profile_dialog(self) -> None:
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
                self.dashboard_tab.scroll_to_bottom()
            except MaxProfilesReachedError as exc:
                QMessageBox.warning(self, "Giới hạn Profile", str(exc))
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể lưu profile mới: {exc}")
                QMessageBox.critical(
                    self, "Lỗi lưu Profile", f"Không thể lưu profile vào config.json:\n{exc}"
                )

    def duplicate_profile(self, profile_id: str) -> None:
        """Clone an existing profile (new unique ID + copied URL/Proxy/Flags) and open editor."""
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
                self.dashboard_tab.scroll_to_bottom()
            except MaxProfilesReachedError as exc:
                QMessageBox.warning(self, "Giới hạn Profile", str(exc))
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể sao chép profile: {exc}")
                QMessageBox.critical(
                    self, "Lỗi sao chép Profile", f"Không thể lưu profile sao chép:\n{exc}"
                )

    def open_edit_profile_dialog(self, profile_id: str) -> None:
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
                    self._update_profile_tab_header(updated.id)
                self.append_log(
                    f"Đã cập nhật profile '{updated.name}' (Proxy: {updated.proxy.display_summary()})."
                )
                self._refresh_all_ui()
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể cập nhật profile: {exc}")
                QMessageBox.critical(self, "Lỗi cập nhật Profile", str(exc))

    def delete_profile(self, profile_id: str) -> None:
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
            except Exception as exc:
                self.append_log(f"[Lỗi] Không thể xóa profile: {exc}")
                QMessageBox.critical(self, "Lỗi xóa Profile", str(exc))

    # --- Settings ---

    def open_settings_dialog(self) -> None:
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

    def _register_browser_tab(self, prof: ProfileConfig) -> tuple[EmbeddedBrowserTab, int]:
        """Add an EmbeddedBrowserTab to browser_stage and tab_bar (reused by live launch & tests)."""
        tab = EmbeddedBrowserTab(
            prof,
            embedder=self._embedder,
            auto_embed=self._config.embed_browsers,
        )
        tab.embedded_ready.connect(self._calibrate_chrome_top_crop)
        tab.log_message.connect(self.append_log)
        tab.setVisible(False)

        self._tabs_by_profile[prof.id] = tab
        # Insert before trailing _stage_spacer so spacer always stays on the far right
        insert_pos = max(0, self.browser_stage_layout.count() - 1)
        self.browser_stage_layout.insertWidget(insert_pos, tab, 1)

        idx = self.tab_bar.addTab(
            get_dot_icon(prof.color_tag), _format_web_tab_title("", prof.name)
        )
        self.tab_bar.setTabData(idx, prof.id)
        self.tab_bar.setTabButton(
            idx,
            QTabBar.ButtonPosition.RightSide,
            self._make_tab_close_button(prof.id),
        )
        self._update_profile_tab_header(prof.id)
        return tab, idx

    def start_or_focus_profile(self, profile_id: str) -> None:
        existing_idx = self._tab_index_for_profile(profile_id)
        if existing_idx >= 0:
            self.tab_bar.setCurrentIndex(existing_idx)
            self._activate_profile_tab(existing_idx)
            return

        prof = self._find_profile(profile_id)
        if prof is None:
            return

        _tab, idx = self._register_browser_tab(prof)
        self.tab_bar.setCurrentIndex(idx)
        self._activate_profile_tab(idx)

        def _on_started(state: ProfileRuntimeState) -> None:
            tab_ref = self._tabs_by_profile.get(prof.id)
            if tab_ref is not None:
                tab_ref.attach_process(state.pid, state.wm_class)
            self._poll_cdp_page_title(prof.id)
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
        for pid in list(self._tabs_by_profile.keys()):
            self._remove_browser_tab(pid)

        def _done(_res=None) -> None:
            self.append_log("Đã dừng tất cả các profile Chrome đang chạy.")
            self._refresh_all_ui()

        self._run_worker(self._browser_manager.stop_all, on_ok=_done)

    def _remove_browser_tab(self, profile_id: str) -> None:
        self._tab_page_titles.pop(profile_id, None)
        if profile_id in self._mru_order:
            self._mru_order.remove(profile_id)
        if profile_id in self._landscape_visible_ids:
            self._landscape_visible_ids.remove(profile_id)

        idx = self._tab_index_for_profile(profile_id)
        if idx >= 0:
            self.tab_bar.removeTab(idx)
        tab = self._tabs_by_profile.pop(profile_id, None)
        if tab is not None:
            tab.cleanup()
            self.browser_stage_layout.removeWidget(tab)
            tab.deleteLater()

        if self.tab_bar.count() == 0:
            self.show_dashboard()
        elif not self._home_active:
            cur_idx = self.tab_bar.currentIndex()
            if cur_idx >= 0:
                self._activate_profile_tab(cur_idx)
            else:
                self.show_dashboard()

    def _activate_profile_tab(self, index: int) -> None:
        if index < 0 or index >= self.tab_bar.count():
            self.show_dashboard()
            return
        pid = str(self.tab_bar.tabData(index) or "")
        if pid not in self._tabs_by_profile:
            self.show_dashboard()
            return
        self._set_home_active_visual(False)
        self._promote_profile_visibility(pid)
        self._sync_browser_stage_layout(focus_profile_id=pid)

    def _on_profile_tab_clicked(self, index: int) -> None:
        if index >= 0:
            self._activate_profile_tab(index)

    def _on_active_tab_changed(self, index: int) -> None:
        if index < 0 or self.tab_bar.count() == 0:
            self.show_dashboard()
            return
        if not self._home_active:
            self._activate_profile_tab(index)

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

        self.dashboard_tab.pull_reload_btn.setEnabled(False)
        self.append_log("Đang pull phiên bản extension mới nhất từ GitHub...")

        def _task() -> tuple[SyncResult, dict[str, tuple[bool, str]]]:
            sync_res = GitHubExtensionSync.sync(self._config.extension)
            reload_res: dict[str, tuple[bool, str]] = {}
            if sync_res.ok and self._browser_manager.list_running_ids():
                reload_res = self._browser_manager.reload_all_extensions(self._config)
            return sync_res, reload_res

        def _done(payload: tuple[SyncResult, dict[str, tuple[bool, str]]]) -> None:
            self.dashboard_tab.pull_reload_btn.setEnabled(True)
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
            self.dashboard_tab.pull_reload_btn.setEnabled(True)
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
        for pid in list(self._tabs_by_profile.keys()):
            self._remove_browser_tab(pid)
        self._browser_manager.stop_all()
        self._proxy_manager.shutdown()
        super().closeEvent(event)
