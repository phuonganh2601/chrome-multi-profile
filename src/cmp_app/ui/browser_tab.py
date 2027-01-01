"""Pure-web embedded Chrome tab widget (zero internal toolbar, auto-crops Chrome App-Mode titlebar)."""

from __future__ import annotations

import sys

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.embedder.base import WindowEmbedder
from cmp_app.models import ProfileConfig
from cmp_app.proxy.bridge import BridgeStats
from cmp_app.ui.icons import get_icon


class _NativeHostCanvas(QWidget):
    """Native OS container widget that receives and clips the reparented Chrome window."""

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
    """Represents one running Chrome App-Mode profile displaying 100% web content inside a tab."""

    embedded_ready = Signal(str)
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
        self._recovery_wake: bool = False
        self._poll_attempts: int = 0
        self._top_crop_px: int = 0
        self._last_stats_text: str = ""

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(250)
        self._poll_timer.timeout.connect(self._poll_for_chrome_window)

        self._build_ui()

    @property
    def profile_id(self) -> str:
        return self._profile.id

    @property
    def profile(self) -> ProfileConfig:
        return self._profile

    @property
    def is_embedded(self) -> bool:
        return self._is_embedded

    @property
    def last_stats_text(self) -> str:
        return self._last_stats_text

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Full-area stacked viewport: Placeholder / Native Host Canvas (0px toolbar) ---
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
            "Trang web sẽ tự động được nhúng toàn khung ngay khi Chrome sẵn sàng.\n"
            "(Chuột phải vào tên tab để F5, Reload Ext, Check IP hoặc Đổi Proxy)"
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

    def update_profile_info(self, profile: ProfileConfig) -> None:
        self._profile = profile

    def update_proxy_stats(self, stats: BridgeStats | None) -> None:
        if stats is None:
            self._last_stats_text = ""
            return
        kb_down = stats.bytes_received / 1024.0
        kb_up = stats.bytes_sent / 1024.0
        self._last_stats_text = f"Conn: {stats.active_connections} · ↓{kb_down:.0f}KB ↑{kb_up:.0f}KB"

    def get_window_title(self) -> str:
        """Read Chrome's live native window title (page title) if window handle is known."""
        if not self._browser_win_id:
            return ""
        return self._embedder.get_window_title(self._browser_win_id)

    def set_top_crop(self, top_crop_px: int) -> None:
        """Update the cropped Chrome App-Mode titlebar height and immediately re-fit."""
        crop = max(0, min(120, int(top_crop_px)))
        # On Windows, Chrome App Mode always draws an internal titlebar (~28-64px);
        # ignore premature 0px readings from hidden/not-yet-laid-out windows.
        if sys.platform == "win32" and crop < 16 and self._top_crop_px >= 16:
            return
        if crop == self._top_crop_px:
            return
        self._top_crop_px = crop
        if self._is_embedded and self._browser_win_id:
            w, h = self._canvas.physical_size()
            self._embedder.resize(self._browser_win_id, w, h, top_crop=crop)

    def _enforce_embedded_geometry(self) -> None:
        """Re-apply frameless style & exact top_crop after Chrome finishes async frame setup."""
        if not self._is_embedded or not self._browser_win_id:
            return
        detected = self._embedder.detect_top_inset(self._browser_win_id)
        if detected >= 16:
            self._top_crop_px = detected
        w, h = self._canvas.physical_size()
        self._embedder.resize(self._browser_win_id, w, h, top_crop=self._top_crop_px or None)

    def show_crash_recovering(self, title: str, subtitle: str = "") -> None:
        """Detach stale crashed window handle and show a clear in-tab recovery status."""
        self._poll_timer.stop()
        if self._is_embedded and self._browser_win_id:
            try:
                self._embedder.detach(self._browser_win_id)
            except Exception:
                pass
        self._is_embedded = False
        self._browser_win_id = 0
        self._chrome_pid = 0
        self._stack.setCurrentIndex(0)
        self.reattach_big_btn.setVisible(False)
        self.status_title.setText(title)
        self.status_subtitle.setText(
            subtitle
            or "Hệ thống sẽ tự khởi động lại Chrome, tải lại trang và gửi tín hiệu cho Extension."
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
                "Chuột phải vào tên tab để F5, Reload Ext, Check IP hoặc Đổi Proxy."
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
        dpr = self._canvas.devicePixelRatioF() or 1.0
        # On Windows, Chrome App Mode draws a ~32 logical px custom titlebar inside its client rect;
        # Win32WindowEmbedder measures exact offset if available, then CDP calibrates pixel-perfectly.
        initial_crop = self._top_crop_px
        if initial_crop == 0 and sys.platform == "win32":
            initial_crop = int(round(32 * dpr))

        ok = self._embedder.embed(
            self._browser_win_id,
            container_id,
            w,
            h,
            top_crop=initial_crop,
            visible=self._is_active_tab,
        )
        if ok:
            self._is_embedded = True
            self._top_crop_px = initial_crop
            self.reattach_big_btn.setVisible(False)
            self._embedder.set_visible(self._browser_win_id, self._is_active_tab)
            if not self._is_active_tab and self._recovery_wake:
                # Keep restarted hidden tab unthrottled until initial load + crash signal complete
                self._embedder.set_background_wake(self._browser_win_id, True)
            if self._is_active_tab:
                self._embedder.focus(self._browser_win_id)
            self.log_message.emit(
                f"[{self._profile.name}] Đã nhúng cửa sổ Chrome (App Mode toàn khung) vào Tab."
            )
            self.embedded_ready.emit(self._profile.id)
            # Re-verify frameless style & crop after Chrome finishes its initial async paint
            QTimer.singleShot(350, self._enforce_embedded_geometry)
            QTimer.singleShot(1200, self._enforce_embedded_geometry)
        else:
            self._is_embedded = False
            self._stack.setCurrentIndex(0)
            self.status_title.setText("Chrome đang chạy ở chế độ cửa sổ nổi")
            self.reattach_big_btn.setVisible(True)

    def _on_canvas_resized(self, width: int, height: int) -> None:
        if self._is_embedded and self._browser_win_id:
            self._embedder.resize(self._browser_win_id, width, height)

    def set_tab_active(self, active: bool, *, focus: bool = True) -> None:
        self._is_active_tab = active
        if self._is_embedded and self._browser_win_id:
            self._embedder.set_visible(self._browser_win_id, active)
            if active:
                self._enforce_embedded_geometry()
                if focus:
                    self._embedder.focus(self._browser_win_id)
            elif self._recovery_wake:
                self._embedder.set_background_wake(self._browser_win_id, True)

    def set_recovery_wake(self, waking: bool) -> None:
        """Temporarily wake a hidden embedded Chrome window invisibly so crash reload finishes fast."""
        self._recovery_wake = bool(waking)
        if not self._is_embedded or not self._browser_win_id:
            return
        if self._is_active_tab:
            return
        if self._recovery_wake:
            self._embedder.set_background_wake(self._browser_win_id, True)
        else:
            self._embedder.set_visible(self._browser_win_id, False)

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
