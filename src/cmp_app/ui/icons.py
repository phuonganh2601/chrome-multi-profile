"""Crisp vector SVG icon registry and app icon loader (works from source & PyInstaller)."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Clean 24x24 stroke-based SVG icon paths (consistent on Windows & Ubuntu)
_SVG_PATHS: dict[str, str] = {
    "git_pull": (
        '<path d="M12 3v12"/>'
        '<path d="m7 10 5 5 5-5"/>'
        '<path d="M4 19h16"/>'
    ),
    "refresh": (
        '<path d="M21 12a9 9 0 1 1-2.64-6.36"/>'
        '<path d="M21 3v6h-6"/>'
    ),
    "reload_page": (
        '<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/>'
        '<path d="M21 3v5h-5"/>'
        '<path d="M21 12a9 9 0 0 1-15 6.7L3 16"/>'
        '<path d="M3 21v-5h5"/>'
    ),
    "play": '<polygon points="6,4 20,12 6,20" fill="{color}" stroke="{color}"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2" fill="{color}" stroke="{color}"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06'
        'a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09'
        'A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83'
        'l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09'
        'A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83'
        'l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09'
        'a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83'
        'l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09'
        'a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "sliders": (
        '<line x1="4" y1="6" x2="20" y2="6"/>'
        '<circle cx="9" cy="6" r="2" fill="{color}"/>'
        '<line x1="4" y1="12" x2="20" y2="12"/>'
        '<circle cx="15" cy="12" r="2" fill="{color}"/>'
        '<line x1="4" y1="18" x2="20" y2="18"/>'
        '<circle cx="10" cy="18" r="2" fill="{color}"/>'
    ),
    "trash": (
        '<path d="M3 6h18"/>'
        '<path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/>'
        '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
        '<path d="M10 11v6"/><path d="M14 11v6"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M3 12h18"/>'
        '<path d="M12 3a14 14 0 0 1 0 18"/>'
        '<path d="M12 3a14 14 0 0 0 0 18"/>'
    ),
    "detach": (
        '<path d="M15 3h6v6"/>'
        '<path d="M10 14 21 3"/>'
        '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
    ),
    "dock": (
        '<path d="M9 15H3v6"/>'
        '<path d="M14 10 3 21"/>'
        '<path d="M21 11V5a2 2 0 0 0-2-2h-6"/>'
        '<path d="M21 15v4a2 2 0 0 1-2 2h-6"/>'
    ),
    "home": (
        '<path d="M3 10.5 12 3l9 7.5"/>'
        '<path d="M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"/>'
    ),
    "tab": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M3 9h18"/>'
        '<path d="M9 4v5"/>'
    ),
    "sidebar": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M9 4v16"/>'
    ),
    "terminal": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="m7 10 3 3-3 3"/>'
        '<path d="M13 16h4"/>'
    ),
    "puzzle": (
        '<path d="M19.439 7.85c-.049.322.059.648.289.878l1.568 1.568c.47.47.706 1.087.706 1.704s-.235 1.233-.706 1.704l-1.611 1.611a.98.98 0 0 1-.837.276c-.47-.07-.802-.48-.968-.925a2.5 2.5 0 1 0-3.214 3.214c.446.166.855.497.925.968a.979.979 0 0 1-.276.837l-1.61 1.61a2.404 2.404 0 0 1-1.705.707 2.402 2.402 0 0 1-1.704-.706l-1.568-1.568a1.026 1.026 0 0 0-.877-.29c-.493.074-.84.504-1.02.968a2.5 2.5 0 1 1-3.237-3.237c.464-.18.894-.527.967-1.02a1.026 1.026 0 0 0-.289-.877l-1.568-1.568A2.402 2.402 0 0 1 1.998 12c0-.617.236-1.234.706-1.704L4.23 8.77c.24-.24.581-.353.917-.303.515.077.877.528 1.073 1.01a2.5 2.5 0 1 0 3.259-3.259c-.482-.196-.933-.558-1.01-1.073-.05-.336.062-.676.303-.917l1.525-1.525A2.402 2.402 0 0 1 12 1.998c.617 0 1.234.236 1.704.706l1.568 1.568c.23.23.556.338.877.29.493-.074.84-.504 1.02-.968a2.5 2.5 0 1 1 3.237 3.237c-.464.18-.894.527-.967 1.02Z"/>'
    ),
    "link": (
        '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
        '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'
    ),
    "download": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="7 10 12 15 17 10"/>'
        '<line x1="12" y1="15" x2="12" y2="3"/>'
    ),
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "activity": '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
    "folder": (
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
    ),
    "close": (
        '<line x1="18" y1="6" x2="6" y2="18"/>'
        '<line x1="6" y1="6" x2="18" y2="18"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="13" height="13" rx="2" ry="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "more": (
        '<circle cx="12" cy="5" r="1.5" fill="{color}"/>'
        '<circle cx="12" cy="12" r="1.5" fill="{color}"/>'
        '<circle cx="12" cy="19" r="1.5" fill="{color}"/>'
    ),
    "portrait": (
        '<rect x="6" y="2" width="12" height="20" rx="2"/>'
        '<line x1="10" y1="18" x2="14" y2="18"/>'
    ),
    "landscape": (
        '<rect x="2" y="5" width="20" height="14" rx="2"/>'
        '<line x1="18" y1="10" x2="18" y2="14"/>'
    ),
    "win_min": '<line x1="5" y1="12" x2="19" y2="12"/>',
    "win_max": '<rect x="5" y="5" width="14" height="14" rx="1.5"/>',
    "win_restore": (
        '<rect x="5" y="8" width="11" height="11" rx="1.5"/>'
        '<path d="M8 8V6.5A1.5 1.5 0 0 1 9.5 5H17.5A1.5 1.5 0 0 1 19 6.5V14.5A1.5 1.5 0 0 1 17.5 16H16"/>'
    ),
    "chevron_down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron_left": '<polyline points="15 18 9 12 15 6"/>',
    "chevron_right": '<polyline points="9 18 15 12 9 6"/>',
}


def get_assets_dir() -> Path:
    """Resolve the bundled assets directory both from source and PyInstaller _MEIPASS."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "cmp_app" / "assets"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent.parent / "assets"


@lru_cache(maxsize=128)
def get_icon(name: str, color: str = "#F8FAFC", size: int = 16) -> QIcon:
    """Render a crisp HiDPI vector SVG icon into a QIcon."""
    body = _SVG_PATHS.get(name)
    if not body:
        return QIcon()
    svg_xml = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round">'
        f"{body.format(color=color)}"
        f"</svg>"
    )
    renderer = QSvgRenderer(QByteArray(svg_xml.encode("utf-8")))
    icon = QIcon()
    for scale in (1, 2):
        px = size * scale
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter, QRectF(0, 0, px, px))
        painter.end()
        pm.setDevicePixelRatio(scale)
        icon.addPixmap(pm)
    return icon


def get_dot_icon(color: str, size: int = 12) -> QIcon:
    """Create a crisp colored dot icon for profile tabs."""
    svg_xml = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
        f'<circle cx="8" cy="8" r="5" fill="{color}"/>'
        f"</svg>"
    )
    renderer = QSvgRenderer(QByteArray(svg_xml.encode("utf-8")))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def get_app_icon() -> QIcon:
    """Load the application icon for window titlebar and OS taskbar."""
    assets = get_assets_dir()
    icon = QIcon()
    ico_path = assets / "app_icon.ico"
    png_path = assets / "app_icon.png"
    svg_path = assets / "app_icon.svg"

    if sys.platform == "win32" and ico_path.is_file():
        icon = QIcon(str(ico_path))
        if not icon.isNull():
            return icon
    if png_path.is_file():
        icon = QIcon(str(png_path))
        if not icon.isNull():
            return icon
    if svg_path.is_file():
        renderer = QSvgRenderer(str(svg_path))
        for sz in (16, 24, 32, 48, 64, 128, 256):
            pm = QPixmap(sz, sz)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            renderer.render(painter, QRectF(0, 0, sz, sz))
            painter.end()
            icon.addPixmap(pm)
    return icon
