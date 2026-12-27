"""Application bootstrapper handling Windows AppUserModelID, Ubuntu Wayland->XWayland, and app icon."""

from __future__ import annotations

import os
import sys


def configure_platform_before_qt() -> None:
    """Apply OS-specific settings that must run before instantiating QApplication."""
    if sys.platform == "win32":
        # Ensure Windows Taskbar displays our custom icon & groups windows properly
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "ChromeMultiProfile.Manager.1"
            )
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        # Avoid loading GTK3/GVFS platformtheme (app uses its own Fusion Dark Theme),
        # preventing GLib/GVFS ABI conflicts across different Ubuntu versions.
        os.environ["QT_QPA_PLATFORMTHEME"] = ""
        if not os.environ.get("QT_QPA_PLATFORM"):
            session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
            if session_type == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
                if os.environ.get("DISPLAY"):
                    os.environ["QT_QPA_PLATFORM"] = "xcb"


def _install_error_logger() -> None:
    import traceback
    from datetime import datetime
    from cmp_app.constants import get_app_data_dir

    orig_hook = sys.excepthook

    def _hook(exc_type, exc_value, exc_tb) -> None:
        try:
            log_file = get_app_data_dir() / "app_errors.log"
            with open(log_file, "a", encoding="utf-8") as fh:
                fh.write(f"\n--- {datetime.now().isoformat()} ---\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=fh)
        except Exception:
            pass
        orig_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def main() -> int:
    configure_platform_before_qt()
    _install_error_logger()

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from cmp_app.constants import APP_NAME, APP_TITLE
    from cmp_app.ui.icons import get_app_icon
    from cmp_app.ui.main_window import MainWindow
    from cmp_app.ui.theme import DARK_STYLESHEET

    if sys.platform.startswith("linux"):
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)

    app = QApplication(sys.argv)
    if sys.platform.startswith("linux"):
        app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_TITLE)
    app.setStyleSheet(DARK_STYLESHEET)

    app_icon = get_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    window = MainWindow()
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window.show()
    return app.exec()
