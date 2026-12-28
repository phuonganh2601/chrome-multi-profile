# -*- mode: python ; coding: utf-8 -*-
"""Cross-platform PyInstaller spec for Chrome Multi-Profile Manager (Windows & Ubuntu)."""

import os
import platform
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
extra_binaries = []

if sys.platform.startswith("linux"):
    hiddenimports.extend(["Xlib", "Xlib.display", "Xlib.X", "Xlib.Xatom"])

    # Bundle small, ABI-stable XCB utility libraries needed by Qt 6.5+ libqxcb.so
    # so the Linux archive runs out-of-the-box on clean Ubuntu VPS installs (x86_64 & aarch64).
    _XCB_HELPER_SONAMES = (
        "libxcb-cursor.so.0",
        "libxcb-icccm.so.4",
        "libxcb-util.so.1",
        "libxcb-image.so.0",
        "libxcb-keysyms.so.1",
        "libxcb-render-util.so.0",
        "libxcb-shape.so.0",
        "libxcb-xinerama.so.0",
        "libxkbcommon.so.0",
        "libxkbcommon-x11.so.0",
    )
    _MACHINE = platform.machine().lower()
    if _MACHINE in ("aarch64", "arm64"):
        _MULTIARCH = "aarch64-linux-gnu"
    else:
        _MULTIARCH = "x86_64-linux-gnu"

    _LIB_SEARCH_DIRS = (
        Path(f"/lib/{_MULTIARCH}"),
        Path(f"/usr/lib/{_MULTIARCH}"),
        Path("/usr/lib64"),
        Path("/usr/lib"),
    )
    for soname in _XCB_HELPER_SONAMES:
        for d in _LIB_SEARCH_DIRS:
            candidate = d / soname
            if candidate.exists():
                extra_binaries.append((str(candidate), "."))
                break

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
    binaries=extra_binaries,
    datas=[(str(ASSETS_DIR), "cmp_app/assets")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

if sys.platform.startswith("linux"):
    # Exclude host-ABI-sensitive GLib/GIO/GTK libraries and GTK3/Portal Qt platformthemes:
    # bundling Ubuntu 24.04's libglib-2.0.so.0 (2.80) breaks newer Ubuntu hosts (24.10+/25.04+)
    # whose system GVFS/GIO modules expect GLib 2.82+ symbols (e.g. g_variant_builder_init_static).
    _LINUX_EXCLUDED_PREFIXES = (
        "libglib-2.0.so",
        "libgio-2.0.so",
        "libgobject-2.0.so",
        "libgmodule-2.0.so",
        "libgthread-2.0.so",
        "libgtk-3.so",
        "libgdk-3.so",
        "libgdk_pixbuf",
        "libpango",
        "libcairo",
        "libatk",
        "libmount.so",
        "libblkid.so",
        "libselinux.so",
        "libsystemd.so",
        "libdbus-1.so",
        "libcap.so",
        "libuuid.so",
        "libqgtk3.so",
        "libqxdgdesktopportal.so",
    )

    def _keep_linux_binary(entry) -> bool:
        dest_name = os.path.basename(entry[0])
        src_name = os.path.basename(entry[1])
        return not (
            dest_name.startswith(_LINUX_EXCLUDED_PREFIXES)
            or src_name.startswith(_LINUX_EXCLUDED_PREFIXES)
        )

    a.binaries = [b for b in a.binaries if _keep_linux_binary(b)]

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
