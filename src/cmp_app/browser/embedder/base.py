"""Abstract base interface for embedding native Chrome windows into Qt tabs."""

from __future__ import annotations

from abc import ABC, abstractmethod


class WindowEmbedder(ABC):
    """Platform-specific window reparenting controller."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if native embedding is available in the current session."""

    @abstractmethod
    def find_browser_window(self, pid: int, wm_class: str = "") -> int | None:
        """Find the top-level native Chrome window ID for a launched profile."""

    @abstractmethod
    def embed(
        self,
        browser_win_id: int,
        container_win_id: int,
        width: int,
        height: int,
        top_crop: int = 0,
        visible: bool = True,
    ) -> bool:
        """Reparent the Chrome window inside the given Qt container widget."""

    @abstractmethod
    def resize(
        self, browser_win_id: int, width: int, height: int, top_crop: int | None = None
    ) -> None:
        """Synchronize the embedded Chrome window geometry with its container."""

    def prepare_clip_container(self, container_win_id: int) -> None:
        """Ensure an ancestor container clips native embedded child windows."""

    def detect_top_inset(self, browser_win_id: int) -> int:
        """Detect internal Chrome App-Mode titlebar height in physical pixels (0 if none)."""
        return 0

    def get_window_title(self, browser_win_id: int) -> str:
        """Return the current native title of the Chrome window (page title)."""
        return ""

    @abstractmethod
    def set_visible(self, browser_win_id: int, visible: bool) -> None:
        """Show or hide the embedded Chrome window when switching tabs."""

    def set_background_wake(self, browser_win_id: int, wake: bool) -> None:
        """Temporarily clear/restore OS minimized/hidden throttling while keeping the window visually hidden."""

    @abstractmethod
    def focus(self, browser_win_id: int) -> None:
        """Give input focus to the embedded Chrome window."""

    @abstractmethod
    def detach(self, browser_win_id: int) -> bool:
        """Restore the embedded Chrome window back to a normal floating OS window."""

    @abstractmethod
    def is_window_alive(self, browser_win_id: int) -> bool:
        """Return True if the native Chrome window still exists."""


class NullWindowEmbedder(WindowEmbedder):
    """Fallback embedder when native window embedding is unavailable."""

    def is_available(self) -> bool:
        return False

    def find_browser_window(self, pid: int, wm_class: str = "") -> int | None:
        return None

    def embed(
        self,
        browser_win_id: int,
        container_win_id: int,
        width: int,
        height: int,
        top_crop: int = 0,
        visible: bool = True,
    ) -> bool:
        return False

    def resize(
        self, browser_win_id: int, width: int, height: int, top_crop: int | None = None
    ) -> None:
        pass

    def set_visible(self, browser_win_id: int, visible: bool) -> None:
        pass

    def focus(self, browser_win_id: int) -> None:
        pass

    def detach(self, browser_win_id: int) -> bool:
        return False

    def is_window_alive(self, browser_win_id: int) -> bool:
        return False
