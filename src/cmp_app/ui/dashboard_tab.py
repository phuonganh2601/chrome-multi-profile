"""Portrait-friendly Dashboard overview tab without duplicated toolbar buttons."""

from __future__ import annotations

import platform

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from cmp_app.constants import MAX_PROFILES
from cmp_app.github_ext.sync_manager import ExtensionInfo
from cmp_app.models import AppConfig


class DashboardTab(QWidget):
    """Clean, narrow-screen-friendly overview tab inside the workspace."""

    def __init__(self, embedder_available: bool, parent=None) -> None:
        super().__init__(parent)
        self._embedder_available = embedder_available
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        title = QLabel("Chrome Multi-Profile")
        title.setStyleSheet("font-size: 19px; font-weight: 700; color: #F8FAFC;")
        root.addWidget(title)

        subtitle = QLabel(
            "Bấm nút 'Profiles' ở góc trái trên để mở ngăn kéo quản lý tối đa 10 profile Chrome "
            "(tự ẩn khi làm việc trên web), hoặc bấm 'Pull & Reload' để đồng bộ Extension từ GitHub."
        )
        subtitle.setWordWrap(True)
        subtitle.setProperty("role", "muted")
        root.addWidget(subtitle)

        # Single-column vertical stat cards — scales smoothly from 380px portrait to ultrawide
        self.profiles_card, self.profiles_val, self.profiles_sub = self._make_stat_card(
            "Profiles đang chạy", f"0 / {MAX_PROFILES}", "Tổng số đã tạo: 0"
        )
        self.ext_card, self.ext_val, self.ext_sub = self._make_stat_card(
            "Shared Extension (GitHub)", "Chưa sẵn sàng", "Mở menu ⋯ → Cài đặt để thiết lập repo"
        )
        self.env_card, self.env_val, self.env_sub = self._make_stat_card(
            "Nền tảng & Nhúng Tab",
            f"{platform.system()} ({platform.machine()})",
            "Nhúng Chrome App Mode: Sẵn sàng"
            if self._embedder_available
            else "Chế độ cửa sổ nổi",
        )

        root.addWidget(self.profiles_card)
        root.addWidget(self.ext_card)
        root.addWidget(self.env_card)

        tips = QFrame()
        tips.setProperty("role", "card")
        tips_layout = QVBoxLayout(tips)
        tips_layout.setContentsMargins(14, 12, 14, 12)
        tips_layout.setSpacing(6)
        tips_title = QLabel("Hướng dẫn nhanh")
        tips_title.setStyleSheet("font-weight: 600; font-size: 13px;")
        tips_layout.addWidget(tips_title)
        tips_body = QLabel(
            "1. Mở menu ⋯ → Cài đặt để cấu hình thư mục Extension chung & Private GitHub PAT.\n"
            "2. Bấm 'Profiles' để thêm / sao chép / mở tối đa 10 Profile với Proxy riêng (HTTP, SOCKS4, SOCKS5, SSH).\n"
            "3. Ngăn kéo Profiles hiển thị đè lên web và tự động ẩn khi bạn click ra ngoài hoặc mở tab.\n"
            "4. Dùng nút chuyển Dọc / Ngang trên thanh công cụ để đổi bố cục bất cứ lúc nào."
        )
        tips_body.setProperty("role", "muted")
        tips_body.setWordWrap(True)
        tips_layout.addWidget(tips_body)
        root.addWidget(tips)

        root.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _make_stat_card(self, label: str, value: str, sub: str) -> tuple[QFrame, QLabel, QLabel]:
        frame = QFrame()
        frame.setProperty("role", "card")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(3)

        lbl = QLabel(label)
        lbl.setProperty("role", "muted")
        val = QLabel(value)
        val.setStyleSheet("font-size: 15px; font-weight: 700; color: #F8FAFC;")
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
            self.ext_sub.setText(ext_info.error or "Mở menu ⋯ → Cài đặt để thiết lập extension.")
