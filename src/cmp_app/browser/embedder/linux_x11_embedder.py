"""Linux X11 / XWayland window embedder using python-xlib XReparentWindow."""

from __future__ import annotations

import os
from typing import Any

import psutil

from .base import WindowEmbedder


class LinuxX11WindowEmbedder(WindowEmbedder):
    """Embeds Chrome X11 windows into Qt containers on Ubuntu (X11 or XWayland)."""

    def __init__(self) -> None:
        self._display: Any = None
        self._xlib_available = False
        self._top_crops: dict[int, int] = {}
        self._init_display()

    def _init_display(self) -> None:
        if not os.environ.get("DISPLAY"):
            return
        try:
            from Xlib import display as xdisplay  # type: ignore[import-untyped]

            self._display = xdisplay.Display()
            self._xlib_available = True
        except Exception:
            self._display = None
            self._xlib_available = False

    def is_available(self) -> bool:
        return self._xlib_available and self._display is not None

    def _collect_pid_tree(self, root_pid: int) -> set[int]:
        pids = {root_pid}
        try:
            proc = psutil.Process(root_pid)
            for child in proc.children(recursive=True):
                pids.add(child.pid)
        except Exception:
            pass
        return pids

    def _get_wm_pid(self, window: Any) -> int | None:
        try:
            atom = self._display.intern_atom("_NET_WM_PID")
            prop = window.get_full_property(atom, 0)
            if prop and prop.value:
                return int(prop.value[0])
        except Exception:
            pass
        return None

    def _iter_client_windows(self) -> list[Any]:
        """Collect top-level client windows via _NET_CLIENT_LIST with recursive fallback."""
        root = self._display.screen().root
        windows: list[Any] = []
        try:
            atom = self._display.intern_atom("_NET_CLIENT_LIST")
            prop = root.get_full_property(atom, 0)
            if prop and prop.value:
                for xid in prop.value:
                    windows.append(self._display.create_resource_object("window", int(xid)))
                return windows
        except Exception:
            pass

        # Fallback: walk root tree up to depth 3
        def _walk(win: Any, depth: int) -> None:
            if depth > 3:
                return
            try:
                children = win.query_tree().children
            except Exception:
                return
            for child in children:
                windows.append(child)
                _walk(child, depth + 1)

        _walk(root, 0)
        return windows

    def find_browser_window(self, pid: int, wm_class: str = "") -> int | None:
        if not self.is_available():
            return None
        target_pids = self._collect_pid_tree(pid)
        wm_class_lower = wm_class.lower().strip()

        for win in self._iter_client_windows():
            try:
                attrs = win.get_attributes()
                if attrs.map_state == 0:  # IsUnmapped
                    continue
                cls = win.get_wm_class()
                if wm_class_lower and cls:
                    cls_parts = [str(c).lower() for c in cls]
                    if any(wm_class_lower in part for part in cls_parts):
                        return int(win.id)

                win_pid = self._get_wm_pid(win)
                if win_pid in target_pids:
                    geom = win.get_geometry()
                    if geom.width >= 100 and geom.height >= 100:
                        return int(win.id)
            except Exception:
                continue
        return None

    def get_window_title(self, browser_win_id: int) -> str:
        if not self.is_available() or not browser_win_id:
            return ""
        try:
            win = self._display.create_resource_object("window", browser_win_id)
            net_wm_name = self._display.intern_atom("_NET_WM_NAME")
            utf8_str = self._display.intern_atom("UTF8_STRING")
            prop = win.get_full_property(net_wm_name, utf8_str)
            raw = ""
            if prop and prop.value:
                val = prop.value
                raw = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)
            else:
                name = win.get_wm_name()
                if name:
                    raw = name.decode("utf-8", errors="replace") if isinstance(name, bytes) else str(name)
            title = raw.strip()
            for suffix in (" - Google Chrome", " - Chromium", " - Google Chrome for Testing"):
                if title.endswith(suffix):
                    title = title[: -len(suffix)].strip()
            return title
        except Exception:
            return ""

    def _set_wm_hidden_state(self, browser_win: Any, hidden: bool) -> None:
        """Toggle _NET_WM_STATE_HIDDEN on a reparented X11 Chrome window.

        Because reparented child windows are no longer managed by the desktop WM,
        calling XUnmapWindow alone leaves _NET_WM_STATE empty and Chromium's
        X11Window::IsMinimized() stays False (keeping hidden tabs rendering at 60fps).
        Setting/clearing _NET_WM_STATE_HIDDEN triggers PropertyNotify -> WasHidden/WasShown,
        identical to minimizing a regular Chrome window on Ubuntu.
        """
        try:
            from Xlib import Xatom  # type: ignore[import-untyped]

            net_wm_state = self._display.intern_atom("_NET_WM_STATE")
            hidden_atom = self._display.intern_atom("_NET_WM_STATE_HIDDEN")

            existing: list[int] = []
            prop = browser_win.get_full_property(net_wm_state, Xatom.ATOM)
            if prop and prop.value:
                existing = [int(a) for a in prop.value if int(a) != int(hidden_atom)]

            if hidden:
                existing.append(int(hidden_atom))
                browser_win.change_property(net_wm_state, Xatom.ATOM, 32, existing)
            elif existing:
                browser_win.change_property(net_wm_state, Xatom.ATOM, 32, existing)
            else:
                browser_win.delete_property(net_wm_state)
        except Exception:
            pass

    def embed(
        self,
        browser_win_id: int,
        container_win_id: int,
        width: int,
        height: int,
        top_crop: int = 0,
        visible: bool = True,
    ) -> bool:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return False
        try:
            crop = max(0, int(top_crop))
            self._top_crops[browser_win_id] = crop

            browser_win = self._display.create_resource_object("window", browser_win_id)
            container_win = self._display.create_resource_object("window", container_win_id)

            browser_win.unmap()
            self._display.sync()
            browser_win.reparent(container_win, 0, -crop)
            browser_win.configure(
                x=0,
                y=-crop,
                width=max(1, int(width)),
                height=max(1, int(height) + crop),
                border_width=0,
            )
            if visible:
                self._set_wm_hidden_state(browser_win, False)
                browser_win.map()
            else:
                self._set_wm_hidden_state(browser_win, True)
            self._display.flush()
            self._display.sync()
            return True
        except Exception:
            return False

    def resize(
        self, browser_win_id: int, width: int, height: int, top_crop: int | None = None
    ) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        try:
            if top_crop is not None:
                self._top_crops[browser_win_id] = max(0, int(top_crop))
            crop = self._top_crops.get(browser_win_id, 0)
            browser_win = self._display.create_resource_object("window", browser_win_id)
            browser_win.configure(
                x=0,
                y=-crop,
                width=max(1, int(width)),
                height=max(1, int(height) + crop),
            )
            self._display.flush()
        except Exception:
            pass

    def set_visible(self, browser_win_id: int, visible: bool) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        try:
            browser_win = self._display.create_resource_object("window", browser_win_id)
            if visible:
                self._set_wm_hidden_state(browser_win, False)
                browser_win.map()
            else:
                browser_win.unmap()
                self._set_wm_hidden_state(browser_win, True)
            self._display.flush()
        except Exception:
            pass

    def set_background_wake(self, browser_win_id: int, wake: bool) -> None:
        """Toggle ONLY _NET_WM_STATE_HIDDEN while keeping the X11 window unmapped & invisible.

        Allows a hidden tab recovering from Aw, Snap! / crash to reload at full speed and run
        extension scripts without flashing or stealing focus from the active tab, then sleep again.
        """
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        try:
            browser_win = self._display.create_resource_object("window", browser_win_id)
            self._set_wm_hidden_state(browser_win, not wake)
            self._display.flush()
        except Exception:
            pass

    def focus(self, browser_win_id: int) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        try:
            from Xlib import X  # type: ignore[import-untyped]

            browser_win = self._display.create_resource_object("window", browser_win_id)
            browser_win.set_input_focus(X.RevertToParent, X.CurrentTime)
            self._display.flush()
        except Exception:
            pass

    def detach(self, browser_win_id: int) -> bool:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return False
        try:
            self._top_crops.pop(browser_win_id, None)
            root = self._display.screen().root
            browser_win = self._display.create_resource_object("window", browser_win_id)
            browser_win.unmap()
            self._display.sync()
            browser_win.reparent(root, 100, 100)
            browser_win.configure(x=100, y=100, width=1200, height=800)
            self._set_wm_hidden_state(browser_win, False)
            browser_win.map()
            self._display.flush()
            self._display.sync()
            return True
        except Exception:
            return False

    def is_window_alive(self, browser_win_id: int) -> bool:
        if not self.is_available() or not browser_win_id:
            return False
        try:
            win = self._display.create_resource_object("window", browser_win_id)
            win.get_geometry()
            return True
        except Exception:
            return False
