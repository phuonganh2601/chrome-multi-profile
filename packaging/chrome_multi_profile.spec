# -*- mode: python ; coding: utf-8 -*-
"""Cross-platform PyInstaller spec for Chrome Multi-Profile Manager (Windows & Ubuntu)."""

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ASSETS_DIR = ROOT / "src" / "cmp_app" / "assets"
WIN_ICON = str(ASSETS_DIR / "app_icon.ico") if sys.platform == "win32" else None

hiddenimports = [
    *collect_submodules("asyncssh"),
    "cryptography.fernet",
    "psutil",
    "websocket",
    "PySide6.QtSvg",
]
if sys.platform.startswith("linux"):
    hiddenimports.extend(["Xlib", "Xlib.display", "Xlib.X"])

# Exclude heavy unused Qt addons (we embed real Chrome instead of QtWebEngine)
excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSql",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "tkinter",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[(str(ASSETS_DIR), "cmp_app/assets")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ChromeMultiProfile",
    icon=WIN_ICON,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ChromeMultiProfile",
)
