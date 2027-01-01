"""Floating overlay Profile Sidebar drawer that opens on top of embedded Chrome windows."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.process_manager import ProfileStatus
from cmp_app.constants import MAX_PROFILES
from cmp_app.models import ProfileConfig
from cmp_app.ui.icons import get_icon

_STATUS_COLORS = {
    ProfileStatus.RUNNING: "#10B981",
    ProfileStatus.STARTING: "#F59E0B",
    ProfileStatus.STOPPED: "#64748B",
    ProfileStatus.ERROR: "#EF4444",
}

_STATUS_TEXT = {
    ProfileStatus.RUNNING: "Đang chạy",
    ProfileStatus.STARTING: "Đang mở...",
    ProfileStatus.STOPPED: "Đã dừng",
    ProfileStatus.ERROR: "Lỗi",
}


class ProfileCardWidget(QFrame):
    """Compact interactive card for a single Chrome profile inside the overlay drawer."""

    start_or_focus_clicked = Signal(str)
    stop_clicked = Signal(str)
    reload_ext_clicked = Signal(str)
    duplicate_clicked = Signal(str)
    edit_clicked = Signal(str)
    delete_clicked = Signal(str)

    def __init__(
        self,
        profile: ProfileConfig,
        status: ProfileStatus,
        *,
        can_duplicate: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.profile = profile
        self.status = status
        self._can_duplicate = can_duplicate
        self.setProperty("role", "card")
        self._build_ui()

    def _make_icon_button(
        self, icon_name: str, tooltip: str, *, variant: str = "", color: str = "#F8FAFC"
    ) -> QPushButton:
        btn = QPushButton()
        btn.setIcon(get_icon(icon_name, color=color, size=15))
        btn.setIconSize(QSize(15, 15))
        btn.setProperty("iconOnly", "true")
        if variant:
            btn.setProperty("variant", variant)
        btn.setFixedSize(34, 34)
        btn.setToolTip(tooltip)
        return btn

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {_STATUS_COLORS[self.status]}; font-size: 13px;")
        dot.setToolTip(_STATUS_TEXT[self.status])
        top.addWidget(dot)

        name_lbl = QLabel(self.profile.name)
        name_lbl.setStyleSheet("font-weight: 600; font-size: 13px;")
        top.addWidget(name_lbl, 1)

        color_chip = QLabel(" ")
        color_chip.setFixedSize(10, 10)
        color_chip.setStyleSheet(
            f"background-color: {self.profile.color_tag}; border-radius: 5px;"
        )
        top.addWidget(color_chip)
        layout.addLayout(top)

        proxy_lbl = QLabel(self.profile.proxy.display_summary())
        proxy_lbl.setProperty("role", "muted")
        proxy_lbl.setWordWrap(True)
        layout.addWidget(proxy_lbl)

        btns = QHBoxLayout()
        btns.setSpacing(6)

        is_running = self.status == ProfileStatus.RUNNING
        is_starting = self.status == ProfileStatus.STARTING

        open_btn = QPushButton("Xem Tab" if is_running else "Mở")
        open_btn.setIcon(get_icon("tab" if is_running else "play", size=14))
        open_btn.setIconSize(QSize(14, 14))
        open_btn.setFixedHeight(34)
        open_btn.setProperty("variant", "success" if is_running else "primary")
        open_btn.setEnabled(not is_starting)
        open_btn.clicked.connect(lambda: self.start_or_focus_clicked.emit(self.profile.id))
        btns.addWidget(open_btn, 1)

        reload_btn = self._make_icon_button(
            "refresh",
            "Reload Extension cho riêng profile này",
            color="#F8FAFC" if is_running else "#64748B",
        )
        reload_btn.setEnabled(is_running)
        reload_btn.clicked.connect(lambda: self.reload_ext_clicked.emit(self.profile.id))
        btns.addWidget(reload_btn)

        dup_btn = self._make_icon_button(
            "copy",
            "Sao chép Profile để sửa nhanh"
            if self._can_duplicate
            else f"Đã đạt giới hạn tối đa {MAX_PROFILES} profile",
            color="#F8FAFC" if self._can_duplicate else "#64748B",
        )
        dup_btn.setEnabled(self._can_duplicate)
        dup_btn.clicked.connect(lambda: self.duplicate_clicked.emit(self.profile.id))
        btns.addWidget(dup_btn)

        edit_btn = self._make_icon_button("sliders", "Chỉnh sửa Profile / Proxy")
        edit_btn.clicked.connect(lambda: self.edit_clicked.emit(self.profile.id))
        btns.addWidget(edit_btn)

        if is_running or is_starting:
            stop_btn = self._make_icon_button("stop", "Đóng Profile", variant="danger")
            stop_btn.clicked.connect(lambda: self.stop_clicked.emit(self.profile.id))
            btns.addWidget(stop_btn)
        else:
            del_btn = self._make_icon_button(
                "trash", "Xóa Profile", variant="ghost", color="#CBD5E1"
            )
            del_btn.clicked.connect(lambda: self.delete_clicked.emit(self.profile.id))
            btns.addWidget(del_btn)

        layout.addLayout(btns)


class ProfileSidebar(QFrame):
    """Floating overlay drawer displaying up to 10 profiles on top of the web view.

    Uses Qt.WindowType.Popup so it renders cleanly ABOVE native embedded Chrome HWNDs/X11 windows
    without pushing or shrinking the browser viewport, and auto-hides when clicking outside.
    """

    add_profile_clicked = Signal()
    start_or_focus_profile = Signal(str)
    stop_profile = Signal(str)
    reload_profile_extension = Signal(str)
    duplicate_profile = Signal(str)
    edit_profile = Signal(str)
    delete_profile = Signal(str)
    drawer_closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint,
        )
        self.setProperty("role", "drawer")
        self.setMinimumWidth(290)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.count_label = QLabel(f"Profiles (0 / {MAX_PROFILES})")
        self.count_label.setStyleSheet("font-weight: 700; font-size: 14px; color: #F8FAFC;")
        header.addWidget(self.count_label, 1)

        self.add_btn = QPushButton("Thêm")
        self.add_btn.setIcon(get_icon("plus", size=14))
        self.add_btn.setIconSize(QSize(14, 14))
        self.add_btn.setFixedSize(84, 30)
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.clicked.connect(lambda _checked=False: self.add_profile_clicked.emit())
        header.addWidget(self.add_btn)

        close_btn = QPushButton()
        close_btn.setIcon(get_icon("close", color="#CBD5E1", size=14))
        close_btn.setIconSize(QSize(14, 14))
        close_btn.setProperty("iconOnly", "true")
        close_btn.setProperty("variant", "ghost")
        close_btn.setFixedSize(30, 30)
        close_btn.setToolTip("Ẩn danh sách Profile (Esc)")
        close_btn.clicked.connect(self.hide)
        header.addWidget(close_btn)
        root.addLayout(header)

        self._scroll_area = QScrollArea()
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._list_container = QWidget()
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(0, 0, 4, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch()

        self._scroll_area.setWidget(self._list_container)
        root.addWidget(self._scroll_area, 1)

    def show_anchored(self, top_left_global: QPoint, width: int, height: int) -> None:
        """Open the floating overlay drawer anchored cleanly over the left side of the window."""
        self.setFixedSize(max(290, width), max(280, height))
        self.move(top_left_global)
        self.show()
        self.raise_()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self.drawer_closed.emit()

    def scroll_to_bottom(self) -> None:
        """Ensure newly added or duplicated profile cards are scrolled into view."""

        def _scroll() -> None:
            bar = self._scroll_area.verticalScrollBar()
            bar.setValue(bar.maximum())

        QTimer.singleShot(0, _scroll)

    def refresh(
        self, profiles: list[ProfileConfig], statuses: dict[str, ProfileStatus]
    ) -> None:
        can_add_more = len(profiles) < MAX_PROFILES
        self.count_label.setText(f"Profiles ({len(profiles)} / {MAX_PROFILES})")
        self.add_btn.setEnabled(can_add_more)
        if not can_add_more:
            self.add_btn.setToolTip(f"Đã đạt giới hạn tối đa {MAX_PROFILES} profile.")
        else:
            self.add_btn.setToolTip("Thêm Chrome Profile mới")

        while self._list_layout.count() > 1:
            item = self._list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        for prof in profiles:
            st = statuses.get(prof.id, ProfileStatus.STOPPED)
            card = ProfileCardWidget(prof, st, can_duplicate=can_add_more)
            card.start_or_focus_clicked.connect(self.start_or_focus_profile.emit)
            card.stop_clicked.connect(self.stop_profile.emit)
            card.reload_ext_clicked.connect(self.reload_profile_extension.emit)
            card.duplicate_clicked.connect(self.duplicate_profile.emit)
            card.edit_clicked.connect(self.edit_profile.emit)
            card.delete_clicked.connect(self.delete_profile.emit)
            self._list_layout.insertWidget(self._list_layout.count() - 1, card)

        self._list_layout.activate()
        self._list_container.adjustSize()
        self._list_container.updateGeometry()
