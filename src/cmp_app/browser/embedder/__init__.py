"""Cross-platform native Chrome window embedders (Win32 and Linux X11/XWayland)."""

from __future__ import annotations

import sys

from .base import NullWindowEmbedder, WindowEmbedder


def create_window_embedder() -> WindowEmbedder:
    """Create the appropriate OS window embedder for the current platform."""
    if sys.platform == "win32":
        from .win32_embedder import Win32WindowEmbedder

        return Win32WindowEmbedder()
    if sys.platform.startswith("linux"):
        from .linux_x11_embedder import LinuxX11WindowEmbedder

        embedder = LinuxX11WindowEmbedder()
        if embedder.is_available():
            return embedder
    return NullWindowEmbedder()


__all__ = ["NullWindowEmbedder", "WindowEmbedder", "create_window_embedder"]
