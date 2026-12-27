"""Left sidebar managing up to 10 Chrome profiles with per-profile status and quick actions."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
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
    """Compact interactive card for a single Chrome profile."""

    start_or_focus_clicked = Signal(str)
    stop_clicked = Signal(str)
    reload_ext_clicked = Signal(str)
    edit_clicked = Signal(str)
    delete_clicked = Signal(str)

    def __init__(self, profile: ProfileConfig, status: ProfileStatus, parent=None) -> None:
        super().__init__(parent)
        self.profile = profile
        self.status = status
        self.setProperty("role", "card")
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        # Header row: color dot + name + status badge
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

        # Proxy info row
        proxy_lbl = QLabel(self.profile.proxy.display_summary())
        proxy_lbl.setProperty("role", "muted")
        proxy_lbl.setWordWrap(True)
        layout.addWidget(proxy_lbl)

        # Action buttons row
        btns = QHBoxLayout()
        btns.setSpacing(4)

        is_running = self.status == ProfileStatus.RUNNING
        is_starting = self.status == ProfileStatus.STARTING

        open_btn = QPushButton("📌 Tab" if is_running else "▶️ Mở")
        open_btn.setProperty("variant", "success" if is_running else "primary")
        open_btn.setEnabled(not is_starting)
        open_btn.clicked.connect(lambda: self.start_or_focus_clicked.emit(self.profile.id))
        btns.addWidget(open_btn)

        reload_btn = QPushButton("🔄")
        reload_btn.setToolTip("Reload Extension cho riêng profile này")
        reload_btn.setFixedWidth(34)
        reload_btn.setEnabled(is_running)
        reload_btn.clicked.connect(lambda: self.reload_ext_clicked.emit(self.profile.id))
        btns.addWidget(reload_btn)

        edit_btn = QPushButton("⚙️")
        edit_btn.setToolTip("Chỉnh sửa Profile / Proxy")
        edit_btn.setFixedWidth(34)
        edit_btn.clicked.connect(lambda: self.edit_clicked.emit(self.profile.id))
        btns.addWidget(edit_btn)

        if is_running or is_starting:
            stop_btn = QPushButton("⏹️")
            stop_btn.setToolTip("Đóng Profile")
            stop_btn.setProperty("variant", "danger")
            stop_btn.setFixedWidth(34)
            stop_btn.clicked.connect(lambda: self.stop_clicked.emit(self.profile.id))
            btns.addWidget(stop_btn)
        else:
            del_btn = QPushButton("🗑️")
            del_btn.setToolTip("Xóa Profile")
            del_btn.setProperty("variant", "ghost")
            del_btn.setFixedWidth(34)
            del_btn.clicked.connect(lambda: self.delete_clicked.emit(self.profile.id))
            btns.addWidget(del_btn)

        layout.addLayout(btns)


class ProfileSidebar(QWidget):
    """Left panel listing all configured profiles (max 10)."""

    add_profile_clicked = Signal()
    start_or_focus_profile = Signal(str)
    stop_profile = Signal(str)
    reload_profile_extension = Signal(str)
    edit_profile = Signal(str)
    delete_profile = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(250)
        self.setMaximumWidth(320)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.count_label = QLabel(f"Profiles (0 / {MAX_PROFILES})")
        self.count_label.setStyleSheet("font-weight: 700; font-size: 14px; color: #F8FAFC;")
        header.addWidget(self.count_label, 1)

        self.add_btn = QPushButton("+ Thêm")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.clicked.connect(self.add_profile_clicked.emit)
        header.addWidget(self.add_btn)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._list_container = QWidget()
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(0, 0, 4, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch()

        scroll.setWidget(self._list_container)
        root.addWidget(scroll, 1)

    def refresh(
        self, profiles: list[ProfileConfig], statuses: dict[str, ProfileStatus]
    ) -> None:
        self.count_label.setText(f"Profiles ({len(profiles)} / {MAX_PROFILES})")
        self.add_btn.setEnabled(len(profiles) < MAX_PROFILES)
        if len(profiles) >= MAX_PROFILES:
            self.add_btn.setToolTip(f"Đã đạt giới hạn tối đa {MAX_PROFILES} profile.")
        else:
            self.add_btn.setToolTip("Thêm Chrome Profile mới")

        # Clear existing cards (keep trailing stretch)
        while self._list_layout.count() > 1:
            item = self._list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for prof in profiles:
            st = statuses.get(prof.id, ProfileStatus.STOPPED)
            card = ProfileCardWidget(prof, st)
            card.start_or_focus_clicked.connect(self.start_or_focus_profile.emit)
            card.stop_clicked.connect(self.stop_profile.emit)
            card.reload_ext_clicked.connect(self.reload_profile_extension.emit)
            card.edit_clicked.connect(self.edit_profile.emit)
            card.delete_clicked.connect(self.delete_profile.emit)
            self._list_layout.insertWidget(self._list_layout.count() - 1, card)
