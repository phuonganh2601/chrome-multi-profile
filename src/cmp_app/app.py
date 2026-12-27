"""Application bootstrapper handling Ubuntu Wayland -> XWayland compatibility before Qt init."""

from __future__ import annotations

import os
import sys


def configure_qt_platform_for_embedding() -> None:
    """Force Qt onto XCB (XWayland) on Linux Wayland sessions so XReparentWindow works."""
    if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORM"):
        session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
        if session_type == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
            if os.environ.get("DISPLAY"):
                os.environ["QT_QPA_PLATFORM"] = "xcb"


def main() -> int:
    configure_qt_platform_for_embedding()

    from PySide6.QtWidgets import QApplication

    from cmp_app.constants import APP_NAME, APP_TITLE
    from cmp_app.ui.main_window import MainWindow
    from cmp_app.ui.theme import DARK_STYLESHEET

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_TITLE)
    app.setStyleSheet(DARK_STYLESHEET)

    window = MainWindow()
    window.show()
    return app.exec()
