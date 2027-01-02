"""Consolidated Dashboard & Control Center tab holding all actions and up to 10 profile cards."""

from __future__ import annotations

import platform

from PySide6.QtCore import QSize, Qt, QTimer, Signal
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
from cmp_app.github_ext.sync_manager import ExtensionInfo
from cmp_app.models import AppConfig, ProfileConfig
from cmp_app.ui.icons import get_icon
from cmp_app.ui.profile_sidebar import ProfileCardWidget
from cmp_app.updater import UpdateInfo, current_build_label


class DashboardTab(QWidget):
    """Unified Overview & Profile Management tab so browser tabs remain 100% pure web content."""

    pull_reload_clicked = Signal()
    reload_all_clicked = Signal()
    settings_clicked = Signal()
    start_all_clicked = Signal()
    stop_all_clicked = Signal()
    toggle_orientation_clicked = Signal()
    toggle_log_clicked = Signal(bool)
    update_app_clicked = Signal()

    add_profile_clicked = Signal()
    start_or_focus_profile = Signal(str)
    stop_profile = Signal(str)
    reload_profile_extension = Signal(str)
    duplicate_profile = Signal(str)
    edit_profile = Signal(str)
    delete_profile = Signal(str)

    def __init__(self, embedder_available: bool, parent=None) -> None:
        super().__init__(parent)
        self._embedder_available = embedder_available
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._content = QWidget()
        root = QVBoxLayout(self._content)
        root.setContentsMargins(10, 10, 10, 12)
        root.setSpacing(10)

        # --- 1-Click App Update Banner (hidden until a newer GitHub Release is detected) ---
        self.update_banner = QFrame()
        self.update_banner.setStyleSheet(
            "QFrame { background-color: #064E3B; border: 1px solid #10B981; border-radius: 8px; }"
        )
        ub_lay = QHBoxLayout(self.update_banner)
        ub_lay.setContentsMargins(10, 8, 8, 8)
        ub_lay.setSpacing(8)

        self.update_banner_lbl = QLabel("")
        self.update_banner_lbl.setWordWrap(True)
        self.update_banner_lbl.setStyleSheet(
            "color: #ECFDF5; font-size: 12px; font-weight: 600; background: transparent; border: none;"
        )
        ub_lay.addWidget(self.update_banner_lbl, 1)

        self.update_now_btn = QPushButton("Cập nhật ngay")
        self.update_now_btn.setIcon(get_icon("download", size=14))
        self.update_now_btn.setIconSize(QSize(14, 14))
        self.update_now_btn.setProperty("variant", "success")
        self.update_now_btn.setFixedHeight(30)
        self.update_now_btn.setToolTip("Tải bản mới, tự đóng app, cài đè và mở lại (giữ nguyên toàn bộ profile)")
        self.update_now_btn.clicked.connect(self.update_app_clicked.emit)
        ub_lay.addWidget(self.update_now_btn)

        self.update_banner.setVisible(False)
        root.addWidget(self.update_banner)

        # --- Action Hub Card (symmetrical 2 + 2 + 3 balanced grid) ---
        actions_card = QFrame()
        actions_card.setProperty("role", "card")
        ac_lay = QVBoxLayout(actions_card)
        ac_lay.setContentsMargins(10, 10, 10, 10)
        ac_lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(8)

        self.pull_reload_btn = QPushButton("Pull && Reload")
        self.pull_reload_btn.setIcon(get_icon("git_pull", size=15))
        self.pull_reload_btn.setIconSize(QSize(15, 15))
        self.pull_reload_btn.setMinimumWidth(0)
        self.pull_reload_btn.setFixedHeight(36)
        self.pull_reload_btn.setProperty("variant", "primary")
        self.pull_reload_btn.setToolTip(
            "Pull phiên bản mới nhất từ Private GitHub và reload extension trên toàn bộ profile đang chạy"
        )
        self.pull_reload_btn.clicked.connect(self.pull_reload_clicked.emit)
        row1.addWidget(self.pull_reload_btn, 1)

        self.reload_all_btn = QPushButton("Reload All")
        self.reload_all_btn.setIcon(get_icon("refresh", size=15))
        self.reload_all_btn.setIconSize(QSize(15, 15))
        self.reload_all_btn.setMinimumWidth(0)
        self.reload_all_btn.setFixedHeight(36)
        self.reload_all_btn.setToolTip("Reload extension cục bộ trên tất cả profile đang chạy")
        self.reload_all_btn.clicked.connect(self.reload_all_clicked.emit)
        row1.addWidget(self.reload_all_btn, 1)
        ac_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)

        self.start_all_btn = QPushButton("Mở tất cả")
        self.start_all_btn.setIcon(get_icon("play", size=14))
        self.start_all_btn.setIconSize(QSize(14, 14))
        self.start_all_btn.setMinimumWidth(0)
        self.start_all_btn.setFixedHeight(34)
        self.start_all_btn.setToolTip("Khởi chạy toàn bộ profile đã cấu hình")
        self.start_all_btn.clicked.connect(self.start_all_clicked.emit)
        row2.addWidget(self.start_all_btn, 1)

        self.stop_all_btn = QPushButton("Đóng tất cả")
        self.stop_all_btn.setIcon(get_icon("stop", size=13))
        self.stop_all_btn.setIconSize(QSize(13, 13))
        self.stop_all_btn.setMinimumWidth(0)
        self.stop_all_btn.setFixedHeight(34)
        self.stop_all_btn.setToolTip("Dừng toàn bộ profile Chrome đang chạy")
        self.stop_all_btn.clicked.connect(self.stop_all_clicked.emit)
        row2.addWidget(self.stop_all_btn, 1)
        ac_lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(8)

        self.layout_btn = QPushButton("Chế độ Ngang")
        self.layout_btn.setIcon(get_icon("landscape", size=14))
        self.layout_btn.setIconSize(QSize(14, 14))
        self.layout_btn.setMinimumWidth(0)
        self.layout_btn.setProperty("variant", "ghost")
        self.layout_btn.setProperty("compact", "true")
        self.layout_btn.setFixedHeight(32)
        self.layout_btn.setToolTip("Chuyển sang chế độ Ngang (Landscape)")
        self.layout_btn.clicked.connect(self.toggle_orientation_clicked.emit)
        row3.addWidget(self.layout_btn, 1)

        self.log_btn = QPushButton("Nhật ký")
        self.log_btn.setIcon(get_icon("terminal", size=14))
        self.log_btn.setIconSize(QSize(14, 14))
        self.log_btn.setMinimumWidth(0)
        self.log_btn.setProperty("variant", "ghost")
        self.log_btn.setProperty("compact", "true")
        self.log_btn.setCheckable(True)
        self.log_btn.setChecked(False)
        self.log_btn.setFixedHeight(32)
        self.log_btn.setToolTip("Bật / Tắt khung Nhật ký hoạt động (Log)")
        self.log_btn.toggled.connect(self.toggle_log_clicked.emit)
        row3.addWidget(self.log_btn, 1)

        self.settings_btn = QPushButton("Cài đặt")
        self.settings_btn.setIcon(get_icon("settings", size=14))
        self.settings_btn.setIconSize(QSize(14, 14))
        self.settings_btn.setMinimumWidth(0)
        self.settings_btn.setProperty("variant", "ghost")
        self.settings_btn.setProperty("compact", "true")
        self.settings_btn.setFixedHeight(32)
        self.settings_btn.setToolTip("Cài đặt Chrome & Private GitHub Extension")
        self.settings_btn.clicked.connect(self.settings_clicked.emit)
        row3.addWidget(self.settings_btn, 1)
        ac_lay.addLayout(row3)

        self.sync_feedback_lbl = QLabel("")
        self.sync_feedback_lbl.setWordWrap(True)
        self.sync_feedback_lbl.setVisible(False)
        self.sync_feedback_lbl.setStyleSheet(
            "font-size: 12px; padding: 6px 8px; border-radius: 6px; "
            "background-color: #0F172A; color: #93C5FD; border: 1px solid #1E3A8A;"
        )
        ac_lay.addWidget(self.sync_feedback_lbl)

        root.addWidget(actions_card)

        # --- Compact Status Strip (Extension + Running + OS) ---
        status_card = QFrame()
        status_card.setProperty("role", "card")
        st_lay = QVBoxLayout(status_card)
        st_lay.setContentsMargins(12, 9, 12, 9)
        st_lay.setSpacing(3)

        self.status_top_lbl = QLabel(
            f"Đang chạy: 0 / {MAX_PROFILES}  ·  {platform.system()} ({platform.machine()})"
        )
        self.status_top_lbl.setWordWrap(True)
        self.status_top_lbl.setStyleSheet("font-weight: 600; font-size: 12px; color: #E2E8F0;")
        st_lay.addWidget(self.status_top_lbl)

        self.ext_status_lbl = QLabel("Extension: Chưa cấu hình (bấm Cài đặt để thiết lập)")
        self.ext_status_lbl.setProperty("role", "muted")
        self.ext_status_lbl.setWordWrap(True)
        st_lay.addWidget(self.ext_status_lbl)

        root.addWidget(status_card)

        # --- Profiles Header + Add Button ---
        prof_hdr = QHBoxLayout()
        prof_hdr.setContentsMargins(2, 2, 0, 0)
        prof_hdr.setSpacing(8)

        self.count_label = QLabel(f"Profiles (0 / {MAX_PROFILES})")
        self.count_label.setStyleSheet("font-weight: 700; font-size: 14px; color: #F8FAFC;")
        prof_hdr.addWidget(self.count_label, 1)

        self.add_btn = QPushButton("Thêm Profile")
        self.add_btn.setIcon(get_icon("plus", size=14))
        self.add_btn.setIconSize(QSize(14, 14))
        self.add_btn.setFixedSize(124, 34)
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setToolTip("Thêm Chrome Profile mới")
        self.add_btn.clicked.connect(lambda _checked=False: self.add_profile_clicked.emit())
        prof_hdr.addWidget(self.add_btn)
        root.addLayout(prof_hdr)

        # --- Embedded Profile Cards Container ---
        self._list_layout = QVBoxLayout()
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(8)
        root.addLayout(self._list_layout)

        hint = QLabel(
            "Mẹo: Chế độ Dọc dùng nút Dropdown trên thanh tiêu đề để chuyển tab & thao tác nhanh (F5, Reload Ext, Check IP, Đổi Proxy); chế độ Ngang chuột phải vào tên tab."
        )
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        root.addStretch()
        self._scroll.setWidget(self._content)
        outer.addWidget(self._scroll)

    def set_pull_busy(self, busy: bool) -> None:
        self.pull_reload_btn.setEnabled(not busy)
        self.pull_reload_btn.setText("Đang pull..." if busy else "Pull && Reload")

    def set_reload_all_busy(self, busy: bool) -> None:
        self.reload_all_btn.setEnabled(not busy)
        self.reload_all_btn.setText("Đang reload..." if busy else "Reload All")

    def set_start_all_busy(self, busy: bool) -> None:
        self.start_all_btn.setEnabled(not busy)
        self.start_all_btn.setText("Đang mở lần lượt..." if busy else "Mở tất cả")

    def set_sync_feedback(self, message: str, *, state: str = "info") -> None:
        """Display a live status banner right under the Pull & Reload action buttons."""
        if not message:
            self.sync_feedback_lbl.setVisible(False)
            return
        styles = {
            "info": "background-color: #0F172A; color: #93C5FD; border: 1px solid #1E3A8A;",
            "ok": "background-color: #064E3B; color: #A7F3D0; border: 1px solid #059669;",
            "error": "background-color: #450A0A; color: #FCA5A5; border: 1px solid #DC2626;",
        }
        style = styles.get(state, styles["info"])
        self.sync_feedback_lbl.setStyleSheet(
            f"font-size: 12px; padding: 6px 8px; border-radius: 6px; {style}"
        )
        self.sync_feedback_lbl.setText(message)
        self.sync_feedback_lbl.setVisible(True)

    def set_orientation_state(self, is_portrait: bool, portrait_width: int = 700) -> None:
        if is_portrait:
            self.layout_btn.setIcon(get_icon("landscape", size=14))
            self.layout_btn.setText("Chế độ Ngang")
            self.layout_btn.setToolTip("Chuyển sang chế độ Ngang (mỗi cửa sổ 1/3 màn hình, có cuộn ngang)")
        else:
            self.layout_btn.setIcon(get_icon("portrait", size=14))
            self.layout_btn.setText("Chế độ Dọc")
            self.layout_btn.setToolTip(f"Chuyển về chế độ Dọc ({portrait_width}px tại góc 0,0)")

    def set_log_checked(self, visible: bool) -> None:
        self.log_btn.blockSignals(True)
        self.log_btn.setChecked(visible)
        self.log_btn.blockSignals(False)

    def scroll_to_bottom(self) -> None:
        def _scroll() -> None:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(bar.maximum())

        QTimer.singleShot(0, _scroll)

    def refresh_profiles(
        self, profiles: list[ProfileConfig], statuses: dict[str, ProfileStatus]
    ) -> None:
        can_add_more = len(profiles) < MAX_PROFILES
        self.count_label.setText(f"Profiles ({len(profiles)} / {MAX_PROFILES})")
        self.add_btn.setEnabled(can_add_more)
        self.add_btn.setToolTip(
            "Thêm Chrome Profile mới"
            if can_add_more
            else f"Đã đạt giới hạn tối đa {MAX_PROFILES} profile."
        )

        while self._list_layout.count() > 0:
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
            self._list_layout.addWidget(card)

        self._list_layout.activate()
        self._content.adjustSize()
        self._content.updateGeometry()

    def set_update_available(self, info: UpdateInfo | None) -> None:
        """Show or hide the 1-Click Update banner at the top of the Dashboard."""
        if info is None or not info.available:
            self.update_banner.setVisible(False)
            return
        note = info.changelog
        if len(note) > 80:
            note = note[:79].rstrip() + "…"
        label = f"Có bản cập nhật mới: v{info.latest_version} ({info.latest_commit})"
        if note:
            label += f"\n{note}"
        self.update_banner_lbl.setText(label)
        self.update_banner.setVisible(True)

    def set_update_busy(self, busy: bool) -> None:
        self.update_now_btn.setEnabled(not busy)
        self.update_now_btn.setText("Đang tải..." if busy else "Cập nhật ngay")

    def update_summary(
        self, app_config: AppConfig, running_count: int, ext_info: ExtensionInfo
    ) -> None:
        embed_note = "Nhúng toàn khung" if self._embedder_available else "Cửa sổ nổi"
        self.status_top_lbl.setText(
            f"Đang chạy: {running_count} / {MAX_PROFILES}  ·  {platform.system()} ({embed_note})  ·  {current_build_label()}"
        )
        if ext_info.valid:
            commit = f" ({ext_info.git_branch}@{ext_info.git_commit})" if ext_info.git_commit else ""
            self.ext_status_lbl.setText(
                f"Extension: {ext_info.name} v{ext_info.version} · MV{ext_info.manifest_version}{commit}"
            )
            self.ext_status_lbl.setToolTip(str(ext_info.resolved_path))
        else:
            self.ext_status_lbl.setText(
                f"Extension: {ext_info.error or 'Chưa cấu hình (bấm ⚙ để thiết lập)'}"
            )
            self.ext_status_lbl.setToolTip("")
