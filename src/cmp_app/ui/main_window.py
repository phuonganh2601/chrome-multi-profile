"""Frameless MainWindow: 42px TabBar, Portrait 700px Dropdown switcher, Landscape 1/3-screen horizontal scroll."""

from __future__ import annotations

import copy
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPolygon,
    QResizeEvent,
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
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyleOptionSlider,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.embedder import create_window_embedder
from cmp_app.browser.process_manager import (
    BrowserProcessManager,
    ExitedProfileInfo,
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
from cmp_app.updater import (
    UpdateInfo,
    check_for_update,
    current_build_label,
    download_and_stage_update,
    get_install_dir,
    launch_updater_and_replace,
)

_RESIZE_MARGIN = 6
PORTRAIT_DEFAULT_WIDTH = 700
LANDSCAPE_VISIBLE_PANES = 3
_PANE_DIVIDER_PX = 2
_CRASH_WINDOW_SECONDS = 120.0
_MAX_CRASHES_IN_WINDOW = 5
_RENDERER_HEALTH_CHECK_TICKS = 6
_RENDERER_FAIL_THRESHOLD = 2


class _UpdateDownloadWorker(QThread):
    """Background worker that downloads, verifies SHA-256, and stages a release package."""

    progress_changed = Signal(str, int)
    staged_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, info: UpdateInfo, parent=None) -> None:
        super().__init__(parent)
        self._info = info

    def run(self) -> None:
        try:
            staged_dir = download_and_stage_update(
                self._info,
                progress_cb=lambda msg, pct: self.progress_changed.emit(msg, pct),
            )
            self.staged_ok.emit(staged_dir)
        except Exception as exc:
            self.failed.emit(str(exc))


class _BatchReloadWorker(QThread):
    """Background worker for sequential Reload All / Pull & Reload with UI-thread progress, wake, and focus signals."""

    step_progress = Signal(str)
    wake_profile = Signal(str, bool)
    focus_profile = Signal(str)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        task_fn: Callable[
            [Callable[[str], None], Callable[[str, bool], None], Callable[[str], None]], Any
        ],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._task_fn = task_fn

    def run(self) -> None:
        try:
            res = self._task_fn(
                lambda msg: self.step_progress.emit(msg),
                lambda pid, wake: self.wake_profile.emit(pid, wake),
                lambda pid: self.focus_profile.emit(pid),
            )
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class _LandscapeHScrollBar(QScrollBar):
    """High-contrast 18px horizontal scrollbar with crisp painted ◀ / ▶ step buttons."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        sub_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ScrollBar, opt, QStyle.SubControl.SC_ScrollBarSubLine, self
        )
        add_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ScrollBar, opt, QStyle.SubControl.SC_ScrollBarAddLine, self
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#E2E8F0"))
        for rect, direction in ((sub_rect, -1), (add_rect, 1)):
            if rect.width() < 10 or rect.height() < 10:
                continue
            cx = rect.center().x()
            cy = rect.center().y() + 1
            poly = QPolygon(
                [
                    QPoint(cx + direction * 4, cy),
                    QPoint(cx - direction * 3, cy - 4),
                    QPoint(cx - direction * 3, cy + 4),
                ]
            )
            painter.drawPolygon(poly)
        painter.end()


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
    drag_moved = Signal(QPoint)
    drag_finished = Signal()
    double_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._dragging = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(28)
        self.setStyleSheet("background-color: transparent;")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.drag_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self.drag_moved.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._dragging = False
            self.drag_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.drag_finished.emit()
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _UnifiedTabBar(QTabBar):
    """Comfortable tab bar supporting empty-space window drag, double-click max, and right-click menus."""

    empty_drag_requested = Signal(QPoint)
    empty_drag_moved = Signal(QPoint)
    empty_drag_finished = Signal()
    empty_double_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._empty_dragging = False
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setMovable(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setIconSize(QSize(14, 14))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.tabAt(event.position().toPoint()) == -1:
            self._empty_dragging = True
            self.empty_drag_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._empty_dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self.empty_drag_moved.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._empty_dragging:
            self._empty_dragging = False
            self.empty_drag_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.tabAt(event.position().toPoint()) == -1:
            self._empty_dragging = False
            self.empty_drag_finished.emit()
            self.empty_double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class MainWindow(QMainWindow):
    """Frameless window: 42px TabBar, Portrait 600px default, Landscape 1/3-screen horizontal scroll."""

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
        self._workers: set[FunctionWorker] = set()
        self._pending_logs: list[str] = []
        self._is_portrait: bool = True
        self._log_visible: bool = False
        self._home_active: bool = True
        self._app_minimized: bool = False
        self._tick_counter: int = 0
        self._manual_drag_offset: QPoint | None = None
        self._manual_resize_edges: Qt.Edge = Qt.Edge(0)
        self._manual_resize_origin: QPoint | None = None
        self._manual_resize_start_geom: QRect | None = None
        self._available_update: UpdateInfo | None = None
        self._update_dl_worker: _UpdateDownloadWorker | None = None
        self._stopping_profiles: set[str] = set()
        self._recovering_profiles: set[str] = set()
        self._health_check_inflight: set[str] = set()
        self._renderer_fail_counts: dict[str, int] = {}
        self._crash_history: dict[str, list[float]] = {}
        self._total_crash_counts: dict[str, int] = {}
        self._app_closing: bool = False
        self._batch_start_queue: list[str] = []
        self._batch_start_total: int = 0
        self._batch_start_done: int = 0
        self._batch_start_ok: int = 0
        self._batch_start_active: bool = False
        self._batch_start_cancel: threading.Event | None = None
        self._batch_reload_cancel: threading.Event | None = None
        self._batch_reload_workers: set[QThread] = set()

        self._build_ui()
        self._setup_shortcuts()
        self._apply_portrait_geometry()

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(800)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

        self._refresh_all_ui()
        self.append_log(
            f"Ứng dụng Chrome Multi-Profile Manager {current_build_label()} đã sẵn sàng "
            f"(chế độ dọc {self._config.portrait_width}px tại 0,0)."
        )
        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            QTimer.singleShot(2500, lambda: self.check_for_app_update(silent=True))

    # --- Window Geometry & Frameless Window Controls ---

    def _apply_portrait_geometry(self) -> None:
        """Default startup layout: configurable portrait width (700px default) pinned at (0, 0)."""
        if self.isMaximized():
            self.showNormal()
        self._is_portrait = True
        desired_w = max(360, int(self._config.portrait_width or PORTRAIT_DEFAULT_WIDTH))
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(desired_w, max(360, avail.width()))
            target_h = max(620, avail.height())
            self.resize(target_w, target_h)
            self.move(0, 0)
        else:
            self.resize(desired_w, 920)
            self.move(0, 0)
        self._sync_window_chrome_state()
        self._sync_browser_stage_layout(focus_profile_id=self._current_profile_id())

    def _apply_landscape_geometry(self) -> None:
        """Landscape mode: full available screen width so 3 panes (1/3 each) fit side-by-side + scroll."""
        if self.isMaximized():
            self.showNormal()
        self._is_portrait = False
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(avail.width(), avail.height())
            self.move(avail.x(), avail.y())
        else:
            self.resize(1920, 1020)
            self.move(0, 0)
        self._sync_window_chrome_state()
        self._sync_browser_stage_layout(focus_profile_id=self._current_profile_id())

    def landscape_pane_width(self) -> int:
        """Compute exact 1/3 screen/viewport width (minus borders & dividers) for each Landscape pane."""
        vp_w = self.browser_scroll.viewport().width()
        if vp_w < 600:
            screen = QApplication.primaryScreen()
            avail_w = screen.availableGeometry().width() if screen is not None else self.width()
            vp_w = max(900, min(self.width(), avail_w) - 8)
        gaps = _PANE_DIVIDER_PX * (LANDSCAPE_VISIBLE_PANES - 1)
        return max(300, (vp_w - gaps) // LANDSCAPE_VISIBLE_PANES)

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
            self._root_layout.setContentsMargins(5, 0, 5, 5)
            self.max_btn.setIcon(get_icon("win_max", color="#CBD5E1", size=15))
            self.max_btn.setToolTip("Phóng to cửa sổ")
        self.dashboard_tab.set_orientation_state(self._is_portrait, self._config.portrait_width)
        self.tab_bar.setVisible(not self._is_portrait)
        self.portrait_tab_btn.setVisible(self._is_portrait)
        self._sync_portrait_dropdown()

    def _start_window_drag(self, global_pos: QPoint) -> None:
        """Start 1:1 manual window drag preserving exact cursor grip offset (never warps cursor to 0,0)."""
        if self.isMaximized():
            max_geom = self.frameGeometry()
            ratio = (global_pos.x() - max_geom.left()) / max(1, max_geom.width())
            ratio = max(0.05, min(0.95, ratio))
            local_y = max(4, min(38, global_pos.y() - max_geom.top()))
            self.showNormal()
            self._sync_window_chrome_state()
            restored_w = max(self.minimumWidth(), self.width())
            self.move(int(global_pos.x() - restored_w * ratio), int(global_pos.y() - local_y))
        self._manual_drag_offset = global_pos - self.frameGeometry().topLeft()

    def _update_window_drag(self, global_pos: QPoint) -> None:
        if self._manual_drag_offset is not None:
            self.move(global_pos - self._manual_drag_offset)

    def _end_window_drag(self) -> None:
        self._manual_drag_offset = None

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
        if y <= 4:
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

    def _apply_manual_resize(self, global_pos: QPoint) -> None:
        """Resize the frameless window 1:1 with the real mouse cursor (no X11 WM jump glitches)."""
        if (
            self._manual_resize_edges == Qt.Edge(0)
            or self._manual_resize_origin is None
            or self._manual_resize_start_geom is None
        ):
            return
        dx = global_pos.x() - self._manual_resize_origin.x()
        dy = global_pos.y() - self._manual_resize_origin.y()
        start = self._manual_resize_start_geom
        left, top, right, bottom = start.left(), start.top(), start.right(), start.bottom()
        min_w = max(360, self.minimumWidth())
        min_h = max(480, self.minimumHeight())

        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 3840, 2160)

        edges = self._manual_resize_edges
        if edges & Qt.Edge.RightEdge:
            right = max(left + min_w - 1, min(avail.right(), start.right() + dx))
        elif edges & Qt.Edge.LeftEdge:
            left = min(right - min_w + 1, max(avail.left(), start.left() + dx))

        if edges & Qt.Edge.BottomEdge:
            bottom = max(top + min_h - 1, min(avail.bottom(), start.bottom() + dy))
        elif edges & Qt.Edge.TopEdge:
            top = min(bottom - min_h + 1, max(avail.top(), start.top() + dy))

        new_geom = QRect(QPoint(left, top), QPoint(right, bottom))
        if new_geom != self.geometry():
            self.setGeometry(new_geom)

    def _on_window_state_changed(self) -> None:
        self._sync_window_chrome_state()
        now_minimized = self.isMinimized()
        if now_minimized == self._app_minimized:
            return
        self._app_minimized = now_minimized
        if now_minimized:
            for tab in self._tabs_by_profile.values():
                tab.set_tab_active(False)
        else:
            self._sync_browser_stage_layout(focus_profile_id=self._current_profile_id())

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.Type.HoverMove:
            if self._manual_resize_edges == Qt.Edge(0):
                self._update_resize_cursor(ev.position().toPoint())  # type: ignore[attr-defined]
        elif ev.type() == QEvent.Type.WindowStateChange:
            QTimer.singleShot(0, self._on_window_state_changed)
        return super().event(ev)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self._is_portrait and not self._home_active and self._tabs_by_profile:
            self._update_landscape_pane_widths()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            edges = self._hit_test_edges(event.position().toPoint())
            if edges != Qt.Edge(0):
                # Manual 1:1 coordinate resize avoids X11 _NET_WM_MOVERESIZE cursor/width jumps
                # seen on Ubuntu xRDP / VNC / remote desktop sessions.
                self._manual_resize_edges = edges
                self._manual_resize_origin = event.globalPosition().toPoint()
                self._manual_resize_start_geom = QRect(self.geometry())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._manual_resize_edges != Qt.Edge(0)
            and (event.buttons() & Qt.MouseButton.LeftButton)
        ):
            self._apply_manual_resize(event.globalPosition().toPoint())
            event.accept()
            return
        if self._manual_drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._manual_drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._manual_drag_offset = None
        self._manual_resize_edges = Qt.Edge(0)
        self._manual_resize_origin = None
        self._manual_resize_start_geom = None
        super().mouseReleaseEvent(event)

    # --- UI Construction ---

    def _build_ui(self) -> None:
        self._root_frame = QWidget()
        self._root_frame.setObjectName("FramelessRoot")
        self._root_frame.setProperty("maximized", "false")
        self.setCentralWidget(self._root_frame)

        self._root_layout = QVBoxLayout(self._root_frame)
        self._root_layout.setContentsMargins(5, 0, 5, 5)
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
        self.tab_bar.empty_drag_moved.connect(self._update_window_drag)
        self.tab_bar.empty_drag_finished.connect(self._end_window_drag)
        self.tab_bar.empty_double_clicked.connect(self.toggle_maximize)
        self.tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tab_bar.customContextMenuRequested.connect(self._on_tab_bar_context_menu)
        bar_lay.addWidget(self.tab_bar, 1)

        # Portrait mode: spacious Dropdown Tab Switcher + quick Close button (easy on phone remote)
        self.portrait_tab_btn = QPushButton("Chưa mở tab nào  ▾")
        self.portrait_tab_btn.setObjectName("PortraitTabDropdown")
        self.portrait_tab_btn.setIcon(get_icon("tab", color="#94A3B8", size=15))
        self.portrait_tab_btn.setIconSize(QSize(15, 15))
        self.portrait_tab_btn.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        self.portrait_tab_btn.setMinimumWidth(48)
        self.portrait_tab_btn.setProperty("homeActive", "true")
        self.portrait_tab_btn.setToolTip("Bấm để chọn tab đang mở hoặc thao tác nhanh")
        self.portrait_tab_btn.clicked.connect(self._open_portrait_tab_menu)
        bar_lay.addWidget(self.portrait_tab_btn, 1)

        # Side-by-side [<] [>] quick tab-jump arrows right next to the Portrait dropdown
        self.portrait_tab_prev_btn = QPushButton()
        self.portrait_tab_prev_btn.setObjectName("PortraitTabPrev")
        self.portrait_tab_prev_btn.setProperty("portraitNav", "true")
        self.portrait_tab_prev_btn.setIcon(get_icon("chevron_left", color="#E2E8F0", size=15))
        self.portrait_tab_prev_btn.setIconSize(QSize(15, 15))
        self.portrait_tab_prev_btn.setFixedSize(34, 34)
        self.portrait_tab_prev_btn.setToolTip("Profile trước đó (Alt+←)")
        self.portrait_tab_prev_btn.clicked.connect(self.navigate_prev_profile_tab)
        self.portrait_tab_prev_btn.setVisible(False)
        bar_lay.addWidget(self.portrait_tab_prev_btn, 0)

        self.portrait_tab_next_btn = QPushButton()
        self.portrait_tab_next_btn.setObjectName("PortraitTabNext")
        self.portrait_tab_next_btn.setProperty("portraitNav", "true")
        self.portrait_tab_next_btn.setIcon(get_icon("chevron_right", color="#E2E8F0", size=15))
        self.portrait_tab_next_btn.setIconSize(QSize(15, 15))
        self.portrait_tab_next_btn.setFixedSize(34, 34)
        self.portrait_tab_next_btn.setToolTip("Profile tiếp theo (Alt+→)")
        self.portrait_tab_next_btn.clicked.connect(self.navigate_next_profile_tab)
        self.portrait_tab_next_btn.setVisible(False)
        bar_lay.addWidget(self.portrait_tab_next_btn, 0)

        self.portrait_tab_close_btn = QPushButton()
        self.portrait_tab_close_btn.setObjectName("PortraitTabClose")
        self.portrait_tab_close_btn.setIcon(get_icon("close", color="#CBD5E1", size=14))
        self.portrait_tab_close_btn.setIconSize(QSize(14, 14))
        self.portrait_tab_close_btn.setFixedSize(34, 34)
        self.portrait_tab_close_btn.setToolTip("Đóng tab profile đang xem")
        self.portrait_tab_close_btn.clicked.connect(self._close_current_profile_tab)
        self.portrait_tab_close_btn.setVisible(False)
        bar_lay.addWidget(self.portrait_tab_close_btn, 0)

        # Always-available drag grip right before ─ □ × (works even when 10 tabs fill the bar)
        self._drag_strip = _DragStripWidget()
        self._drag_strip.setFixedSize(28, 41)
        self._drag_strip.setToolTip("Kéo để di chuyển cửa sổ (nhấp đúp để phóng to)")
        self._drag_strip.drag_requested.connect(self._start_window_drag)
        self._drag_strip.drag_moved.connect(self._update_window_drag)
        self._drag_strip.drag_finished.connect(self._end_window_drag)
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

        # --- Full-height Workspace Stack (Page 0: Dashboard, Page 1: Scrollable Browser Stage) ---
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
        self.dashboard_tab.update_app_clicked.connect(self.start_one_click_update)
        self.dashboard_tab.add_profile_clicked.connect(self.open_add_profile_dialog)
        self.dashboard_tab.start_or_focus_profile.connect(self.start_or_focus_profile)
        self.dashboard_tab.stop_profile.connect(self.stop_profile)
        self.dashboard_tab.reload_profile_extension.connect(self.reload_single_extension)
        self.dashboard_tab.duplicate_profile.connect(self.duplicate_profile)
        self.dashboard_tab.edit_profile.connect(self.open_edit_profile_dialog)
        self.dashboard_tab.delete_profile.connect(self.delete_profile)

        # Scrollable stage: Portrait shows 1 full-width tab (no scroll),
        # Landscape shows all open tabs side-by-side at 1/3 screen width with horizontal scroll!
        self.browser_scroll = QScrollArea()
        self.browser_scroll.setObjectName("BrowserStageScroll")
        self.browser_scroll.setHorizontalScrollBar(_LandscapeHScrollBar(Qt.Orientation.Horizontal))
        self.browser_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.browser_scroll.setWidgetResizable(True)
        self.browser_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.browser_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.browser_scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.browser_scroll.viewport().setStyleSheet("background-color: #0B1120;")
        if self._embedder.is_available():
            self._embedder.prepare_clip_container(int(self.browser_scroll.viewport().winId()))

        self.browser_stage = QWidget()
        self.browser_stage.setStyleSheet("background-color: #334155;")
        self.browser_stage_layout = QHBoxLayout(self.browser_stage)
        self.browser_stage_layout.setContentsMargins(0, 0, 0, 0)
        self.browser_stage_layout.setSpacing(0)

        # Trailing spacer used ONLY in Landscape mode when < 3 panes are open
        self._stage_spacer = QWidget()
        self._stage_spacer.setStyleSheet("background-color: #0B1120;")
        self._stage_spacer.setMinimumWidth(0)
        self._stage_spacer.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._stage_spacer.setVisible(False)
        self.browser_stage_layout.addWidget(self._stage_spacer, 0)

        self.browser_scroll.setWidget(self.browser_stage)

        self.page_stack.addWidget(self.dashboard_tab)
        self.page_stack.addWidget(self.browser_scroll)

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
        QShortcut(QKeySequence("Alt+Left"), self, activated=self.navigate_prev_profile_tab)
        QShortcut(QKeySequence("Alt+Right"), self, activated=self.navigate_next_profile_tab)

    # --- Portrait / Landscape Horizontal-Scroll Layout Engine ---

    def _set_home_active_visual(self, active: bool) -> None:
        self._home_active = active
        self.home_btn.setProperty("active", "true" if active else "false")
        self.home_btn.style().unpolish(self.home_btn)
        self.home_btn.style().polish(self.home_btn)
        self.tab_bar.setProperty("homeActive", "true" if active else "false")
        self.tab_bar.style().unpolish(self.tab_bar)
        self.tab_bar.style().polish(self.tab_bar)
        self.portrait_tab_btn.setProperty("homeActive", "true" if active else "false")
        self.portrait_tab_btn.style().unpolish(self.portrait_tab_btn)
        self.portrait_tab_btn.style().polish(self.portrait_tab_btn)
        self._sync_portrait_dropdown()

    def _sync_portrait_dropdown(self) -> None:
        """Keep the Portrait Dropdown Tab Switcher, [<][>] nav arrows, & Close button synchronized."""
        total = self.tab_bar.count()
        active_pid = self._current_profile_id()

        show_nav = self._is_portrait and total > 0
        self.portrait_tab_prev_btn.setVisible(show_nav)
        self.portrait_tab_next_btn.setVisible(show_nav)
        can_jump = total >= 2 or (total == 1 and self._home_active)
        self.portrait_tab_prev_btn.setEnabled(can_jump)
        self.portrait_tab_next_btn.setEnabled(can_jump)
        nav_color = "#E2E8F0" if can_jump else "#475569"
        self.portrait_tab_prev_btn.setIcon(get_icon("chevron_left", color=nav_color, size=15))
        self.portrait_tab_next_btn.setIcon(get_icon("chevron_right", color=nav_color, size=15))

        if total == 0:
            self.portrait_tab_btn.setIcon(get_icon("tab", color="#94A3B8", size=15))
            self.portrait_tab_btn.setText("Chưa mở tab nào  ▾")
            self.portrait_tab_btn.setToolTip("Bấm để mở nhanh profile từ Tổng quan")
            self.portrait_tab_close_btn.setVisible(False)
            return

        if self._home_active or not active_pid:
            self.portrait_tab_btn.setIcon(get_icon("tab", color="#93C5FD", size=15))
            self.portrait_tab_btn.setText(f"Chọn tab đang mở ({total})  ▾")
            self.portrait_tab_btn.setToolTip(
                f"Đang có {total} tab profile chạy — bấm để chuyển nhanh"
            )
            self.portrait_tab_close_btn.setVisible(False)
            return

        idx = self._tab_index_for_profile(active_pid)
        prof = self._find_profile(active_pid)
        tab = self._tabs_by_profile.get(active_pid)
        live_title = self._tab_page_titles.get(active_pid, "")
        fallback_name = prof.name if prof is not None else active_pid
        display_title = _format_web_tab_title(live_title, fallback_name, max_len=30)

        if prof is not None:
            self.portrait_tab_btn.setIcon(get_dot_icon(prof.color_tag, size=12))
        else:
            self.portrait_tab_btn.setIcon(get_icon("tab", color="#F8FAFC", size=15))

        pos_str = f"({idx + 1}/{total})" if idx >= 0 else f"({total})"
        self.portrait_tab_btn.setText(f"{display_title}  {pos_str}  ▾")

        tip_lines = [fallback_name]
        if live_title and live_title != fallback_name:
            tip_lines.append(live_title)
        if prof is not None:
            tip_lines.append(f"Proxy: {prof.proxy.display_summary()}")
        if tab is not None and tab.last_stats_text:
            tip_lines.append(tab.last_stats_text)
        tip_lines.append("Bấm để chuyển tab hoặc mở menu thao tác nhanh")
        self.portrait_tab_btn.setToolTip("\n".join(tip_lines))
        self.portrait_tab_close_btn.setVisible(self._is_portrait)

    def _select_profile_tab_by_index(self, index: int) -> None:
        if 0 <= index < self.tab_bar.count():
            self.tab_bar.setCurrentIndex(index)
            self._activate_profile_tab(index)

    def _focus_profile_tab_by_id(self, profile_id: str) -> None:
        idx = self._tab_index_for_profile(profile_id)
        if idx >= 0:
            self._select_profile_tab_by_index(idx)

    def navigate_prev_profile_tab(self) -> None:
        """Jump to the previous open profile tab (wrap-around); from Home jumps to the last tab."""
        total = self.tab_bar.count()
        if total == 0:
            return
        if self._home_active:
            self._select_profile_tab_by_index(total - 1)
            return
        cur = self.tab_bar.currentIndex()
        if cur < 0:
            self._select_profile_tab_by_index(total - 1)
        else:
            self._select_profile_tab_by_index((cur - 1) % total)

    def navigate_next_profile_tab(self) -> None:
        """Jump to the next open profile tab (wrap-around); from Home jumps to the first tab."""
        total = self.tab_bar.count()
        if total == 0:
            return
        if self._home_active:
            self._select_profile_tab_by_index(0)
            return
        cur = self.tab_bar.currentIndex()
        if cur < 0:
            self._select_profile_tab_by_index(0)
        else:
            self._select_profile_tab_by_index((cur + 1) % total)

    def _open_portrait_tab_menu(self) -> None:
        """Open a spacious, touch-friendly Dropdown menu for switching tabs & quick actions in Portrait mode."""
        menu = QMenu(self)
        menu.setObjectName("PortraitTabMenu")
        menu.setMinimumWidth(max(300, self.portrait_tab_btn.width()))

        active_pid = self._current_profile_id()
        total = self.tab_bar.count()

        if total > 0:
            for i in range(total):
                pid = str(self.tab_bar.tabData(i) or "")
                prof = self._find_profile(pid)
                if prof is None:
                    continue
                live_title = self._tab_page_titles.get(pid, "")
                short_title = _format_web_tab_title(live_title, prof.name, max_len=28)
                is_current = (not self._home_active) and (pid == active_pid)
                prefix = "✓ " if is_current else "   "
                if short_title != prof.name:
                    label = f"{prefix}{short_title}  —  {prof.name}"
                else:
                    label = f"{prefix}{prof.name}"
                act = QAction(get_dot_icon(prof.color_tag, size=12), label, menu)
                act.triggered.connect(
                    lambda _checked=False, idx=i: self._select_profile_tab_by_index(idx)
                )
                menu.addAction(act)
        else:
            empty_act = QAction("Chưa có tab profile nào đang mở", menu)
            empty_act.setEnabled(False)
            menu.addAction(empty_act)
            if self._config.profiles:
                act_open_all = QAction(get_icon("play", size=14), "Mở tất cả Profile", menu)
                act_open_all.triggered.connect(self.start_all_profiles)
                menu.addAction(act_open_all)

        # Quick actions for currently active profile tab (no right-click needed on mobile remote)
        if not self._home_active and active_pid in self._tabs_by_profile:
            prof = self._find_profile(active_pid)
            tab = self._tabs_by_profile.get(active_pid)
            if prof is not None and tab is not None:
                menu.addSeparator()

                act_f5 = QAction(get_icon("reload_page", size=14), "Tải lại trang (F5)", menu)
                act_f5.triggered.connect(
                    lambda _checked=False, pid=active_pid: self.reload_profile_page(pid)
                )
                menu.addAction(act_f5)

                act_ext = QAction(
                    get_icon("refresh", size=14), "Reload Extension (Profile này)", menu
                )
                act_ext.triggered.connect(
                    lambda _checked=False, pid=active_pid: self.reload_single_extension(pid)
                )
                menu.addAction(act_ext)

                act_ip = QAction(get_icon("globe", size=14), "Kiểm tra IP (Check IP)", menu)
                act_ip.triggered.connect(
                    lambda _checked=False, pid=active_pid: self.check_profile_proxy(pid)
                )
                menu.addAction(act_ip)

                act_proxy = QAction(
                    get_icon("sliders", size=14), "Sửa / Đổi Proxy nóng...", menu
                )
                act_proxy.triggered.connect(
                    lambda _checked=False, pid=active_pid: self.open_edit_profile_dialog(pid)
                )
                menu.addAction(act_proxy)

                if self._embedder.is_available():
                    if tab.is_embedded:
                        act_dock = QAction(
                            get_icon("detach", size=14), "Tách ra cửa sổ nổi", menu
                        )
                        act_dock.triggered.connect(tab.detach)
                    else:
                        act_dock = QAction(
                            get_icon("dock", size=14), "Gắn cửa sổ vào Tab", menu
                        )
                        act_dock.triggered.connect(tab.reattach)
                    menu.addAction(act_dock)

                act_close = QAction(
                    get_icon("close", color="#FCA5A5", size=14), "Đóng tab này", menu
                )
                act_close.triggered.connect(
                    lambda _checked=False, pid=active_pid: self.stop_profile(pid)
                )
                menu.addAction(act_close)

        if not self._home_active or total > 1:
            menu.addSeparator()
            if not self._home_active:
                act_home = QAction(get_icon("home", size=14), "Về Tổng quan (Home)", menu)
                act_home.triggered.connect(self.show_dashboard)
                menu.addAction(act_home)
            if total > 1:
                act_stop_all = QAction(
                    get_icon("stop", color="#FCA5A5", size=13), "Đóng tất cả các tab", menu
                )
                act_stop_all.triggered.connect(self.stop_all_profiles)
                menu.addAction(act_stop_all)

        menu.exec(self.portrait_tab_btn.mapToGlobal(QPoint(0, self.portrait_tab_btn.height() + 2)))

    def visible_profile_ids(self) -> list[str]:
        """Return profile IDs currently visible in the browser stage."""
        if self._home_active or not self._tabs_by_profile:
            return []
        if self._is_portrait:
            active_pid = self._current_profile_id()
            return [active_pid] if active_pid in self._tabs_by_profile else []
        # Landscape mode: all open profiles sit side-by-side inside the horizontal scroll area
        return [
            str(self.tab_bar.tabData(i))
            for i in range(self.tab_bar.count())
            if str(self.tab_bar.tabData(i) or "") in self._tabs_by_profile
        ]

    def _update_landscape_pane_widths(self) -> None:
        """Keep every Landscape pane equal to 1/3 viewport width (3 visible at once, rest scrollable)."""
        pane_w = self.landscape_pane_width()
        open_tabs = list(self._tabs_by_profile.values())
        for tab in open_tabs:
            tab.setMinimumWidth(pane_w)
            tab.setMaximumWidth(pane_w)
        # Only show trailing dark spacer when fewer than 3 panes are open
        self._stage_spacer.setVisible(len(open_tabs) < LANDSCAPE_VISIBLE_PANES)
        hbar = self.browser_scroll.horizontalScrollBar()
        if hbar is not None:
            hbar.setSingleStep(max(120, pane_w // 2))
            hbar.setPageStep(pane_w)

    def _sync_browser_stage_layout(self, focus_profile_id: str = "") -> None:
        """Synchronize Portrait single-tab or Landscape 1/3-width scrollable strip."""
        if self._home_active or not self._tabs_by_profile:
            self.page_stack.setCurrentWidget(self.dashboard_tab)
            for tab in self._tabs_by_profile.values():
                tab.setVisible(False)
                tab.set_tab_active(False)
            self._refresh_tab_highlights("")
            self._sync_portrait_dropdown()
            return

        if self._app_minimized:
            for tab in self._tabs_by_profile.values():
                tab.set_tab_active(False)
            return

        if self._embedder.is_available():
            self._embedder.prepare_clip_container(int(self.browser_scroll.viewport().winId()))

        self.page_stack.setCurrentWidget(self.browser_scroll)

        if self._is_portrait:
            active_pid = focus_profile_id or self._current_profile_id()
            if active_pid not in self._tabs_by_profile:
                self.show_dashboard()
                return
            self.browser_scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self.browser_stage_layout.setSpacing(0)
            self._stage_spacer.setVisible(False)
            for pid, tab in self._tabs_by_profile.items():
                if pid == active_pid:
                    tab.setMinimumWidth(0)
                    tab.setMaximumWidth(16777215)
                    tab.setVisible(True)
                    tab.set_tab_active(True, focus=True)
                else:
                    tab.setVisible(False)
                    tab.set_tab_active(False)
            self._refresh_tab_highlights(active_pid)
            self._sync_portrait_dropdown()
            return

        # Landscape mode: 1/3 screen width per pane + horizontal scrollbar for 4+ open windows
        self.browser_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.browser_stage_layout.setSpacing(_PANE_DIVIDER_PX)
        self._update_landscape_pane_widths()

        primary_pid = focus_profile_id or self._current_profile_id()
        for pid, tab in self._tabs_by_profile.items():
            tab.setVisible(True)
            tab.set_tab_active(True, focus=(pid == primary_pid))

        self._refresh_tab_highlights(primary_pid)
        self._sync_portrait_dropdown()

        if primary_pid and primary_pid in self._tabs_by_profile:
            target_tab = self._tabs_by_profile[primary_pid]
            QTimer.singleShot(
                0, lambda t=target_tab: self.browser_scroll.ensureWidgetVisible(t, 0, 0)
            )

    def _refresh_tab_highlights(self, primary_pid: str) -> None:
        for i in range(self.tab_bar.count()):
            pid = str(self.tab_bar.tabData(i) or "")
            if self._home_active:
                self.tab_bar.setTabTextColor(i, QColor("#94A3B8"))
            elif pid == primary_pid:
                self.tab_bar.setTabTextColor(i, QColor("#F8FAFC"))
            elif not self._is_portrait:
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
        tip_lines.append("(Chuột phải để F5 / Reload Ext / Check IP / Đổi Proxy)")
        self.tab_bar.setTabToolTip(idx, "\n".join(tip_lines))
        if profile_id == self._current_profile_id():
            self._sync_portrait_dropdown()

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

        exited = self._browser_manager.poll_exited_profiles_detailed()
        for info in exited:
            profile_id = info.profile_id
            prof = self._find_profile(profile_id)
            name = prof.name if prof else profile_id
            intentional = self._app_closing or (profile_id in self._stopping_profiles)
            if (
                not intentional
                and self._config.auto_reload_on_crash
                and prof is not None
                and profile_id in self._tabs_by_profile
                and profile_id not in self._recovering_profiles
            ):
                self._handle_process_crash(prof, info)
            else:
                self.append_log(f"[{name}] Cửa sổ Chrome đã đóng.")
                self._remove_browser_tab(profile_id)

        if exited:
            self._refresh_all_ui()

        check_renderers = (
            self._config.auto_reload_on_crash
            and not self._app_closing
            and self._tick_counter % _RENDERER_HEALTH_CHECK_TICKS == 0
        )

        for profile_id, tab in list(self._tabs_by_profile.items()):
            tab.update_proxy_stats(self._proxy_manager.get_stats(profile_id))
            if profile_id in self._recovering_profiles:
                continue
            native_title = tab.get_window_title()
            if native_title:
                self._update_profile_tab_header(profile_id, native_title)
            elif self._tick_counter % 4 == 0 and self._browser_manager.is_running(profile_id):
                self._poll_cdp_page_title(profile_id)

            if (
                self._config.auto_reload_on_crash
                and not self._app_closing
                and profile_id not in self._stopping_profiles
                and self._browser_manager.is_running(profile_id)
            ):
                # Instant (<800ms) detection for Inspector.targetCrashed or "Aw, Snap!" window title
                low_title = (native_title or "").lower()
                is_aw_snap_title = any(
                    m in low_title for m in ("aw, snap", "ôi, hỏng", "he's dead, jim")
                )
                if self._browser_manager.has_pending_crash_event(profile_id):
                    prof = self._find_profile(profile_id)
                    if prof is not None:
                        self._renderer_fail_counts[profile_id] = 0
                        self._handle_renderer_crash(prof, "target_crashed")
                        continue
                elif is_aw_snap_title:
                    prof = self._find_profile(profile_id)
                    if prof is not None:
                        self._renderer_fail_counts[profile_id] = 0
                        self._handle_renderer_crash(prof, "aw_snap_title")
                        continue

                if check_renderers and profile_id not in self._health_check_inflight:
                    self._probe_renderer_health(profile_id)

    def _record_crash_and_get_backoff(
        self, profile_id: str, *, now: float | None = None
    ) -> tuple[bool, int, int]:
        """Track recent crashes for loop protection; return (allowed, backoff_ms, total_count)."""
        ts = time.monotonic() if now is None else now
        history = [
            t for t in self._crash_history.get(profile_id, []) if (ts - t) <= _CRASH_WINDOW_SECONDS
        ]
        if len(history) >= _MAX_CRASHES_IN_WINDOW:
            self._crash_history[profile_id] = history
            return False, 0, self._total_crash_counts.get(profile_id, len(history))
        history.append(ts)
        self._crash_history[profile_id] = history
        total = self._total_crash_counts.get(profile_id, 0) + 1
        self._total_crash_counts[profile_id] = total
        backoff_ms = min(10000, 2000 * len(history))
        return True, backoff_ms, total

    def _build_crash_payload(
        self,
        prof: ProfileConfig,
        *,
        reason: str,
        crash_count: int,
        exit_code: int | None = None,
    ) -> dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        return {
            "crashed": True,
            "reason": reason,
            "exitCode": exit_code,
            "profileId": prof.id,
            "profileName": prof.name,
            "crashCount": crash_count,
            "timestamp": int(now_dt.timestamp() * 1000),
            "isoTime": now_dt.isoformat(),
        }

    def _release_recovery_wake_later(self, profile_id: str, delay_ms: int = 1500) -> None:
        """Let a recovered hidden tab run its extension post-crash logic briefly, then sleep again."""

        def _sleep_if_still_idle() -> None:
            if profile_id in self._recovering_profiles:
                return
            tab = self._tabs_by_profile.get(profile_id)
            if tab is not None:
                tab.set_recovery_wake(False)

        if delay_ms <= 0:
            _sleep_if_still_idle()
        else:
            QTimer.singleShot(delay_ms, _sleep_if_still_idle)

    def _handle_process_crash(self, prof: ProfileConfig, info: ExitedProfileInfo) -> None:
        """Auto-restart a profile whose Chrome process crashed unexpectedly."""
        allowed, backoff_ms, crash_count = self._record_crash_and_get_backoff(prof.id)
        exit_txt = f"exit={info.exit_code}" if info.exit_code is not None else "unexpected exit"
        if not allowed:
            self.append_log(
                f"[Cảnh báo] [{prof.name}] Chrome bị crash liên tục (>{_MAX_CRASHES_IN_WINDOW} lần/"
                f"{int(_CRASH_WINDOW_SECONDS)}s, {exit_txt}) — tạm dừng tự khởi động lại."
            )
            self._remove_browser_tab(prof.id)
            return

        self._recovering_profiles.add(prof.id)
        self._renderer_fail_counts.pop(prof.id, None)
        wait_s = max(1, backoff_ms // 1000)
        self.append_log(
            f"[Crash] [{prof.name}] Phát hiện Chrome bị crash ({exit_txt}, lần #{crash_count}) — "
            f"tự khởi động lại sau {wait_s}s và gửi tín hiệu cho Extension..."
        )
        tab = self._tabs_by_profile.get(prof.id)
        if tab is not None:
            tab.set_recovery_wake(True)
            tab.show_crash_recovering(
                f"Chrome bị crash ({exit_txt}) — đang tự mở lại sau {wait_s}s...",
                "Sau khi tải lại xong, tín hiệu sẽ được ghi vào localStorage['cmp_crash_recovery'] cho Extension.",
            )

        payload = self._build_crash_payload(
            prof,
            reason="process_crash",
            crash_count=crash_count,
            exit_code=info.exit_code,
        )
        QTimer.singleShot(
            backoff_ms,
            lambda p=prof, pl=payload: self._restart_crashed_profile(p, pl),
        )

    def _escalate_to_process_restart(
        self, prof: ProfileConfig, payload: dict[str, Any], reason: str
    ) -> None:
        """Tier 3 fallback: kill a wedged/unrecoverable Chrome instance and relaunch it cleanly."""
        self.append_log(
            f"[Khôi phục] [{prof.name}] Nấc 3: Không thể hồi phục tab tại chỗ ({reason}) — "
            "đang đóng tiến trình Chrome cũ và khởi động lại toàn bộ profile..."
        )
        tab = self._tabs_by_profile.get(prof.id)
        if tab is not None:
            tab.set_recovery_wake(True)
            tab.show_crash_recovering(
                f"Đang khởi động lại Chrome cho {prof.name} sau lỗi {reason}...",
                "Sau khi tải lại xong, tín hiệu sẽ được ghi vào localStorage['cmp_crash_recovery'] cho Extension.",
            )

        def _stopped(_res=None) -> None:
            if self._app_closing or prof.id in self._stopping_profiles:
                self._recovering_profiles.discard(prof.id)
                return
            self._restart_crashed_profile(prof, payload)

        def _stop_err(err: str) -> None:
            self.append_log(f"[Cảnh báo] [{prof.name}] Đóng Chrome cũ gặp lỗi ({err}), vẫn thử mở lại...")
            _stopped()

        self._run_worker(
            self._browser_manager.stop_profile,
            on_ok=_stopped,
            on_err=_stop_err,
            profile_id=prof.id,
        )

    def _restart_crashed_profile(self, prof: ProfileConfig, payload: dict[str, Any]) -> None:
        """Execute scheduled Chrome restart after a process crash and deliver extension signal."""
        if (
            self._app_closing
            or prof.id in self._stopping_profiles
            or prof.id not in self._tabs_by_profile
        ):
            self._recovering_profiles.discard(prof.id)
            return

        latest_prof = self._find_profile(prof.id) or prof
        tab = self._tabs_by_profile.get(latest_prof.id)
        if tab is not None:
            tab.set_recovery_wake(True)
            tab.show_crash_recovering(f"Đang khởi động lại Chrome cho {latest_prof.name}...")

        def _on_restarted(state: ProfileRuntimeState) -> None:
            self._recovering_profiles.discard(latest_prof.id)
            self._renderer_fail_counts.pop(latest_prof.id, None)
            tab_ref = self._tabs_by_profile.get(latest_prof.id)
            if tab_ref is not None:
                tab_ref.attach_process(state.pid, state.wm_class)
            self.append_log(
                f"[Khôi phục] [{latest_prof.name}] Đã tự khởi động lại Chrome (PID {state.pid}). "
                f"Đang chờ trang tải xong để gửi tín hiệu cho Extension..."
            )
            self._poll_cdp_page_title(latest_prof.id)
            self._send_crash_signal_async(latest_prof, payload)
            self._refresh_all_ui()

        def _on_restart_err(err: str) -> None:
            self._recovering_profiles.discard(latest_prof.id)
            self._release_recovery_wake_later(latest_prof.id, delay_ms=0)
            self.append_log(
                f"[Lỗi] [{latest_prof.name}] Tự khởi động lại sau crash thất bại: {err}"
            )
            self._remove_browser_tab(latest_prof.id)
            self._refresh_all_ui()

        self._run_worker(
            self._browser_manager.start_profile,
            on_ok=_on_restarted,
            on_err=_on_restart_err,
            app_config=self._config,
            profile=latest_prof,
        )

    def _send_crash_signal_async(self, prof: ProfileConfig, payload: dict[str, Any]) -> None:
        """Deliver crash recovery payload to page localStorage + CustomEvent (+ chrome.storage.local)."""

        def _done(res: tuple[bool, str]) -> None:
            ok, msg = res
            prefix = "[OK]" if ok else "[Cảnh báo]"
            self.append_log(f"{prefix} [{prof.name}] {msg}")
            self._release_recovery_wake_later(prof.id, delay_ms=1500)

        def _err(err: str) -> None:
            self.append_log(f"[Cảnh báo] [{prof.name}] Gửi tín hiệu sau crash thất bại: {err}")
            self._release_recovery_wake_later(prof.id, delay_ms=0)

        self._run_worker(
            self._browser_manager.notify_crash_recovery,
            on_ok=_done,
            on_err=_err,
            profile_id=prof.id,
            payload=payload,
        )

    def _probe_renderer_health(self, profile_id: str) -> None:
        """Check whether a running Chrome profile's web renderer is still alive (detects Aw, Snap!)."""
        self._health_check_inflight.add(profile_id)

        def _on_checked(res: tuple[bool, str]) -> None:
            self._health_check_inflight.discard(profile_id)
            if (
                self._app_closing
                or profile_id in self._stopping_profiles
                or profile_id in self._recovering_profiles
                or not self._browser_manager.is_running(profile_id)
            ):
                return
            healthy, reason = res
            if healthy:
                self._renderer_fail_counts[profile_id] = 0
                return

            fails = self._renderer_fail_counts.get(profile_id, 0) + 1
            self._renderer_fail_counts[profile_id] = fails
            immediate = reason in (
                "target_crashed",
                "chrome_error_page",
                "aw_snap_title",
                "cdp_closed",
            )
            if immediate or fails >= _RENDERER_FAIL_THRESHOLD:
                self._renderer_fail_counts[profile_id] = 0
                prof = self._find_profile(profile_id)
                if prof is not None:
                    self._handle_renderer_crash(prof, reason)

        def _on_err(_err: str) -> None:
            self._health_check_inflight.discard(profile_id)

        self._run_worker(
            self._browser_manager.check_profile_renderer_health,
            on_ok=_on_checked,
            on_err=_on_err,
            profile_id=profile_id,
        )

    def _handle_renderer_crash(self, prof: ProfileConfig, reason: str) -> None:
        """Recover a crashed/Aw-Snap tab (invisibly waking hidden X11 tabs) with Tier 3 restart fallback."""
        allowed, _backoff_ms, crash_count = self._record_crash_and_get_backoff(prof.id)
        if not allowed:
            self.append_log(
                f"[Cảnh báo] [{prof.name}] Renderer bị crash liên tục (>{_MAX_CRASHES_IN_WINDOW} lần/"
                f"{int(_CRASH_WINDOW_SECONDS)}s) — tạm dừng tự tải lại."
            )
            return

        self._recovering_profiles.add(prof.id)
        payload = self._build_crash_payload(
            prof,
            reason=f"renderer_crash:{reason}",
            crash_count=crash_count,
            exit_code=None,
        )

        # If CDP itself is broken/closed, escalate straight to Tier 3 full Chrome restart
        if reason == "cdp_closed" or reason.startswith("cdp_error"):
            self._escalate_to_process_restart(prof, payload, reason)
            return

        tab = self._tabs_by_profile.get(prof.id)
        was_hidden = tab is not None and not tab._is_active_tab
        if tab is not None:
            tab.set_recovery_wake(True)
        hidden_note = " (tab đang ẩn — tạm đánh thức ngầm để tải lại)" if was_hidden else ""
        self.append_log(
            f"[Crash] [{prof.name}] Phát hiện tab/renderer bị crash ({reason}, lần #{crash_count})"
            f"{hidden_note} — đang tự tải lại trang và gửi tín hiệu cho Extension..."
        )

        def _done(res: tuple[bool, str]) -> None:
            ok, msg = res
            if ok:
                self._recovering_profiles.discard(prof.id)
                self.append_log(f"[Khôi phục] {msg}")
                self._poll_cdp_page_title(prof.id)
                self._release_recovery_wake_later(prof.id, delay_ms=1500)
            else:
                self.append_log(f"[Cảnh báo] {msg}")
                self._escalate_to_process_restart(prof, payload, reason)

        def _err(err: str) -> None:
            self.append_log(f"[Cảnh báo] [{prof.name}] Tự tải lại tab sau crash lỗi ({err}).")
            self._escalate_to_process_restart(prof, payload, reason)

        self._run_worker(
            self._browser_manager.recover_renderer_crash,
            on_ok=_done,
            on_err=_err,
            profile=prof,
            payload=payload,
        )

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
                if tab_ref is None or inset is None:
                    return
                # On Windows, ignore premature 0px readings before Chrome lays out its frame
                if sys.platform == "win32" and inset < 16:
                    return
                if inset >= 0:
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
                portrait_width_changed = new_cfg.portrait_width != self._config.portrait_width
                self._config.chrome_binary_path = new_cfg.chrome_binary_path
                self._config.extension_load_mode = new_cfg.extension_load_mode
                self._config.embed_browsers = new_cfg.embed_browsers
                self._config.portrait_width = new_cfg.portrait_width
                self._config.throttle_hidden_tabs = new_cfg.throttle_hidden_tabs
                self._config.auto_reload_on_crash = new_cfg.auto_reload_on_crash
                self._config.batch_delay_seconds = new_cfg.batch_delay_seconds
                self._config.extension = new_cfg.extension
                self._config_store.save(self._config)
                self.append_log(
                    f"Đã lưu cài đặt (Chiều rộng dọc: {self._config.portrait_width}px, "
                    f"Tiết kiệm CPU tab ẩn: {'Bật' if self._config.throttle_hidden_tabs else 'Tắt'}, "
                    f"Tự reload khi crash: {'Bật' if self._config.auto_reload_on_crash else 'Tắt'}, "
                    f"Chờ hàng loạt: {self._config.batch_delay_seconds}s)."
                )
                if portrait_width_changed and self._is_portrait:
                    self._apply_portrait_geometry()
                else:
                    self._sync_window_chrome_state()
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
        self._sync_portrait_dropdown()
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

    def _set_profile_wake_from_worker(self, profile_id: str, waking: bool) -> None:
        tab = self._tabs_by_profile.get(profile_id)
        if tab is not None:
            tab.set_recovery_wake(waking)

    def _cancel_active_batches(self) -> None:
        """Immediately cancel any running sequential Start All / Reload All queues."""
        if self._batch_start_active or self._batch_start_queue:
            self._batch_start_queue.clear()
            self._batch_start_active = False
            if self._batch_start_cancel is not None:
                self._batch_start_cancel.set()
            self.dashboard_tab.set_start_all_busy(False)
        if self._batch_reload_cancel is not None:
            self._batch_reload_cancel.set()

    def start_all_profiles(self) -> None:
        """Open all stopped profiles sequentially: show loading tab, wait page load + batch_delay_seconds, then return Home."""
        if self._batch_start_active:
            return

        pending = [
            prof.id
            for prof in self._config.profiles
            if not self._browser_manager.is_running(prof.id)
            and prof.id not in self._tabs_by_profile
        ]
        if not pending:
            msg = "Tất cả các profile đã được mở."
            self.append_log(msg)
            self.dashboard_tab.set_sync_feedback(msg, state="info")
            return

        self._batch_start_queue = list(pending)
        self._batch_start_total = len(pending)
        self._batch_start_done = 0
        self._batch_start_ok = 0
        self._batch_start_active = True
        self._batch_start_cancel = threading.Event()

        self.dashboard_tab.set_start_all_busy(True)
        delay_s = int(self._config.batch_delay_seconds)
        start_msg = (
            f"Bắt đầu mở hàng loạt {self._batch_start_total} profile lần lượt "
            f"(hiển thị tab đang tải, chờ tải xong + {delay_s}s mỗi profile rồi về Tổng quan)..."
        )
        self.append_log(start_msg)
        self.dashboard_tab.set_sync_feedback(start_msg, state="info")
        self._process_next_batch_start()

    def _finish_batch_start(self, *, cancelled: bool = False) -> None:
        self._batch_start_active = False
        self._batch_start_queue.clear()
        self.dashboard_tab.set_start_all_busy(False)
        now_str = datetime.now().strftime("%H:%M:%S")
        if cancelled:
            msg = f"Đã hủy mở hàng loạt ({self._batch_start_ok}/{self._batch_start_total} profile đã mở)."
            self.append_log(msg)
            self.dashboard_tab.set_sync_feedback(msg, state="info")
        else:
            msg = (
                f"Hoàn tất mở hàng loạt: {self._batch_start_ok}/{self._batch_start_total} "
                f"profile sẵn sàng ({now_str})."
            )
            self.append_log(msg)
            self.dashboard_tab.set_sync_feedback(
                msg, state="ok" if self._batch_start_ok == self._batch_start_total else "error"
            )
        if not self._app_closing:
            self.show_dashboard()
        self._refresh_all_ui()

    def _process_next_batch_start(self) -> None:
        cancel_ev = self._batch_start_cancel
        if (
            self._app_closing
            or not self._batch_start_active
            or (cancel_ev is not None and cancel_ev.is_set())
        ):
            self._finish_batch_start(cancelled=True)
            return

        while self._batch_start_queue:
            next_id = self._batch_start_queue.pop(0)
            prof = self._find_profile(next_id)
            if (
                prof is None
                or self._browser_manager.is_running(next_id)
                or next_id in self._tabs_by_profile
            ):
                continue
            self._start_one_profile_in_batch(prof, cancel_ev)
            return

        self._finish_batch_start(cancelled=False)

    def _start_one_profile_in_batch(
        self, prof: ProfileConfig, cancel_ev: threading.Event | None
    ) -> None:
        step_num = self._batch_start_done + 1
        total = self._batch_start_total

        # Display this profile's real tab while loading so Chrome renders visibly at full speed
        # (fast auto-login / SPA rendering) while previously opened tabs automatically hide.
        _tab, idx = self._register_browser_tab(prof)
        self.tab_bar.setCurrentIndex(idx)
        self._activate_profile_tab(idx)

        msg = f"Mở hàng loạt ({step_num}/{total}): Đang khởi chạy '{prof.name}'..."
        self.append_log(msg)
        self.dashboard_tab.set_sync_feedback(msg, state="info")
        self._refresh_all_ui()

        def _advance_after_profile(ok_started: bool) -> None:
            self._batch_start_done += 1
            if ok_started:
                self._batch_start_ok += 1

            if (
                self._app_closing
                or not self._batch_start_active
                or (cancel_ev is not None and cancel_ev.is_set())
            ):
                self._finish_batch_start(cancelled=True)
                return

            has_more = bool(self._batch_start_queue)
            delay_s = max(0, int(self._config.batch_delay_seconds))
            if ok_started and delay_s > 0:
                if has_more:
                    next_prof = self._find_profile(self._batch_start_queue[0])
                    next_name = next_prof.name if next_prof is not None else "profile tiếp theo"
                    wait_msg = (
                        f"Mở hàng loạt ({step_num}/{total}): '{prof.name}' đã tải xong — "
                        f"chờ {delay_s}s trước khi mở '{next_name}'..."
                    )
                else:
                    wait_msg = (
                        f"Mở hàng loạt ({step_num}/{total}): '{prof.name}' đã tải xong — "
                        f"chờ {delay_s}s hoàn tất đăng nhập rồi về Tổng quan..."
                    )
                self.append_log(wait_msg)
                self.dashboard_tab.set_sync_feedback(wait_msg, state="info")
                QTimer.singleShot(delay_s * 1000, self._process_next_batch_start)
            else:
                self._process_next_batch_start()

        def _on_started(state: ProfileRuntimeState) -> None:
            tab_ref = self._tabs_by_profile.get(prof.id)
            if tab_ref is not None:
                tab_ref.attach_process(state.pid, state.wm_class)
            if (
                self._batch_start_active
                and not self._app_closing
                and not (cancel_ev is not None and cancel_ev.is_set())
            ):
                self._focus_profile_tab_by_id(prof.id)
            self._poll_cdp_page_title(prof.id)
            self._refresh_all_ui()

            if (
                self._app_closing
                or not self._batch_start_active
                or (cancel_ev is not None and cancel_ev.is_set())
            ):
                _advance_after_profile(True)
                return

            load_msg = f"Mở hàng loạt ({step_num}/{total}): Đang chờ trang web '{prof.name}' tải hoàn tất..."
            self.dashboard_tab.set_sync_feedback(load_msg, state="info")

            def _on_loaded(res: tuple[bool, str]) -> None:
                ok_load, detail = res
                if ok_load:
                    self.append_log(f"[{prof.name}] Trang web đã tải hoàn tất ({detail}).")
                else:
                    self.append_log(f"[Cảnh báo] [{prof.name}] {detail}")
                self._poll_cdp_page_title(prof.id)
                _advance_after_profile(True)

            def _on_load_err(err: str) -> None:
                self.append_log(f"[Cảnh báo] [{prof.name}] Lỗi chờ tải trang: {err}")
                _advance_after_profile(True)

            self._run_worker(
                self._browser_manager.wait_for_profile_page_load,
                on_ok=_on_loaded,
                on_err=_on_load_err,
                profile=prof,
                timeout=30.0,
                cancel_event=cancel_ev,
            )

        def _on_start_err(err: str) -> None:
            self.append_log(f"[Lỗi] [{prof.name}] Không thể mở Chrome trong hàng loạt: {err}")
            self._remove_browser_tab(prof.id)
            self._refresh_all_ui()
            _advance_after_profile(False)

        self._run_worker(
            self._browser_manager.start_profile,
            on_ok=_on_started,
            on_err=_on_start_err,
            app_config=self._config,
            profile=prof,
        )

    def stop_profile(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        name = prof.name if prof else profile_id
        if profile_id in self._batch_start_queue:
            self._batch_start_queue = [p for p in self._batch_start_queue if p != profile_id]
        self._stopping_profiles.add(profile_id)
        self._recovering_profiles.discard(profile_id)
        self._renderer_fail_counts.pop(profile_id, None)
        self._remove_browser_tab(profile_id)

        def _done(_res=None) -> None:
            self._stopping_profiles.discard(profile_id)
            self.append_log(f"[{name}] Đã dừng profile và giải phóng proxy bridge.")
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self._stopping_profiles.discard(profile_id)
            self.append_log(f"[Lỗi] [{name}] Dừng profile lỗi: {err}")

        self._run_worker(
            self._browser_manager.stop_profile, on_ok=_done, on_err=_err, profile_id=profile_id
        )

    def stop_all_profiles(self) -> None:
        self._cancel_active_batches()
        all_ids = set(self._tabs_by_profile.keys()) | set(self._browser_manager.list_running_ids())
        self._stopping_profiles.update(all_ids)
        self._recovering_profiles.difference_update(all_ids)
        for pid in all_ids:
            self._renderer_fail_counts.pop(pid, None)
        for pid in list(self._tabs_by_profile.keys()):
            self._remove_browser_tab(pid)

        def _done(_res=None) -> None:
            self._stopping_profiles.difference_update(all_ids)
            self.append_log("Đã dừng tất cả các profile Chrome đang chạy.")
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self._stopping_profiles.difference_update(all_ids)
            self.append_log(f"[Lỗi] Dừng tất cả profile lỗi: {err}")

        self._run_worker(self._browser_manager.stop_all, on_ok=_done, on_err=_err)

    def _remove_browser_tab(self, profile_id: str) -> None:
        self._tab_page_titles.pop(profile_id, None)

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
        else:
            self._sync_portrait_dropdown()

    def _activate_profile_tab(self, index: int) -> None:
        if index < 0 or index >= self.tab_bar.count():
            self.show_dashboard()
            return
        pid = str(self.tab_bar.tabData(index) or "")
        if pid not in self._tabs_by_profile:
            self.show_dashboard()
            return
        self._set_home_active_visual(False)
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

    # --- Page Reload, Extension Reload & GitHub Pull (Status Banner + Activity Log, no blocking popups) ---

    def reload_profile_page(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        self._run_worker(
            self._browser_manager.reload_page,
            profile=prof,
            app_config=self._config,
        )

    def reload_single_extension(self, profile_id: str) -> None:
        prof = self._find_profile(profile_id)
        if prof is None:
            return
        self.append_log(f"[{prof.name}] Đang reload extension...")
        self.dashboard_tab.set_sync_feedback(
            f"[{prof.name}] Đang reload extension...", state="info"
        )

        def _done(res: tuple[bool, str]) -> None:
            ok, msg = res
            now_str = datetime.now().strftime("%H:%M:%S")
            prefix = "[OK]" if ok else "[Lỗi]"
            self.append_log(f"{prefix} [{prof.name}] {msg}")
            self.dashboard_tab.set_sync_feedback(
                f"[{now_str}] {prof.name}: {msg}", state="ok" if ok else "error"
            )
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self.append_log(f"[Lỗi] [{prof.name}] Reload extension thất bại: {err}")
            self.dashboard_tab.set_sync_feedback(
                f"[{prof.name}] Reload extension lỗi: {err}", state="error"
            )
            self._refresh_all_ui()

        self._run_worker(
            self._browser_manager.reload_extension,
            on_ok=_done,
            on_err=_err,
            app_config=self._config,
            profile=prof,
            source="reload_single",
        )

    def _run_batch_reload_worker(
        self,
        task_fn: Callable[
            [Callable[[str], None], Callable[[str, bool], None], Callable[[str], None]], Any
        ],
        *,
        on_ok: Callable[[Any], None],
        on_err: Callable[[str], None],
    ) -> _BatchReloadWorker:
        worker = _BatchReloadWorker(task_fn, parent=self)
        self._batch_reload_workers.add(worker)

        def _cleanup() -> None:
            self._batch_reload_workers.discard(worker)
            worker.deleteLater()

        worker.step_progress.connect(
            lambda msg: self.dashboard_tab.set_sync_feedback(msg, state="info")
        )
        worker.wake_profile.connect(self._set_profile_wake_from_worker)
        worker.focus_profile.connect(self._focus_profile_tab_by_id)
        worker.finished_ok.connect(on_ok)
        worker.failed.connect(on_err)
        worker.finished.connect(_cleanup)
        worker.start()
        return worker

    def reload_all_extensions(self) -> None:
        running = self._browser_manager.list_running_ids()
        if not running:
            msg = "Hiện chưa có profile nào đang chạy để reload extension."
            self.append_log(msg)
            self.dashboard_tab.set_sync_feedback(msg, state="info")
            return

        cancel_ev = threading.Event()
        self._batch_reload_cancel = cancel_ev
        delay_s = int(self._config.batch_delay_seconds)
        self.dashboard_tab.set_reload_all_busy(True)
        init_msg = (
            f"Đang reload lần lượt {len(running)} profile đang chạy "
            f"(hiển thị tab đang tải, chờ tải xong + {delay_s}s mỗi profile rồi về Tổng quan)..."
        )
        self.dashboard_tab.set_sync_feedback(init_msg, state="info")
        self.append_log(init_msg)

        def _task(
            progress_cb: Callable[[str], None],
            wake_cb: Callable[[str, bool], None],
            focus_cb: Callable[[str], None],
        ) -> dict[str, tuple[bool, str]]:
            return self._browser_manager.reload_all_extensions(
                self._config,
                source="reload_all",
                delay_seconds=delay_s,
                progress_cb=progress_cb,
                wake_cb=wake_cb,
                focus_cb=focus_cb,
                cancel_event=cancel_ev,
            )

        def _done(results: dict[str, tuple[bool, str]]) -> None:
            self.dashboard_tab.set_reload_all_busy(False)
            if self._batch_reload_cancel is cancel_ev:
                self._batch_reload_cancel = None
            ok_cnt = sum(1 for ok, _ in results.values() if ok)
            total = len(results)
            now_str = datetime.now().strftime("%H:%M:%S")
            if cancel_ev.is_set():
                summary = f"Đã hủy Reload All ({ok_cnt}/{total} profile đã reload)."
                self.append_log(summary)
                self.dashboard_tab.set_sync_feedback(summary, state="info")
            else:
                summary = (
                    f"Hoàn tất reload extension: {ok_cnt}/{total} profile thành công ({now_str})."
                )
                self.append_log(summary)
                failed_lines = [msg for ok, msg in results.values() if not ok]
                for err_line in failed_lines:
                    self.append_log(f"  [Lỗi reload] {err_line}")
                self.dashboard_tab.set_sync_feedback(
                    summary, state="error" if failed_lines else "ok"
                )
            if not self._app_closing:
                self.show_dashboard()
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self.dashboard_tab.set_reload_all_busy(False)
            if self._batch_reload_cancel is cancel_ev:
                self._batch_reload_cancel = None
            self.dashboard_tab.set_sync_feedback(f"Reload All lỗi: {err}", state="error")
            self.append_log(f"[Lỗi] Reload All thất bại: {err}")
            if not self._app_closing:
                self.show_dashboard()
            self._refresh_all_ui()

        self._run_batch_reload_worker(_task, on_ok=_done, on_err=_err)

    def pull_github_and_reload_all(self) -> None:
        if not self._config.extension.github_repo_url.strip():
            QMessageBox.information(
                self,
                "Chưa cấu hình GitHub",
                "Vui lòng vào Cài đặt → Extension & Private GitHub để nhập URL repo và GitHub Token (PAT).",
            )
            self.open_settings_dialog()
            return

        cancel_ev = threading.Event()
        self._batch_reload_cancel = cancel_ev
        delay_s = int(self._config.batch_delay_seconds)
        self.dashboard_tab.set_pull_busy(True)
        self.dashboard_tab.set_sync_feedback(
            "Đang kết nối GitHub & kéo phiên bản extension mới nhất...", state="info"
        )
        self.append_log("Đang pull phiên bản extension mới nhất từ GitHub...")

        def _task(
            progress_cb: Callable[[str], None],
            wake_cb: Callable[[str, bool], None],
            focus_cb: Callable[[str], None],
        ) -> tuple[SyncResult, dict[str, tuple[bool, str]]]:
            sync_res = GitHubExtensionSync.sync(self._config.extension)
            reload_res: dict[str, tuple[bool, str]] = {}
            if sync_res.ok and self._browser_manager.list_running_ids() and not cancel_ev.is_set():
                reload_res = self._browser_manager.reload_all_extensions(
                    self._config,
                    source="pull_and_reload",
                    git_changed=sync_res.changed,
                    old_commit=sync_res.old_commit,
                    new_commit=sync_res.new_commit,
                    commit_message=sync_res.commit_message,
                    delay_seconds=delay_s,
                    progress_cb=progress_cb,
                    wake_cb=wake_cb,
                    focus_cb=focus_cb,
                    cancel_event=cancel_ev,
                )
            return sync_res, reload_res

        def _done(payload: tuple[SyncResult, dict[str, tuple[bool, str]]]) -> None:
            self.dashboard_tab.set_pull_busy(False)
            if self._batch_reload_cancel is cancel_ev:
                self._batch_reload_cancel = None
            sync_res, reload_res = payload
            now_str = datetime.now().strftime("%H:%M:%S")
            for line in sync_res.logs:
                self.append_log(f"  [git] {line}")

            if not sync_res.ok:
                err_txt = sync_res.error or "Không rõ nguyên nhân."
                self.append_log(f"[Lỗi] Pull GitHub thất bại: {err_txt}")
                self.dashboard_tab.set_sync_feedback(
                    f"Pull thất bại lúc {now_str}: {err_txt}", state="error"
                )
                if not self._app_closing:
                    self.show_dashboard()
                self._refresh_all_ui()
                return

            info = sync_res.extension_info
            ver_txt = f"{info.name} v{info.version}" if info and info.valid else "Extension"
            if sync_res.changed and sync_res.old_commit:
                git_status = f"Đã cập nhật mới: {sync_res.old_commit} → {sync_res.new_commit}"
            elif sync_res.changed:
                git_status = f"Đã tải bản mới: {sync_res.new_commit}"
            else:
                git_status = f"Đã ở phiên bản mới nhất ({sync_res.new_commit})"

            failed_reloads: list[str] = []
            banner_txt = f"[{now_str}] {ver_txt} · {git_status}"
            if reload_res:
                ok_cnt = sum(1 for ok, _ in reload_res.values() if ok)
                banner_txt += f" · Reload {ok_cnt}/{len(reload_res)}"
                failed_reloads = [msg for ok, msg in reload_res.values() if not ok]
                for err_line in failed_reloads:
                    self.append_log(f"  [Lỗi reload] {err_line}")
            else:
                banner_txt += " · Chưa có profile đang chạy"

            if sync_res.commit_message:
                self.append_log(f"  [commit] {sync_res.commit_message}")
            if cancel_ev.is_set():
                banner_txt += " (đã hủy giữa chừng)"

            self.append_log(f"[OK] {banner_txt}")
            self.dashboard_tab.set_sync_feedback(
                banner_txt,
                state="info" if cancel_ev.is_set() else ("error" if failed_reloads else "ok"),
            )
            if reload_res and not self._app_closing:
                self.show_dashboard()
            self._refresh_all_ui()

        def _err(err: str) -> None:
            self.dashboard_tab.set_pull_busy(False)
            if self._batch_reload_cancel is cancel_ev:
                self._batch_reload_cancel = None
            self.dashboard_tab.set_sync_feedback(f"Pull & Reload lỗi: {err}", state="error")
            self.append_log(f"[Lỗi] Pull & Reload thất bại: {err}")
            if not self._app_closing:
                self.show_dashboard()
            self._refresh_all_ui()

        self._run_batch_reload_worker(_task, on_ok=_done, on_err=_err)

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

    # --- 1-Click Self-Updater (Public GitHub Releases) ---

    def check_for_app_update(self, *, silent: bool = False) -> None:
        """Check GitHub Releases 'latest' for a newer packaged build."""
        if not silent:
            self.append_log("Đang kiểm tra bản cập nhật mới từ GitHub Releases...")

        def _on_checked(info: UpdateInfo) -> None:
            if info.error:
                if not silent:
                    self.append_log(f"[Cập nhật] {info.error}")
                    QMessageBox.warning(self, "Kiểm tra cập nhật", info.error)
                return

            if info.available:
                self._available_update = info
                self.dashboard_tab.set_update_available(info)
                self.append_log(
                    f"[Cập nhật] Có phiên bản mới: v{info.latest_version} ({info.latest_commit}) "
                    f"cho {info.asset_key}."
                )
                if not silent:
                    size_mb = f" ({info.size_bytes / (1024 * 1024):.1f} MB)" if info.size_bytes else ""
                    detail = f"\nThay đổi: {info.changelog}" if info.changelog else ""
                    reply = QMessageBox.question(
                        self,
                        "Có bản cập nhật mới",
                        f"Phiên bản hiện tại: {current_build_label()}\n"
                        f"Phiên bản mới: v{info.latest_version} ({info.latest_commit}){size_mb}"
                        f"{detail}\n\n"
                        "Bạn có muốn tải và cập nhật ngay bằng 1 click không?\n"
                        "(Toàn bộ 10 profile, proxy & cấu hình được giữ nguyên 100%.)",
                    )
                    if reply == QMessageBox.StandardButton.Yes:
                        self.start_one_click_update(info)
            else:
                self._available_update = None
                self.dashboard_tab.set_update_available(None)
                if not silent:
                    QMessageBox.information(
                        self,
                        "Đã là phiên bản mới nhất",
                        f"Bạn đang sử dụng phiên bản mới nhất: {current_build_label()}.",
                    )

        def _on_err(err: str) -> None:
            if not silent:
                QMessageBox.warning(self, "Kiểm tra cập nhật", f"Không thể kiểm tra cập nhật:\n{err}")

        self._run_worker(check_for_update, on_ok=_on_checked, on_err=_on_err)

    def start_one_click_update(self, info: UpdateInfo | None = None) -> None:
        """Download, verify SHA-256, stage, replace install dir, and relaunch the updated app."""
        target = info or self._available_update
        if target is None or not target.download_url:
            self.check_for_app_update(silent=False)
            return

        install_dir = get_install_dir()
        if install_dir is None:
            QMessageBox.information(
                self,
                "Đang chạy từ mã nguồn",
                "Bạn đang chạy chương trình từ mã nguồn Python (chế độ dev).\n"
                "Hãy dùng lệnh `git pull` để cập nhật, hoặc tải bản đóng gói từ GitHub Releases.",
            )
            return

        running_cnt = len(self._browser_manager.list_running_ids())
        extra_note = (
            f"\nHiện có {running_cnt} tab Chrome đang mở — chương trình sẽ đóng tạm để cập nhật."
            if running_cnt > 0
            else ""
        )
        reply = QMessageBox.question(
            self,
            "Xác nhận cập nhật 1-Click",
            f"Cập nhật lên v{target.latest_version} ({target.latest_commit})?\n"
            f"Thư mục cài đặt: {install_dir}{extra_note}\n\n"
            "Sau khi tải xong, ứng dụng sẽ tự đóng, thay bản mới và tự khởi động lại.",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.dashboard_tab.set_update_busy(True)
        progress = QProgressDialog(
            f"Đang tải {target.asset_name}...", None, 0, 100, self
        )
        progress.setWindowTitle("Đang cập nhật Chrome Multi-Profile")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setMinimumWidth(420)
        progress.setValue(2)
        progress.show()

        worker = _UpdateDownloadWorker(target, parent=self)
        self._update_dl_worker = worker

        def _on_progress(msg: str, pct: int) -> None:
            progress.setLabelText(msg)
            progress.setValue(max(0, min(100, pct)))

        def _on_staged(staged_dir) -> None:
            progress.setLabelText("Đang đóng ứng dụng để áp dụng bản mới...")
            progress.setValue(100)
            progress.close()
            self.dashboard_tab.set_update_busy(False)
            try:
                self._app_closing = True
                self._cancel_active_batches()
                self._tick_timer.stop()
                for pid in list(self._tabs_by_profile.keys()):
                    self._remove_browser_tab(pid)
                self._browser_manager.stop_all()
                self._proxy_manager.shutdown()
                launch_updater_and_replace(staged_dir, install_dir)
                app = QApplication.instance()
                if app is not None:
                    app.quit()
                QTimer.singleShot(150, lambda: os._exit(0))
            except Exception as exc:
                self._app_closing = False
                self._tick_timer.start()
                self.append_log(f"[Lỗi] Không thể khởi chạy trình cập nhật: {exc}")
                QMessageBox.critical(
                    self, "Lỗi cập nhật", f"Không thể khởi chạy trình thay thế bản mới:\n{exc}"
                )

        def _on_failed(err: str) -> None:
            progress.close()
            self.dashboard_tab.set_update_busy(False)
            self.append_log(f"[Lỗi] Tải bản cập nhật thất bại: {err}")
            QMessageBox.warning(self, "Cập nhật thất bại", err)

        worker.progress_changed.connect(_on_progress)
        worker.staged_ok.connect(_on_staged)
        worker.failed.connect(_on_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    # --- Shutdown ---

    def closeEvent(self, event: QCloseEvent) -> None:
        self._app_closing = True
        self._cancel_active_batches()
        self._tick_timer.stop()
        for pid in list(self._tabs_by_profile.keys()):
            self._remove_browser_tab(pid)
        self._browser_manager.stop_all()
        self._proxy_manager.shutdown()
        super().closeEvent(event)
