"""Pinned Dashboard tab showing overview of profiles, shared GitHub extension, and quick actions."""

from __future__ import annotations

import platform

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from cmp_app.constants import MAX_PROFILES
from cmp_app.github_ext.sync_manager import ExtensionInfo
from cmp_app.models import AppConfig
from cmp_app.ui.icons import get_icon


class DashboardTab(QWidget):
    """Home overview tab inside the tabbed workspace."""

    pull_and_reload_clicked = Signal()
    reload_all_clicked = Signal()
    start_all_clicked = Signal()
    stop_all_clicked = Signal()
    open_settings_clicked = Signal()
    add_profile_clicked = Signal()

    def __init__(self, embedder_available: bool, parent=None) -> None:
        super().__init__(parent)
        self._embedder_available = embedder_available
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(18)

        title = QLabel("Chrome Multi-Profile Manager")
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #F8FAFC;")
        root.addWidget(title)

        subtitle = QLabel(
            "Quản lý đồng thời tối đa 10 profile Chrome độc lập dạng App Mode (chỉ hiển thị nội dung HTML, "
            "ẩn thanh địa chỉ & tab Chrome), đồng bộ extension từ Private GitHub và cấu hình proxy HTTP / SOCKS4 / SOCKS5 / SSH."
        )
        subtitle.setWordWrap(True)
        subtitle.setProperty("role", "muted")
        root.addWidget(subtitle)

        grid = QGridLayout()
        grid.setSpacing(12)

        self.profiles_card, self.profiles_val, self.profiles_sub = self._make_stat_card(
            "Profiles đang chạy", f"0 / {MAX_PROFILES}", "Tổng số đã tạo: 0"
        )
        self.ext_card, self.ext_val, self.ext_sub = self._make_stat_card(
            "Shared Extension (GitHub)", "Chưa cấu hình", "Vào Cài đặt để chọn thư mục & repo"
        )
        self.env_card, self.env_val, self.env_sub = self._make_stat_card(
            "Nền tảng & Nhúng Tab",
            f"{platform.system()} ({platform.machine()})",
            "Nhúng Chrome App Mode vào tab: Sẵn sàng"
            if self._embedder_available
            else "Chế độ cửa sổ nổi (không có X11/Win32 embedder)",
        )

        grid.addWidget(self.profiles_card, 0, 0)
        grid.addWidget(self.ext_card, 0, 1)
        grid.addWidget(self.env_card, 0, 2)
        root.addLayout(grid)

        actions_card = QFrame()
        actions_card.setProperty("role", "card")
        ac_layout = QVBoxLayout(actions_card)
        ac_layout.setContentsMargins(16, 14, 16, 14)
        ac_layout.setSpacing(10)

        ac_title = QLabel("Thao tác nhanh")
        ac_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        ac_layout.addWidget(ac_title)

        actions_grid = QGridLayout()
        actions_grid.setSpacing(10)
        for col in range(3):
            actions_grid.setColumnStretch(col, 1)

        def _btn(text: str, icon_name: str, variant: str = "") -> QPushButton:
            b = QPushButton(text)
            b.setIcon(get_icon(icon_name, size=15))
            b.setIconSize(QSize(15, 15))
            b.setFixedHeight(38)
            if variant:
                b.setProperty("variant", variant)
            return b

        btn_pull = _btn("Pull GitHub && Reload All", "git_pull", "primary")
        btn_pull.clicked.connect(lambda _=False: self.pull_and_reload_clicked.emit())
        actions_grid.addWidget(btn_pull, 0, 0)

        btn_reload = _btn("Reload All Extensions", "refresh")
        btn_reload.clicked.connect(lambda _=False: self.reload_all_clicked.emit())
        actions_grid.addWidget(btn_reload, 0, 1)

        btn_start_all = _btn("Mở tất cả Profile", "play", "success")
        btn_start_all.clicked.connect(lambda _=False: self.start_all_clicked.emit())
        actions_grid.addWidget(btn_start_all, 0, 2)

        btn_stop_all = _btn("Đóng tất cả", "stop", "danger")
        btn_stop_all.clicked.connect(lambda _=False: self.stop_all_clicked.emit())
        actions_grid.addWidget(btn_stop_all, 1, 0)

        btn_add = _btn("Thêm Profile", "plus")
        btn_add.clicked.connect(lambda _=False: self.add_profile_clicked.emit())
        actions_grid.addWidget(btn_add, 1, 1)

        btn_settings = _btn("Cài đặt GitHub && Chrome", "settings")
        btn_settings.clicked.connect(lambda _=False: self.open_settings_clicked.emit())
        actions_grid.addWidget(btn_settings, 1, 2)

        ac_layout.addLayout(actions_grid)
        root.addWidget(actions_card)

        tips = QFrame()
        tips.setProperty("role", "card")
        tips_layout = QVBoxLayout(tips)
        tips_layout.setContentsMargins(16, 14, 16, 14)
        tips_layout.setSpacing(6)
        tips_title = QLabel("Hướng dẫn nhanh")
        tips_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        tips_layout.addWidget(tips_title)
        tips_body = QLabel(
            "1. Vào Cài đặt -> chọn Thư mục Extension chung, nhập URL Private GitHub repo + PAT Token, rồi bấm Clone/Pull.\n"
            "2. Ở cột bên trái, thêm tối đa 10 Profile, nhập URL cố định và cấu hình Proxy riêng (HTTP/HTTPS, SOCKS4, SOCKS5, SSH).\n"
            "3. Bấm 'Mở' trên từng profile — trang web sẽ hiển thị thuần nội dung HTML (không thanh địa chỉ, không tab Chrome, tắt dịch & tự sửa chính tả).\n"
            "4. Khi cập nhật code trên GitHub, bấm 'Pull GitHub & Reload All' để cập nhật đồng loạt mọi profile đang chạy."
        )
        tips_body.setProperty("role", "muted")
        tips_body.setWordWrap(True)
        tips_layout.addWidget(tips_body)
        root.addWidget(tips)

        root.addStretch()

    def _make_stat_card(self, label: str, value: str, sub: str) -> tuple[QFrame, QLabel, QLabel]:
        frame = QFrame()
        frame.setProperty("role", "card")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(4)

        lbl = QLabel(label)
        lbl.setProperty("role", "muted")
        val = QLabel(value)
        val.setStyleSheet("font-size: 16px; font-weight: 700; color: #F8FAFC;")
        val.setWordWrap(True)
        sub_lbl = QLabel(sub)
        sub_lbl.setProperty("role", "muted")
        sub_lbl.setWordWrap(True)

        lay.addWidget(lbl)
        lay.addWidget(val)
        lay.addWidget(sub_lbl)
        return frame, val, sub_lbl

    def update_summary(
        self, app_config: AppConfig, running_count: int, ext_info: ExtensionInfo
    ) -> None:
        self.profiles_val.setText(f"{running_count} / {MAX_PROFILES}")
        self.profiles_sub.setText(
            f"Đã cấu hình: {len(app_config.profiles)} / {MAX_PROFILES} profile"
        )
        if ext_info.valid:
            commit = f" · {ext_info.git_branch}@{ext_info.git_commit}" if ext_info.git_commit else ""
            self.ext_val.setText(f"{ext_info.name} v{ext_info.version}")
            self.ext_sub.setText(f"MV{ext_info.manifest_version}{commit}\n{ext_info.resolved_path}")
        else:
            self.ext_val.setText("Chưa sẵn sàng")
            self.ext_sub.setText(ext_info.error or "Vào Cài đặt để thiết lập extension.")
