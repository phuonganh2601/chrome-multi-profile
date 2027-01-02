"""Modern dark QSS theme for Chrome Multi-Profile Manager."""

DARK_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "Segoe UI", "Ubuntu", "Inter", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #E2E8F0;
}

QToolBar {
    background-color: #1E293B;
    border-bottom: 1px solid #334155;
    spacing: 8px;
    padding: 6px 10px;
}

QPushButton {
    background-color: #334155;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 5px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #475569;
    border-color: #64748B;
}
QPushButton:pressed {
    background-color: #1E293B;
}
QPushButton:disabled {
    background-color: #1E293B;
    color: #64748B;
    border-color: #334155;
}

QPushButton[variant="primary"] {
    background-color: #2563EB;
    border-color: #3B82F6;
    color: #FFFFFF;
}
QPushButton[variant="primary"]:hover {
    background-color: #1D4ED8;
}

QPushButton[variant="success"] {
    background-color: #059669;
    border-color: #10B981;
    color: #FFFFFF;
}
QPushButton[variant="success"]:hover {
    background-color: #047857;
}

QPushButton[variant="danger"] {
    background-color: #DC2626;
    border-color: #EF4444;
    color: #FFFFFF;
}
QPushButton[variant="danger"]:hover {
    background-color: #B91C1C;
}

QPushButton[variant="ghost"] {
    background-color: #162033;
    border: 1px solid #334155;
    color: #CBD5E1;
    padding: 4px 10px;
}
QPushButton[variant="ghost"]:hover {
    background-color: #243247;
    border-color: #475569;
    color: #F8FAFC;
}
QPushButton[variant="ghost"]:checked {
    background-color: #1E3A5F;
    border-color: #3B82F6;
    color: #93C5FD;
}

QPushButton[compact="true"] {
    padding: 3px 8px;
}

QPushButton[iconOnly="true"] {
    padding: 0px;
}

QPushButton[tabClose="true"] {
    background-color: transparent;
    border: none;
    border-radius: 4px;
    padding: 0px;
}
QPushButton[tabClose="true"]:hover {
    background-color: #DC2626;
}
QPushButton[tabClose="true"]:pressed {
    background-color: #B91C1C;
}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #2563EB;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border-color: #3B82F6;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    background-color: #0F172A;
    color: #64748B;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #475569;
    selection-background-color: #2563EB;
}

QWidget#FramelessRoot {
    background-color: #0F172A;
    border: 1px solid #334155;
}
QWidget#FramelessRoot[maximized="true"] {
    border: none;
}

QPushButton[winCtrl="true"], QPushButton[winCtrl="close"] {
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
    min-width: 46px;
    max-width: 46px;
    min-height: 41px;
    max-height: 41px;
}
QPushButton[winCtrl="true"]:hover {
    background-color: #334155;
}
QPushButton[winCtrl="close"]:hover {
    background-color: #DC2626;
}
QPushButton[winCtrl="true"]:pressed, QPushButton[winCtrl="close"]:pressed {
    background-color: #475569;
}

QTabWidget::pane {
    border: none;
    border-top: 1px solid #334155;
    background-color: #0F172A;
}
QTabWidget::tab-bar {
    alignment: left;
}
QTabBar {
    background-color: #1E293B;
}
QPushButton#PinnedHomeBtn {
    background-color: #1E293B;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    margin-top: 4px;
    margin-right: 3px;
    padding: 0px;
    min-width: 42px;
    max-width: 42px;
    min-height: 36px;
    max-height: 36px;
}
QPushButton#PinnedHomeBtn:hover {
    background-color: #283548;
}
QPushButton#PinnedHomeBtn[active="true"] {
    background-color: #0F172A;
    border-color: #334155;
    border-bottom: 2px solid #0F172A;
}

QPushButton#PortraitTabDropdown {
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 0px 12px;
    margin-left: 4px;
    margin-right: 4px;
    min-height: 34px;
    max-height: 34px;
    font-size: 13px;
    font-weight: 600;
    text-align: left;
}
QPushButton#PortraitTabDropdown:hover {
    background-color: #1E293B;
    border-color: #475569;
}
QPushButton#PortraitTabDropdown:pressed {
    background-color: #283548;
}
QPushButton#PortraitTabDropdown[homeActive="true"] {
    background-color: #162033;
    color: #CBD5E1;
    border-color: #334155;
}

QPushButton[portraitNav="true"] {
    background-color: #0F172A;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 0px;
    margin-right: 3px;
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
}
QPushButton[portraitNav="true"]:hover {
    background-color: #1E293B;
    border-color: #475569;
}
QPushButton[portraitNav="true"]:pressed {
    background-color: #283548;
}
QPushButton[portraitNav="true"]:disabled {
    background-color: #162033;
    border-color: #1E293B;
}

QPushButton#PortraitTabClose {
    background-color: #0F172A;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 0px;
    margin-right: 4px;
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
}
QPushButton#PortraitTabClose:hover {
    background-color: #DC2626;
    border-color: #EF4444;
}
QPushButton#PortraitTabClose:pressed {
    background-color: #B91C1C;
}

QTabBar::tab {
    background-color: #1E293B;
    color: #94A3B8;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 6px 11px;
    margin-top: 4px;
    margin-right: 3px;
    height: 26px;
    font-size: 13px;
    font-weight: 500;
}
QTabBar::tab:selected {
    background-color: #0F172A;
    color: #F8FAFC;
    border-color: #334155;
    border-bottom: 2px solid #0F172A;
}
QTabBar[homeActive="true"]::tab:selected {
    background-color: #1E293B;
    color: #94A3B8;
    border-color: transparent;
    border-bottom: none;
}
QTabBar::tab:hover:!selected {
    background-color: #283548;
    color: #E2E8F0;
}
QTabBar::scroller {
    width: 64px;
}
QTabBar QToolButton {
    background-color: #1E293B;
    color: #CBD5E1;
    border: 1px solid #334155;
    border-radius: 4px;
    margin: 4px 1px;
}
QTabBar QToolButton:hover {
    background-color: #334155;
    color: #F8FAFC;
}
QTabBar QToolButton:disabled {
    background-color: #0F172A;
    color: #475569;
    border-color: #1E293B;
}

QGroupBox {
    border: 1px solid #334155;
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #CBD5E1;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 6px;
    color: #93C5FD;
}

QFrame[role="card"] {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}
QFrame[role="card"]:hover {
    border-color: #475569;
}

QFrame[role="tab_toolbar"] {
    background-color: #1E293B;
    border-bottom: 1px solid #334155;
}

QScrollArea {
    border: none;
    background-color: #0F172A;
}
QScrollArea > QWidget > QWidget {
    background-color: #0F172A;
}

QScrollBar:vertical {
    background: #0F172A;
    width: 8px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: #334155;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #475569;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background: #1E293B;
    height: 14px;
    margin: 0px;
    border-top: 1px solid #334155;
}
QScrollBar::handle:horizontal {
    background: #64748B;
    border-radius: 5px;
    min-width: 48px;
    margin: 2px;
}
QScrollBar::handle:horizontal:hover {
    background: #94A3B8;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QScrollArea#BrowserStageScroll QScrollBar:horizontal {
    background: #1E293B;
    height: 18px;
    margin: 0px 28px 0px 28px;
    border-top: 1px solid #475569;
}
QScrollArea#BrowserStageScroll QScrollBar::handle:horizontal {
    background: #3B82F6;
    border: 1px solid #60A5FA;
    border-radius: 6px;
    min-width: 72px;
    margin: 2px 4px;
}
QScrollArea#BrowserStageScroll QScrollBar::handle:horizontal:hover {
    background: #60A5FA;
    border-color: #93C5FD;
}
QScrollArea#BrowserStageScroll QScrollBar::handle:horizontal:pressed {
    background: #2563EB;
    border-color: #3B82F6;
}
QScrollArea#BrowserStageScroll QScrollBar::sub-line:horizontal {
    subcontrol-origin: margin;
    subcontrol-position: left;
    width: 28px;
    background: #0F172A;
    border-top: 1px solid #475569;
    border-right: 1px solid #334155;
}
QScrollArea#BrowserStageScroll QScrollBar::add-line:horizontal {
    subcontrol-origin: margin;
    subcontrol-position: right;
    width: 28px;
    background: #0F172A;
    border-top: 1px solid #475569;
    border-left: 1px solid #334155;
}
QScrollArea#BrowserStageScroll QScrollBar::sub-line:horizontal:hover,
QScrollArea#BrowserStageScroll QScrollBar::add-line:horizontal:hover {
    background: #334155;
}
QScrollArea#BrowserStageScroll QScrollBar::left-arrow:horizontal,
QScrollArea#BrowserStageScroll QScrollBar::right-arrow:horizontal {
    width: 0px;
    height: 0px;
    background: transparent;
}
QScrollArea#BrowserStageScroll QScrollBar::add-page:horizontal,
QScrollArea#BrowserStageScroll QScrollBar::sub-page:horizontal {
    background: #1E293B;
}

QSplitter::handle {
    background-color: #1E293B;
}
QSplitter::handle:hover {
    background-color: #3B82F6;
}

QProgressBar {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 5px;
    text-align: center;
    color: #F8FAFC;
    height: 18px;
}
QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 4px;
}

QLabel[role="muted"] {
    color: #94A3B8;
    font-size: 12px;
}
QLabel[role="badge"] {
    background-color: #334155;
    color: #E2E8F0;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
}
QLabel[role="pill_ok"] {
    background-color: #064E3B;
    color: #6EE7B7;
    border: 1px solid #059669;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel[role="pill_warn"] {
    background-color: #78350F;
    color: #FDE68A;
    border: 1px solid #D97706;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QMenu {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #475569;
    border-radius: 8px;
    padding: 4px;
}
QMenu::item {
    padding: 7px 14px;
    border-radius: 5px;
}
QMenu::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QMenu::separator {
    height: 1px;
    background-color: #334155;
    margin: 4px 8px;
}
QMenu#PortraitTabMenu::item {
    padding: 10px 16px;
    font-size: 13px;
    font-weight: 500;
}

QFrame[role="drawer"] {
    background-color: #0F172A;
    border: 1px solid #3B82F6;
    border-radius: 10px;
}
"""
