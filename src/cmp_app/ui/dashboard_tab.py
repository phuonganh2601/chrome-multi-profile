"""Pinned Dashboard tab showing overview of profiles, shared GitHub extension, and quick actions."""

from __future__ import annotations

import platform
from PySide6.QtCore import Signal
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
            "Quản lý đồng thời tối đa 10 profile Chrome độc lập trong cùng giao diện tab, "
            "đồng bộ extension từ Private GitHub và cấu hình proxy HTTP / SOCKS4 / SOCKS5 / SSH riêng biệt."
        )
        subtitle.setWordWrap(True)
        subtitle.setProperty("role", "muted")
        root.addWidget(subtitle)

        # Stats grid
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
            "Nhúng cửa sổ Chrome vào tab: Sẵn sàng"
            if self._embedder_available
            else "Chế độ cửa sổ nổi (không có X11/Win32 embedder)",
        )

        grid.addWidget(self.profiles_card, 0, 0)
        grid.addWidget(self.ext_card, 0, 1)
        grid.addWidget(self.env_card, 0, 2)
        root.addLayout(grid)

        # Quick actions card
        actions_card = QFrame()
        actions_card.setProperty("role", "card")
        ac_layout = QVBoxLayout(actions_card)
        ac_layout.setContentsMargins(16, 14, 16, 14)
        ac_layout.setSpacing(10)

        ac_title = QLabel("Thao tác nhanh")
        ac_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        ac_layout.addWidget(ac_title)

        row = QHBoxLayout()
        row.setSpacing(10)

        btn_pull = QPushButton("⬇️ Pull GitHub && Reload All")
        btn_pull.setProperty("variant", "primary")
        btn_pull.clicked.connect(self.pull_and_reload_clicked.emit)
        row.addWidget(btn_pull)

        btn_reload = QPushButton("🔄 Reload All Extensions")
        btn_reload.clicked.connect(self.reload_all_clicked.emit)
        row.addWidget(btn_reload)

        btn_start_all = QPushButton("▶️ Mở tất cả Profile")
        btn_start_all.setProperty("variant", "success")
        btn_start_all.clicked.connect(self.start_all_clicked.emit)
        row.addWidget(btn_start_all)

        btn_stop_all = QPushButton("⏹️ Đóng tất cả")
        btn_stop_all.setProperty("variant", "danger")
        btn_stop_all.clicked.connect(self.stop_all_clicked.emit)
        row.addWidget(btn_stop_all)

        btn_add = QPushButton("+ Thêm Profile")
        btn_add.clicked.connect(self.add_profile_clicked.emit)
        row.addWidget(btn_add)

        btn_settings = QPushButton("⚙️ Cài đặt GitHub && Chrome")
        btn_settings.clicked.connect(self.open_settings_clicked.emit)
        row.addWidget(btn_settings)

        row.addStretch()
        ac_layout.addLayout(row)
        root.addWidget(actions_card)

        # Helpful tips card
        tips = QFrame()
        tips.setProperty("role", "card")
        tips_layout = QVBoxLayout(tips)
        tips_layout.setContentsMargins(16, 14, 16, 14)
        tips_layout.setSpacing(6)
        tips_title = QLabel("Hướng dẫn nhanh")
        tips_title.setStyleSheet("font-weight: 600; font-size: 14px;")
        tips_layout.addWidget(tips_title)
        tips_body = QLabel(
            "1. Vào Cài đặt → chọn Thư mục Extension chung, nhập URL Private GitHub repo + PAT Token, rồi bấm Clone/Pull.\n"
            "2. Ở cột bên trái, thêm tối đa 10 Profile và cài đặt Proxy riêng (HTTP/HTTPS, SOCKS4, SOCKS5, SSH có user/pass).\n"
            "3. Bấm 'Mở' trên từng profile — cửa sổ Chrome sẽ xuất hiện gọn trong các Tab phía trên.\n"
            "4. Khi cập nhật code trên GitHub, chỉ cần bấm 'Pull GitHub & Reload All' để tự động cập nhật tất cả profile đang chạy."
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
