"""Settings dialog for Chrome/Chromium binary, Shared Extension folder, and Private GitHub repo."""

from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cmp_app.browser.discovery import detect_browsers, download_chrome_for_testing
from cmp_app.github_ext.sync_manager import GitHubExtensionSync, SyncResult
from cmp_app.models import AppConfig, ExtensionConfig, ExtensionLoadMode
from cmp_app.ui.workers import FunctionWorker


class SettingsDialog(QDialog):
    """Configures Browser Engine, Shared Extension Path, and Private GitHub PAT sync."""

    def __init__(self, app_config: AppConfig, data_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self._config = copy.deepcopy(app_config)
        self._data_dir = data_dir
        self._worker: FunctionWorker | None = None

        self.setWindowTitle("Cài đặt — Chrome & Private GitHub Extension")
        self.setMinimumWidth(640)
        self._build_ui()
        self._populate()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        from PySide6.QtCore import QSize
        from cmp_app.ui.icons import get_icon

        tabs = QTabWidget()
        tabs.addTab(
            self._build_extension_tab(),
            get_icon("puzzle", size=15),
            "Extension && Private GitHub",
        )
        tabs.addTab(
            self._build_browser_tab(),
            get_icon("globe", size=15),
            "Trình duyệt Chrome",
        )
        root.addWidget(tabs)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Hủy")
        cancel_btn.setFixedSize(118, 34)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Lưu Cài đặt")
        save_btn.setFixedSize(118, 34)
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def _build_extension_tab(self) -> QWidget:
        from PySide6.QtCore import QSize
        from cmp_app.ui.icons import get_icon

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        # Shared folder group
        dir_group = QGroupBox("Thư mục Extension dùng chung cho cả 10 Profile")
        dir_form = QFormLayout(dir_group)

        dir_row = QHBoxLayout()
        self.shared_dir_edit = QLineEdit()
        self.shared_dir_edit.setPlaceholderText("Đường dẫn thư mục chứa extension dùng chung...")
        self.shared_dir_edit.textChanged.connect(self._refresh_ext_preview)
        browse_dir_btn = QPushButton("Chọn thư mục...")
        browse_dir_btn.setIcon(get_icon("folder", size=14))
        browse_dir_btn.setIconSize(QSize(14, 14))
        browse_dir_btn.setFixedSize(132, 32)
        browse_dir_btn.clicked.connect(self._browse_shared_dir)
        dir_row.addWidget(self.shared_dir_edit, 1)
        dir_row.addWidget(browse_dir_btn)
        dir_form.addRow("Thư mục chung:", dir_row)

        self.subfolder_edit = QLineEdit()
        self.subfolder_edit.setPlaceholderText(
            "Để trống nếu manifest.json ở thư mục gốc (hoặc nhập vd: dist, build, extension)"
        )
        self.subfolder_edit.textChanged.connect(self._refresh_ext_preview)
        dir_form.addRow("Thư mục con (tùy chọn):", self.subfolder_edit)

        self.ext_preview_label = QLabel("")
        self.ext_preview_label.setWordWrap(True)
        dir_form.addRow("Trạng thái Extension:", self.ext_preview_label)

        layout.addWidget(dir_group)

        # Private GitHub group
        gh_group = QGroupBox("Đồng bộ từ Private GitHub Repository")
        gh_form = QFormLayout(gh_group)

        self.repo_url_edit = QLineEdit()
        self.repo_url_edit.setPlaceholderText("https://github.com/username/my-private-extension.git")
        gh_form.addRow("GitHub Repo URL:", self.repo_url_edit)

        self.branch_edit = QLineEdit()
        self.branch_edit.setPlaceholderText("main")
        gh_form.addRow("Branch:", self.branch_edit)

        tok_row = QHBoxLayout()
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText(
            "ghp_... hoặc github_pat_... (mã hóa Fernet cục bộ, không lưu vào .git/config)"
        )
        self.toggle_tok_btn = QPushButton("Hiện")
        self.toggle_tok_btn.setFixedSize(132, 32)
        self.toggle_tok_btn.clicked.connect(self._toggle_token_visibility)
        tok_row.addWidget(self.token_edit, 1)
        tok_row.addWidget(self.toggle_tok_btn)
        gh_form.addRow("GitHub Token (PAT):", tok_row)

        self.post_pull_edit = QLineEdit()
        self.post_pull_edit.setPlaceholderText("Tùy chọn: lệnh chạy sau khi pull (vd: npm run build)")
        gh_form.addRow("Lệnh sau Pull:", self.post_pull_edit)

        self.force_reset_chk = QCheckBox(
            "Force reset theo remote khi Pull (ghi đè thay đổi cục bộ nếu có xung đột)"
        )
        gh_form.addRow("", self.force_reset_chk)

        self.auto_f5_chk = QCheckBox(
            "Tự động F5 các trang web đang mở sau khi Reload Extension"
        )
        gh_form.addRow("", self.auto_f5_chk)

        btn_row = QHBoxLayout()
        self.test_gh_btn = QPushButton("Test kết nối GitHub")
        self.test_gh_btn.setIcon(get_icon("link", size=14))
        self.test_gh_btn.setIconSize(QSize(14, 14))
        self.test_gh_btn.setFixedSize(176, 34)
        self.test_gh_btn.clicked.connect(self._on_test_github)
        self.pull_now_btn = QPushButton("Clone / Pull ngay")
        self.pull_now_btn.setIcon(get_icon("git_pull", size=14))
        self.pull_now_btn.setIconSize(QSize(14, 14))
        self.pull_now_btn.setFixedSize(176, 34)
        self.pull_now_btn.setProperty("variant", "success")
        self.pull_now_btn.clicked.connect(self._on_pull_now)
        btn_row.addWidget(self.test_gh_btn)
        btn_row.addWidget(self.pull_now_btn)
        btn_row.addStretch()
        gh_form.addRow("", btn_row)

        self.gh_status_label = QLabel("")
        self.gh_status_label.setWordWrap(True)
        gh_form.addRow("", self.gh_status_label)

        layout.addWidget(gh_group)
        layout.addStretch()
        return page

    def _build_browser_tab(self) -> QWidget:
        from PySide6.QtCore import QSize
        from cmp_app.ui.icons import get_icon

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        bin_group = QGroupBox("Trình duyệt Chrome / Chromium")
        bin_form = QFormLayout(bin_group)

        detect_row = QHBoxLayout()
        self.detected_combo = QComboBox()
        self.detected_combo.currentIndexChanged.connect(self._on_detected_selected)
        redetect_btn = QPushButton("Quét lại")
        redetect_btn.setIcon(get_icon("refresh", size=14))
        redetect_btn.setIconSize(QSize(14, 14))
        redetect_btn.setFixedSize(124, 32)
        redetect_btn.clicked.connect(self._populate_detected_browsers)
        detect_row.addWidget(self.detected_combo, 1)
        detect_row.addWidget(redetect_btn)
        bin_form.addRow("Trình duyệt phát hiện:", detect_row)

        path_row = QHBoxLayout()
        self.chrome_path_edit = QLineEdit()
        self.chrome_path_edit.setPlaceholderText("Để trống để tự động chọn trình duyệt đầu tiên")
        browse_bin_btn = QPushButton("Chọn file...")
        browse_bin_btn.setIcon(get_icon("folder", size=14))
        browse_bin_btn.setIconSize(QSize(14, 14))
        browse_bin_btn.setFixedSize(124, 32)
        browse_bin_btn.clicked.connect(self._browse_chrome_binary)
        path_row.addWidget(self.chrome_path_edit, 1)
        path_row.addWidget(browse_bin_btn)
        bin_form.addRow("Đường dẫn Chrome:", path_row)

        dl_row = QHBoxLayout()
        self.download_cft_btn = QPushButton("Tải Chrome for Testing (Khuyến nghị nếu cần)")
        self.download_cft_btn.setIcon(get_icon("download", size=14))
        self.download_cft_btn.setIconSize(QSize(14, 14))
        self.download_cft_btn.setFixedHeight(34)
        self.download_cft_btn.clicked.connect(self._on_download_cft)
        dl_row.addWidget(self.download_cft_btn)
        dl_row.addStretch()
        bin_form.addRow("Chrome for Testing:", dl_row)

        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setVisible(False)
        self.dl_status_label = QLabel("")
        self.dl_status_label.setProperty("role", "muted")
        bin_form.addRow("", self.dl_progress)
        bin_form.addRow("", self.dl_status_label)

        layout.addWidget(bin_group)

        mode_group = QGroupBox("Cơ chế nạp Extension && Nhúng cửa sổ")
        mode_form = QFormLayout(mode_group)

        self.load_mode_combo = QComboBox()
        self.load_mode_combo.addItem(
            "CDP Pipe — Extensions.loadUnpacked (Khuyến nghị, Chrome 137+)",
            ExtensionLoadMode.CDP_PIPE.value,
        )
        self.load_mode_combo.addItem(
            "Cờ --load-extension + CDP WebSocket (Chromium / Chrome for Testing)",
            ExtensionLoadMode.LOAD_EXTENSION_FLAG.value,
        )
        mode_form.addRow("Chế độ nạp Extension:", self.load_mode_combo)

        self.embed_chk = QCheckBox(
            "Nhúng trực tiếp cửa sổ Chrome vào Tab của chương trình (Win32 / Ubuntu X11)"
        )
        mode_form.addRow(self.embed_chk)

        self.throttle_hidden_chk = QCheckBox(
            "Tiết kiệm CPU cho tab đang ẩn (giống thu nhỏ Chrome; bỏ chọn để chạy nền full tốc độ)"
        )
        self.throttle_hidden_chk.setToolTip(
            "Khi bật (khuyên dùng cho VPS): Chrome tự giảm tải vẽ đồ họa & CPU cho các tab đang ẩn.\n"
            "Khi tắt: bật --disable-background-timer-throttling, --disable-renderer-backgrounding và --disable-backgrounding-occluded-windows."
        )
        mode_form.addRow(self.throttle_hidden_chk)

        self.auto_reload_crash_chk = QCheckBox(
            "Tự động mở / tải lại khi Chrome bị crash và báo tín hiệu cho Extension"
        )
        self.auto_reload_crash_chk.setToolTip(
            "Khi bật: tự động phát hiện cả lỗi tắt tiến trình Chrome lẫn crash tab/renderer ('Aw, Snap!'),\n"
            "tự tải lại trang và ghi tín hiệu vào localStorage['cmp_crash_recovery'] + sự kiện 'cmp:crash-recovery'\n"
            "(và chrome.storage.local nếu extension có quyền storage) để extension tự xử lý tiếp."
        )
        mode_form.addRow(self.auto_reload_crash_chk)

        self.portrait_width_spin = QSpinBox()
        self.portrait_width_spin.setRange(380, 1600)
        self.portrait_width_spin.setSingleStep(20)
        self.portrait_width_spin.setSuffix(" px")
        self.portrait_width_spin.setFixedWidth(130)
        self.portrait_width_spin.setToolTip(
            "Độ rộng mặc định khi khởi động hoặc chuyển về chế độ màn hình dọc (vẫn kéo tăng/giảm tự do được)"
        )
        mode_form.addRow("Độ rộng màn hình dọc:", self.portrait_width_spin)

        self.batch_delay_spin = QSpinBox()
        self.batch_delay_spin.setRange(0, 300)
        self.batch_delay_spin.setSingleStep(1)
        self.batch_delay_spin.setSuffix(" giây")
        self.batch_delay_spin.setFixedWidth(130)
        self.batch_delay_spin.setToolTip(
            "Khi bấm Mở tất cả, Reload All hoặc Pull & Reload: mở/hiển thị lần lượt từng profile,\n"
            "chờ trang web tải xong rồi giữ hiển thị đúng số giây này để đăng nhập/render nhanh trước khi sang profile tiếp theo (cuối cùng tự về Tổng quan)."
        )
        mode_form.addRow("Chờ giữa các profile (hàng loạt):", self.batch_delay_spin)

        layout.addWidget(mode_group)

        # Persistent Data Directory & App Version / 1-Click Update
        data_group = QGroupBox("Ứng dụng && Thư mục dữ liệu Profile (giữ nguyên khi cập nhật)")
        data_form = QFormLayout(data_group)
        data_row = QHBoxLayout()
        data_path_edit = QLineEdit(str(self._data_dir))
        data_path_edit.setReadOnly(True)
        open_data_btn = QPushButton("Mở thư mục")
        open_data_btn.setIcon(get_icon("folder", size=14))
        open_data_btn.setIconSize(QSize(14, 14))
        open_data_btn.setFixedSize(124, 32)
        open_data_btn.clicked.connect(self._open_data_dir)
        data_row.addWidget(data_path_edit, 1)
        data_row.addWidget(open_data_btn)
        data_form.addRow("Nơi lưu config.json:", data_row)

        from cmp_app.updater import current_asset_key, current_build_label

        ver_row = QHBoxLayout()
        self.app_version_label = QLabel(f"{current_build_label()}  ·  {current_asset_key()}")
        self.app_version_label.setProperty("role", "muted")
        self.check_update_btn = QPushButton("Kiểm tra cập nhật")
        self.check_update_btn.setIcon(get_icon("download", size=14))
        self.check_update_btn.setIconSize(QSize(14, 14))
        self.check_update_btn.setFixedSize(160, 32)
        self.check_update_btn.setProperty("variant", "primary")
        self.check_update_btn.clicked.connect(self._on_check_update_clicked)
        ver_row.addWidget(self.app_version_label, 1)
        ver_row.addWidget(self.check_update_btn)
        data_form.addRow("Phiên bản app:", ver_row)

        layout.addWidget(data_group)

        layout.addStretch()
        return page

    def _on_check_update_clicked(self) -> None:
        parent_win = self.parent()
        if parent_win is not None and hasattr(parent_win, "check_for_app_update"):
            parent_win.check_for_app_update(silent=False)  # type: ignore[attr-defined]

    def _open_data_dir(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._data_dir)))

    def _populate(self) -> None:
        ext = self._config.extension
        self.shared_dir_edit.setText(ext.shared_dir)
        self.subfolder_edit.setText(ext.subfolder)
        self.repo_url_edit.setText(ext.github_repo_url)
        self.branch_edit.setText(ext.github_branch or "main")
        self.token_edit.setText(ext.github_token)
        self.post_pull_edit.setText(ext.post_pull_command)
        self.force_reset_chk.setChecked(ext.force_reset_on_pull)
        self.auto_f5_chk.setChecked(ext.auto_reload_tabs_after_ext_reload)

        self._populate_detected_browsers()
        self.chrome_path_edit.setText(self._config.chrome_binary_path)
        idx = self.load_mode_combo.findData(self._config.extension_load_mode.value)
        if idx >= 0:
            self.load_mode_combo.setCurrentIndex(idx)
        self.embed_chk.setChecked(self._config.embed_browsers)
        self.throttle_hidden_chk.setChecked(self._config.throttle_hidden_tabs)
        self.auto_reload_crash_chk.setChecked(self._config.auto_reload_on_crash)
        self.portrait_width_spin.setValue(self._config.portrait_width)
        self.batch_delay_spin.setValue(self._config.batch_delay_seconds)
        self._refresh_ext_preview()

    def _populate_detected_browsers(self) -> None:
        self.detected_combo.blockSignals(True)
        self.detected_combo.clear()
        self.detected_combo.addItem("-- Chọn từ danh sách đã cài --", "")
        for b in detect_browsers(self._data_dir):
            ver = f" ({b.version})" if b.version else ""
            self.detected_combo.addItem(f"{b.name}{ver}", b.path)
        self.detected_combo.blockSignals(False)

    def _on_detected_selected(self) -> None:
        path = str(self.detected_combo.currentData() or "")
        if path:
            self.chrome_path_edit.setText(path)

    def _browse_shared_dir(self) -> None:
        import sys

        opts = QFileDialog.Option.ShowDirsOnly
        if sys.platform.startswith("linux"):
            opts |= QFileDialog.Option.DontUseNativeDialog
        folder = QFileDialog.getExistingDirectory(
            self, "Chọn thư mục Extension dùng chung", self.shared_dir_edit.text(), opts
        )
        if folder:
            self.shared_dir_edit.setText(folder)

    def _browse_chrome_binary(self) -> None:
        import sys

        opts = QFileDialog.Option(0)
        if sys.platform.startswith("linux"):
            opts |= QFileDialog.Option.DontUseNativeDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn file thực thi Chrome / Chromium", "", options=opts
        )
        if path:
            self.chrome_path_edit.setText(path)

    def _toggle_token_visibility(self) -> None:
        if self.token_edit.echoMode() == QLineEdit.EchoMode.Password:
            self.token_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.toggle_tok_btn.setText("Ẩn")
        else:
            self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.toggle_tok_btn.setText("Hiện")

    def _current_ext_config(self) -> ExtensionConfig:
        return ExtensionConfig(
            shared_dir=self.shared_dir_edit.text().strip(),
            github_repo_url=GitHubExtensionSync.sanitize_repo_url(self.repo_url_edit.text()),
            github_branch=self.branch_edit.text().strip() or "main",
            github_token=self.token_edit.text().strip(),
            subfolder=self.subfolder_edit.text().strip(),
            post_pull_command=self.post_pull_edit.text().strip(),
            force_reset_on_pull=self.force_reset_chk.isChecked(),
            auto_reload_tabs_after_ext_reload=self.auto_f5_chk.isChecked(),
        )

    def _refresh_ext_preview(self) -> None:
        info = GitHubExtensionSync.inspect_extension(self._current_ext_config())
        if info.valid:
            git_part = (
                f" · Git: {info.git_branch}@{info.git_commit}" if info.git_commit else ""
            )
            self.ext_preview_label.setText(
                f"✅ {info.name} v{info.version} (MV{info.manifest_version}){git_part}"
            )
            self.ext_preview_label.setStyleSheet("color: #6EE7B7;")
        else:
            self.ext_preview_label.setText(f"⚠️ {info.error}")
            self.ext_preview_label.setStyleSheet("color: #FDE68A;")

    def _on_test_github(self) -> None:
        ext = self._current_ext_config()
        self.test_gh_btn.setEnabled(False)
        self.pull_now_btn.setEnabled(False)
        self.gh_status_label.setText("Đang kiểm tra kết nối tới GitHub...")
        self.gh_status_label.setStyleSheet("color: #93C5FD;")

        worker = FunctionWorker(
            GitHubExtensionSync.test_connection,
            ext.github_repo_url,
            ext.github_branch,
            ext.github_token,
        )
        self._worker = worker
        worker.finished_ok.connect(self._on_test_gh_done)
        worker.failed.connect(self._on_gh_error)
        worker.start()

    def _on_test_gh_done(self, result: tuple[bool, str]) -> None:
        self.test_gh_btn.setEnabled(True)
        self.pull_now_btn.setEnabled(True)
        ok, msg = result
        self.gh_status_label.setText(f"{'✅' if ok else '❌'} {msg}")
        self.gh_status_label.setStyleSheet("color: #6EE7B7;" if ok else "color: #FCA5A5;")

    def _on_pull_now(self) -> None:
        ext = self._current_ext_config()
        self.test_gh_btn.setEnabled(False)
        self.pull_now_btn.setEnabled(False)
        self.gh_status_label.setText("Đang Clone / Pull từ GitHub...")
        self.gh_status_label.setStyleSheet("color: #93C5FD;")

        worker = FunctionWorker(GitHubExtensionSync.sync, ext)
        self._worker = worker
        worker.finished_ok.connect(self._on_pull_done)
        worker.failed.connect(self._on_gh_error)
        worker.start()

    def _on_pull_done(self, result: SyncResult) -> None:
        self.test_gh_btn.setEnabled(True)
        self.pull_now_btn.setEnabled(True)
        self._refresh_ext_preview()
        if result.ok:
            msg = (
                f"✅ Đồng bộ thành công ({result.new_commit or 'OK'})"
                + (f": {result.commit_message}" if result.commit_message else "")
            )
            self.gh_status_label.setText(msg)
            self.gh_status_label.setStyleSheet("color: #6EE7B7;")
        else:
            self.gh_status_label.setText(f"❌ {result.error}")
            self.gh_status_label.setStyleSheet("color: #FCA5A5;")

    def _on_gh_error(self, err: str) -> None:
        self.test_gh_btn.setEnabled(True)
        self.pull_now_btn.setEnabled(True)
        self.gh_status_label.setText(f"❌ {err}")
        self.gh_status_label.setStyleSheet("color: #FCA5A5;")

    def _on_download_cft(self) -> None:
        self.download_cft_btn.setEnabled(False)
        self.dl_progress.setVisible(True)
        self.dl_progress.setValue(0)
        self.dl_status_label.setText("Đang bắt đầu tải Chrome for Testing...")

        worker = FunctionWorker(self._download_cft_task)
        self._worker = worker
        worker.progress.connect(self._on_dl_progress)
        worker.finished_ok.connect(self._on_dl_done)
        worker.failed.connect(self._on_dl_failed)
        worker.start()

    def _download_cft_task(self) -> str:
        def _cb(msg: str, pct: int) -> None:
            if self._worker is not None:
                self._worker.progress.emit(msg, pct)

        exe_path = download_chrome_for_testing(self._data_dir, progress_cb=_cb)
        return str(exe_path)

    def _on_dl_progress(self, msg: str, pct: int) -> None:
        self.dl_progress.setValue(pct)
        self.dl_status_label.setText(msg)

    def _on_dl_done(self, exe_path: str) -> None:
        self.download_cft_btn.setEnabled(True)
        self.dl_progress.setValue(100)
        self.dl_status_label.setText(f"✅ Đã tải xong: {exe_path}")
        self.chrome_path_edit.setText(exe_path)
        self._populate_detected_browsers()

    def _on_dl_failed(self, err: str) -> None:
        self.download_cft_btn.setEnabled(True)
        self.dl_status_label.setText(f"❌ Tải thất bại: {err}")

    def _on_save(self) -> None:
        chrome_path = self.chrome_path_edit.text().strip()
        if chrome_path and not Path(chrome_path).is_file():
            QMessageBox.warning(
                self, "Đường dẫn Chrome không tồn tại", f"Không tìm thấy file: {chrome_path}"
            )
            return
        self._config.chrome_binary_path = chrome_path
        raw_mode = self.load_mode_combo.currentData() or ExtensionLoadMode.CDP_PIPE.value
        self._config.extension_load_mode = (
            raw_mode if isinstance(raw_mode, ExtensionLoadMode) else ExtensionLoadMode(str(raw_mode))
        )
        self._config.embed_browsers = self.embed_chk.isChecked()
        self._config.throttle_hidden_tabs = self.throttle_hidden_chk.isChecked()
        self._config.auto_reload_on_crash = self.auto_reload_crash_chk.isChecked()
        self._config.portrait_width = int(self.portrait_width_spin.value())
        self._config.batch_delay_seconds = int(self.batch_delay_spin.value())
        self._config.extension = self._current_ext_config()
        self.accept()

    def get_config(self) -> AppConfig:
        return self._config
