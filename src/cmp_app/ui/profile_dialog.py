"""Dialog for creating/editing a Chrome Profile and its HTTP/SOCKS4/SOCKS5/SSH proxy."""

from __future__ import annotations

import copy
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
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from cmp_app.constants import PROFILE_COLORS
from cmp_app.models import ProfileConfig, ProxyConfig, ProxyType
from cmp_app.proxy.manager import ProxyBridgeManager, ProxyTestResult
from cmp_app.proxy.parser import parse_proxy_string
from cmp_app.ui.workers import FunctionWorker

_DEFAULT_PORTS = {
    ProxyType.DIRECT: 0,
    ProxyType.HTTP: 8080,
    ProxyType.HTTPS: 443,
    ProxyType.SOCKS4: 1080,
    ProxyType.SOCKS5: 1080,
    ProxyType.SSH: 22,
}


class ProfileDialog(QDialog):
    """Create or edit a ProfileConfig with full proxy configuration and live proxy testing."""

    def __init__(
        self,
        proxy_manager: ProxyBridgeManager,
        profile: ProfileConfig | None = None,
        default_name: str = "Profile 1",
        default_color: str = PROFILE_COLORS[0],
        dialog_title: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._proxy_manager = proxy_manager
        self._is_edit = profile is not None
        self._profile = (
            copy.deepcopy(profile)
            if profile is not None
            else ProfileConfig(name=default_name, color_tag=default_color)
        )
        self._test_worker: FunctionWorker | None = None

        if dialog_title:
            self.setWindowTitle(dialog_title)
        else:
            self.setWindowTitle(
                f"Cấu hình Profile: {self._profile.name}"
                if self._is_edit
                else "Thêm Chrome Profile mới"
            )
        self.setMinimumWidth(540)
        self._build_ui()
        self._populate()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        # --- General Info ---
        info_group = QGroupBox("Thông tin Profile")
        info_form = QFormLayout(info_group)
        info_form.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Ví dụ: Profile 1 - US")
        info_form.addRow("Tên Profile:", self.name_edit)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://www.google.com")
        info_form.addRow("URL mặc định:", self.url_edit)

        color_row = QHBoxLayout()
        self.color_combo = QComboBox()
        for idx, hex_color in enumerate(PROFILE_COLORS, start=1):
            self.color_combo.addItem(f"Màu #{idx} ({hex_color})", hex_color)
        color_row.addWidget(self.color_combo)
        info_form.addRow("Nhãn màu Tab:", color_row)

        self.extra_args_edit = QLineEdit()
        self.extra_args_edit.setPlaceholderText("Tùy chọn: --lang=en-US --window-size=1280,800")
        info_form.addRow("Chrome Flags thêm:", self.extra_args_edit)

        root.addWidget(info_group)

        # --- Proxy Settings ---
        proxy_group = QGroupBox("Cấu hình Proxy (HTTP / HTTPS / SOCKS4 / SOCKS5 / SSH)")
        proxy_layout = QVBoxLayout(proxy_group)
        proxy_layout.setSpacing(8)

        self.proxy_enabled_chk = QCheckBox("Bật Proxy cho profile này")
        self.proxy_enabled_chk.toggled.connect(self._on_proxy_toggle)
        proxy_layout.addWidget(self.proxy_enabled_chk)

        # Quick paste row
        paste_row = QHBoxLayout()
        self.quick_paste_edit = QLineEdit()
        self.quick_paste_edit.setPlaceholderText(
            "Dán nhanh: socks5://user:pass@1.2.3.4:1080 | ssh://user:pass@1.2.3.4:22 | host:port:user:pass"
        )
        self.parse_btn = QPushButton("Phân tích")
        self.parse_btn.setAutoDefault(False)
        self.parse_btn.setFixedSize(112, 32)
        self.parse_btn.clicked.connect(self._on_quick_parse)
        paste_row.addWidget(self.quick_paste_edit, 1)
        paste_row.addWidget(self.parse_btn)
        proxy_layout.addLayout(paste_row)

        proxy_form = QFormLayout()
        proxy_form.setSpacing(8)

        self.type_combo = QComboBox()
        for pt in ProxyType:
            self.type_combo.addItem(pt.label, pt.value)
        self.type_combo.currentIndexChanged.connect(self._on_proxy_type_changed)
        proxy_form.addRow("Giao thức:", self.type_combo)

        host_port_row = QHBoxLayout()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("IP hoặc Domain (vd: 192.168.1.10)")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(0, 65535)
        self.port_spin.setFixedWidth(100)
        host_port_row.addWidget(self.host_edit, 1)
        host_port_row.addWidget(QLabel("Port:"))
        host_port_row.addWidget(self.port_spin)
        proxy_form.addRow("Host / Port:", host_port_row)

        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("Username (để trống nếu không cần auth)")
        proxy_form.addRow("Username:", self.user_edit)

        pass_row = QHBoxLayout()
        self.pass_edit = QLineEdit()
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pass_edit.setPlaceholderText("Password (được mã hóa khi lưu)")
        self.toggle_pass_btn = QPushButton("Hiện")
        self.toggle_pass_btn.setAutoDefault(False)
        self.toggle_pass_btn.setFixedSize(112, 32)
        self.toggle_pass_btn.clicked.connect(self._toggle_password_visibility)
        pass_row.addWidget(self.pass_edit, 1)
        pass_row.addWidget(self.toggle_pass_btn)
        proxy_form.addRow("Password:", pass_row)

        key_row = QHBoxLayout()
        self.ssh_key_edit = QLineEdit()
        self.ssh_key_edit.setPlaceholderText("Tùy chọn: đường dẫn SSH Private Key (cho SSH)")
        self.ssh_key_btn = QPushButton("Chọn file...")
        self.ssh_key_btn.setAutoDefault(False)
        self.ssh_key_btn.setFixedSize(112, 32)
        self.ssh_key_btn.clicked.connect(self._browse_ssh_key)
        key_row.addWidget(self.ssh_key_edit, 1)
        key_row.addWidget(self.ssh_key_btn)
        proxy_form.addRow("SSH Private Key:", key_row)

        proxy_layout.addLayout(proxy_form)

        # Test proxy row
        test_row = QHBoxLayout()
        self.test_btn = QPushButton("Test Proxy / Kiểm tra IP")
        from PySide6.QtCore import QSize
        from cmp_app.ui.icons import get_icon

        self.test_btn.setIcon(get_icon("activity", size=15))
        self.test_btn.setIconSize(QSize(15, 15))
        self.test_btn.setAutoDefault(False)
        self.test_btn.setFixedHeight(34)
        self.test_btn.clicked.connect(self._on_test_proxy)
        self.test_result_label = QLabel("")
        self.test_result_label.setWordWrap(True)
        self.test_result_label.setProperty("role", "muted")
        test_row.addWidget(self.test_btn)
        test_row.addWidget(self.test_result_label, 1)
        proxy_layout.addLayout(test_row)

        root.addWidget(proxy_group)

        # --- Footer buttons ---
        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Hủy")
        cancel_btn.setAutoDefault(False)
        cancel_btn.setFixedSize(118, 34)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Lưu Profile")
        save_btn.setDefault(True)
        save_btn.setFixedSize(118, 34)
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def _current_proxy_type(self) -> ProxyType:
        raw = self.type_combo.currentData()
        if isinstance(raw, ProxyType):
            return raw
        try:
            return ProxyType(str(raw or ProxyType.DIRECT.value).lower())
        except ValueError:
            return ProxyType.DIRECT

    def _populate(self) -> None:
        self.name_edit.setText(self._profile.name)
        self.url_edit.setText(self._profile.startup_url)
        self.extra_args_edit.setText(self._profile.extra_args)

        idx = self.color_combo.findData(self._profile.color_tag)
        if idx >= 0:
            self.color_combo.setCurrentIndex(idx)

        proxy = self._profile.proxy
        self.proxy_enabled_chk.blockSignals(True)
        self.type_combo.blockSignals(True)
        try:
            self.proxy_enabled_chk.setChecked(
                proxy.enabled and proxy.proxy_type != ProxyType.DIRECT
            )
            type_idx = self.type_combo.findData(proxy.proxy_type.value)
            if type_idx >= 0:
                self.type_combo.setCurrentIndex(type_idx)
        finally:
            self.proxy_enabled_chk.blockSignals(False)
            self.type_combo.blockSignals(False)

        self.host_edit.setText(proxy.host)
        self.port_spin.setValue(proxy.port)
        self.user_edit.setText(proxy.username)
        self.pass_edit.setText(proxy.password)
        self.ssh_key_edit.setText(proxy.ssh_private_key_path)
        self._refresh_proxy_fields_state()

    def _on_proxy_toggle(self, checked: bool) -> None:
        if checked and self._current_proxy_type() == ProxyType.DIRECT:
            idx = self.type_combo.findData(ProxyType.SOCKS5.value)
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
        self._refresh_proxy_fields_state()

    def _on_proxy_type_changed(self) -> None:
        pt = self._current_proxy_type()
        if pt == ProxyType.DIRECT:
            self.proxy_enabled_chk.setChecked(False)
        elif not self.proxy_enabled_chk.isChecked():
            self.proxy_enabled_chk.setChecked(True)

        # Auto-fill sensible default port if port is currently 0 or another protocol's default
        if self.port_spin.value() in (0, 22, 443, 1080, 8080):
            self.port_spin.setValue(_DEFAULT_PORTS.get(pt, 8080))
        self._refresh_proxy_fields_state()

    def _refresh_proxy_fields_state(self) -> None:
        enabled = self.proxy_enabled_chk.isChecked()
        pt = self._current_proxy_type()
        active = enabled and pt != ProxyType.DIRECT
        for widget in (
            self.quick_paste_edit,
            self.parse_btn,
            self.type_combo,
            self.host_edit,
            self.port_spin,
            self.user_edit,
        ):
            widget.setEnabled(enabled)
        self.pass_edit.setEnabled(active and pt != ProxyType.SOCKS4)
        self.toggle_pass_btn.setEnabled(active and pt != ProxyType.SOCKS4)
        is_ssh = active and pt == ProxyType.SSH
        self.ssh_key_edit.setEnabled(is_ssh)
        self.ssh_key_btn.setEnabled(is_ssh)

    def _toggle_password_visibility(self) -> None:
        if self.pass_edit.echoMode() == QLineEdit.EchoMode.Password:
            self.pass_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.toggle_pass_btn.setText("Ẩn")
        else:
            self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.toggle_pass_btn.setText("Hiện")

    def _browse_ssh_key(self) -> None:
        import sys

        opts = QFileDialog.Option(0)
        if sys.platform.startswith("linux"):
            opts |= QFileDialog.Option.DontUseNativeDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn SSH Private Key", "", options=opts
        )
        if path:
            self.ssh_key_edit.setText(path)

    def _on_quick_parse(self) -> None:
        raw = self.quick_paste_edit.text().strip()
        if not raw:
            return
        try:
            cur_type = self._current_proxy_type()
            parsed = parse_proxy_string(raw, default_type=cur_type)
            self.proxy_enabled_chk.setChecked(True)
            idx = self.type_combo.findData(parsed.proxy_type.value)
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
            self.host_edit.setText(parsed.host)
            self.port_spin.setValue(parsed.port)
            self.user_edit.setText(parsed.username)
            self.pass_edit.setText(parsed.password)
            self.test_result_label.setText("Đã phân tích chuỗi proxy thành công.")
            self.test_result_label.setStyleSheet("color: #6EE7B7;")
        except ValueError as exc:
            QMessageBox.warning(self, "Lỗi phân tích Proxy", str(exc))

    def _build_proxy_config(self) -> ProxyConfig:
        enabled = self.proxy_enabled_chk.isChecked()
        pt = self._current_proxy_type()
        if not enabled or pt == ProxyType.DIRECT:
            return ProxyConfig(proxy_type=ProxyType.DIRECT, enabled=False)
        return ProxyConfig(
            proxy_type=pt,
            host=self.host_edit.text().strip(),
            port=int(self.port_spin.value()),
            username=self.user_edit.text().strip(),
            password=self.pass_edit.text(),
            ssh_private_key_path=self.ssh_key_edit.text().strip(),
            enabled=True,
        )

    def _on_test_proxy(self) -> None:
        proxy = self._build_proxy_config()
        if proxy.enabled and (not proxy.host or proxy.port <= 0):
            QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng nhập Host và Port hợp lệ.")
            return
        self.test_btn.setEnabled(False)
        self.test_result_label.setText("Đang kiểm tra kết nối & IP đầu ra...")
        self.test_result_label.setStyleSheet("color: #93C5FD;")

        worker = FunctionWorker(self._proxy_manager.test_proxy, proxy)
        self._test_worker = worker
        worker.finished_ok.connect(self._on_test_proxy_done)
        worker.failed.connect(self._on_test_proxy_err)
        worker.start()

    def _on_test_proxy_done(self, result: ProxyTestResult) -> None:
        self.test_btn.setEnabled(True)
        if result.ok:
            loc = f" ({result.country})" if result.country else ""
            isp = f" · {result.isp}" if result.isp else ""
            self.test_result_label.setText(
                f"✅ IP: {result.ip}{loc}{isp} — {result.latency_ms} ms"
            )
            self.test_result_label.setStyleSheet("color: #6EE7B7;")
        else:
            self.test_result_label.setText(f"❌ Thất bại: {result.error}")
            self.test_result_label.setStyleSheet("color: #FCA5A5;")

    def _on_test_proxy_err(self, err: str) -> None:
        self.test_btn.setEnabled(True)
        self.test_result_label.setText(f"❌ Lỗi: {err}")
        self.test_result_label.setStyleSheet("color: #FCA5A5;")

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Thiếu tên Profile", "Vui lòng nhập tên cho profile.")
            return
        proxy = self._build_proxy_config()
        if proxy.enabled and (not proxy.host or proxy.port <= 0):
            QMessageBox.warning(
                self, "Proxy chưa hợp lệ", "Vui lòng nhập đầy đủ Host và Port (1-65535)."
            )
            return

        self._profile.name = name
        self._profile.startup_url = self.url_edit.text().strip() or "https://www.google.com"
        self._profile.color_tag = str(self.color_combo.currentData() or PROFILE_COLORS[0])
        self._profile.extra_args = self.extra_args_edit.text().strip()
        self._profile.proxy = proxy
        self.accept()

    def done(self, result: int) -> None:
        if self._test_worker is not None and self._test_worker.isRunning():
            try:
                self._test_worker.finished_ok.disconnect()
                self._test_worker.failed.disconnect()
            except Exception:
                pass
            self._test_worker.setParent(None)
        super().done(result)

    def get_profile(self) -> ProfileConfig:
        return self._profile
