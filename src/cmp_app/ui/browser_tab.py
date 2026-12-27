"""Streamlined embedded Chrome tab widget optimized for narrow/portrait screens."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.embedder.base import WindowEmbedder
from cmp_app.models import ProfileConfig
from cmp_app.proxy.bridge import BridgeStats
from cmp_app.ui.icons import get_icon


class _NativeHostCanvas(QWidget):
    """Native OS container widget that receives the reparented Chrome window."""

    resized = Signal(int, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors, False)
        self.setStyleSheet("background-color: #0B1120;")

    def physical_size(self) -> tuple[int, int]:
        dpr = self.devicePixelRatioF() or 1.0
        return max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        w, h = self.physical_size()
        self.resized.emit(w, h)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        w, h = self.physical_size()
        self.resized.emit(w, h)


class EmbeddedBrowserTab(QWidget):
    """Represents one running Chrome App-Mode profile embedded inside a QTabWidget tab."""

    reload_page_requested = Signal(str)
    reload_extension_requested = Signal(str)
    check_proxy_requested = Signal(str)
    edit_proxy_requested = Signal(str)
    stop_profile_requested = Signal(str)
    log_message = Signal(str)

    def __init__(
        self,
        profile: ProfileConfig,
        embedder: WindowEmbedder,
        auto_embed: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._profile = profile
        self._embedder = embedder
        self._auto_embed = auto_embed and embedder.is_available()

        self._chrome_pid: int = 0
        self._wm_class: str = ""
        self._browser_win_id: int = 0
        self._is_embedded: bool = False
        self._is_active_tab: bool = True
        self._poll_attempts: int = 0
        self._last_stats_text: str = ""

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(250)
        self._poll_timer.timeout.connect(self._poll_for_chrome_window)

        self._build_ui()

    @property
    def profile_id(self) -> str:
        return self._profile.id

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Ultra-compact 38px tab strip (fits smoothly down to 360px portrait width) ---
        bar = QFrame()
        bar.setProperty("role", "tab_toolbar")
        bar.setFixedHeight(38)
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(8, 4, 8, 4)
        bar_layout.setSpacing(6)

        self.dot_label = QLabel("●")
        self.dot_label.setStyleSheet(f"color: {self._profile.color_tag}; font-size: 13px;")
        bar_layout.addWidget(self.dot_label)

        self.name_label = QLabel(self._profile.name)
        self.name_label.setStyleSheet("font-weight: 600;")
        self.name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.name_label.setMinimumWidth(40)
        bar_layout.addWidget(self.name_label, 1)

        proxy_tag = (
            self._profile.proxy.proxy_type.label
            if self._profile.proxy.is_active()
            else "Direct"
        )
        self.proxy_badge = QLabel(proxy_tag)
        self.proxy_badge.setProperty("role", "badge")
        self.proxy_badge.setToolTip(self._profile.proxy.display_summary())
        bar_layout.addWidget(self.proxy_badge)

        # Compact primary controls: F5 Page Reload | Reload Ext | More Menu
        self.reload_page_btn = QPushButton()
        self.reload_page_btn.setIcon(get_icon("reload_page", size=14))
        self.reload_page_btn.setIconSize(QSize(14, 14))
        self.reload_page_btn.setProperty("iconOnly", "true")
        self.reload_page_btn.setFixedSize(30, 28)
        self.reload_page_btn.setToolTip("Tải lại trang web (F5)")
        self.reload_page_btn.clicked.connect(
            lambda: self.reload_page_requested.emit(self._profile.id)
        )
        bar_layout.addWidget(self.reload_page_btn)

        self.reload_ext_btn = QPushButton("Reload Ext")
        self.reload_ext_btn.setIcon(get_icon("refresh", size=14))
        self.reload_ext_btn.setIconSize(QSize(14, 14))
        self.reload_ext_btn.setProperty("compact", "true")
        self.reload_ext_btn.setFixedSize(100, 28)
        self.reload_ext_btn.setToolTip("Reload Extension cho riêng profile này")
        self.reload_ext_btn.clicked.connect(
            lambda: self.reload_extension_requested.emit(self._profile.id)
        )
        bar_layout.addWidget(self.reload_ext_btn)

        self.more_btn = QPushButton()
        self.more_btn.setIcon(get_icon("more", size=15))
        self.more_btn.setIconSize(QSize(15, 15))
        self.more_btn.setProperty("iconOnly", "true")
        self.more_btn.setFixedSize(30, 28)
        self.more_btn.setToolTip("Tùy chọn Proxy, Check IP & Cửa sổ")
        self.more_btn.clicked.connect(self._open_tab_menu)
        bar_layout.addWidget(self.more_btn)

        root.addWidget(bar)

        # --- Stacked viewport: Placeholder / Native Host Canvas ---
        self._viewport_host = QWidget()
        self._stack = QStackedLayout(self._viewport_host)
        self._stack.setContentsMargins(0, 0, 0, 0)

        placeholder = QWidget()
        placeholder.setStyleSheet("background-color: #0B1120;")
        ph_layout = QVBoxLayout(placeholder)
        ph_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_layout.setContentsMargins(16, 16, 16, 16)
        ph_layout.setSpacing(12)

        self.status_title = QLabel(f"Đang khởi chạy Chrome cho {self._profile.name}...")
        self.status_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_title.setWordWrap(True)
        self.status_title.setStyleSheet("font-size: 14px; font-weight: 600; color: #E2E8F0;")
        ph_layout.addWidget(self.status_title)

        self.status_subtitle = QLabel(
            "Trang web sẽ tự động được nhúng vào khung này ngay khi Chrome sẵn sàng."
        )
        self.status_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_subtitle.setWordWrap(True)
        self.status_subtitle.setProperty("role", "muted")
        ph_layout.addWidget(self.status_subtitle)

        self.reattach_big_btn = QPushButton("Gắn cửa sổ Chrome lại vào Tab")
        self.reattach_big_btn.setIcon(get_icon("dock", size=15))
        self.reattach_big_btn.setIconSize(QSize(15, 15))
        self.reattach_big_btn.setProperty("variant", "primary")
        self.reattach_big_btn.setFixedHeight(34)
        self.reattach_big_btn.setVisible(False)
        self.reattach_big_btn.clicked.connect(self.reattach)
        ph_layout.addWidget(self.reattach_big_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self._canvas = _NativeHostCanvas()
        self._canvas.resized.connect(self._on_canvas_resized)

        self._stack.addWidget(placeholder)
        self._stack.addWidget(self._canvas)
        self._stack.setCurrentIndex(0)

        root.addWidget(self._viewport_host, 1)

    def _open_tab_menu(self) -> None:
        menu = QMenu(self)

        act_ip = QAction(get_icon("globe", size=14), "Kiểm tra IP (Check IP)", menu)
        act_ip.triggered.connect(lambda: self.check_proxy_requested.emit(self._profile.id))
        menu.addAction(act_ip)

        act_proxy = QAction(get_icon("sliders", size=14), "Sửa / Đổi Proxy nóng...", menu)
        act_proxy.triggered.connect(lambda: self.edit_proxy_requested.emit(self._profile.id))
        menu.addAction(act_proxy)

        if self._embedder.is_available():
            if self._is_embedded:
                act_dock = QAction(get_icon("detach", size=14), "Tách ra cửa sổ nổi", menu)
                act_dock.triggered.connect(self.detach)
            else:
                act_dock = QAction(get_icon("dock", size=14), "Gắn cửa sổ vào Tab", menu)
                act_dock.triggered.connect(self.reattach)
            menu.addAction(act_dock)

        menu.addSeparator()
        info_txt = self._profile.proxy.display_summary()
        if self._last_stats_text:
            info_txt = f"{info_txt} ({self._last_stats_text})"
        act_info = QAction(info_txt, menu)
        act_info.setEnabled(False)
        menu.addAction(act_info)

        pos = self.more_btn.mapToGlobal(QPoint(0, self.more_btn.height() + 2))
        menu.exec(pos)

    def update_profile_info(self, profile: ProfileConfig) -> None:
        self._profile = profile
        self.dot_label.setStyleSheet(f"color: {profile.color_tag}; font-size: 13px;")
        self.name_label.setText(profile.name)
        proxy_tag = profile.proxy.proxy_type.label if profile.proxy.is_active() else "Direct"
        self.proxy_badge.setText(proxy_tag)
        self.proxy_badge.setToolTip(profile.proxy.display_summary())

    def update_proxy_stats(self, stats: BridgeStats | None) -> None:
        if stats is None:
            self._last_stats_text = ""
            return
        kb_down = stats.bytes_received / 1024.0
        kb_up = stats.bytes_sent / 1024.0
        self._last_stats_text = f"Conn: {stats.active_connections} · ↓{kb_down:.0f}KB ↑{kb_up:.0f}KB"
        self.proxy_badge.setToolTip(
            f"{self._profile.proxy.display_summary()}\n{self._last_stats_text}"
        )

    def attach_process(self, pid: int, wm_class: str = "") -> None:
        self._chrome_pid = pid
        self._wm_class = wm_class
        self._poll_attempts = 0
        if self._auto_embed:
            self.status_title.setText(f"Đang nhúng cửa sổ Chrome (PID {pid}) vào tab...")
            self._poll_timer.start()
        else:
            self.status_title.setText(f"Chrome đang chạy ở chế độ cửa sổ nổi (PID {pid})")
            self.status_subtitle.setText(
                "Bấm nút Reload Ext hoặc menu ⋯ phía trên để quản lý profile này."
            )
            if self._embedder.is_available():
                self.reattach_big_btn.setVisible(True)

    def _poll_for_chrome_window(self) -> None:
        self._poll_attempts += 1
        win_id = self._embedder.find_browser_window(self._chrome_pid, self._wm_class)
        if win_id:
            self._poll_timer.stop()
            self._browser_win_id = win_id
            self._perform_embed()
            return

        if self._poll_attempts >= 48:  # ~12 seconds
            self._poll_timer.stop()
            self.status_title.setText(
                f"Chrome đang chạy ở cửa sổ riêng (PID {self._chrome_pid})"
            )
            self.status_subtitle.setText(
                "Không thể tự động bắt cửa sổ Chrome để nhúng. "
                "Bạn có thể bấm nút bên dưới để thử gắn lại."
            )
            self.reattach_big_btn.setVisible(self._embedder.is_available())
            self.log_message.emit(
                f"[{self._profile.name}] Không bắt được window handle để nhúng tự động (chạy cửa sổ nổi)."
            )

    def _perform_embed(self) -> None:
        if not self._browser_win_id:
            return
        self._stack.setCurrentIndex(1)
        container_id = int(self._canvas.winId())
        w, h = self._canvas.physical_size()
        ok = self._embedder.embed(self._browser_win_id, container_id, w, h)
        if ok:
            self._is_embedded = True
            self.reattach_big_btn.setVisible(False)
            self._embedder.set_visible(self._browser_win_id, self._is_active_tab)
            if self._is_active_tab:
                self._embedder.focus(self._browser_win_id)
            self.log_message.emit(
                f"[{self._profile.name}] Đã nhúng cửa sổ Chrome (App Mode) vào Tab thành công."
            )
        else:
            self._is_embedded = False
            self._stack.setCurrentIndex(0)
            self.status_title.setText("Chrome đang chạy ở chế độ cửa sổ nổi")
            self.reattach_big_btn.setVisible(True)

    def _on_canvas_resized(self, width: int, height: int) -> None:
        if self._is_embedded and self._browser_win_id:
            self._embedder.resize(self._browser_win_id, width, height)

    def set_tab_active(self, active: bool) -> None:
        self._is_active_tab = active
        if self._is_embedded and self._browser_win_id:
            self._embedder.set_visible(self._browser_win_id, active)
            if active:
                w, h = self._canvas.physical_size()
                self._embedder.resize(self._browser_win_id, w, h)
                self._embedder.focus(self._browser_win_id)

    def detach(self) -> None:
        self._poll_timer.stop()
        if self._is_embedded and self._browser_win_id:
            self._embedder.detach(self._browser_win_id)
        self._is_embedded = False
        self._stack.setCurrentIndex(0)
        self.status_title.setText(f"{self._profile.name} đang ở chế độ cửa sổ nổi")
        self.status_subtitle.setText(
            "Bấm nút bên dưới bất cứ lúc nào để gắn lại cửa sổ Chrome vào tab này."
        )
        self.reattach_big_btn.setVisible(self._embedder.is_available())

    def reattach(self) -> None:
        if not self._embedder.is_available():
            return
        if not self._browser_win_id or not self._embedder.is_window_alive(self._browser_win_id):
            found = self._embedder.find_browser_window(self._chrome_pid, self._wm_class)
            if found:
                self._browser_win_id = found
        if self._browser_win_id:
            self._perform_embed()
        else:
            self.log_message.emit(
                f"[{self._profile.name}] Không tìm thấy cửa sổ Chrome để gắn lại."
            )

    def cleanup(self) -> None:
        self._poll_timer.stop()
        if self._is_embedded and self._browser_win_id:
            try:
                self._embedder.detach(self._browser_win_id)
            except Exception:
                pass
        self._is_embedded = False
        self._browser_win_id = 0
