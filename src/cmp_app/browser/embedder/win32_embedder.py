"""Windows Win32 SetParent embedder for hosting real Chrome windows inside Qt tabs."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

import psutil

from .base import WindowEmbedder

GWL_STYLE = -16
GWL_EXSTYLE = -20

WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_CLIPSIBLINGS = 0x04000000
WS_CLIPCHILDREN = 0x02000000
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
WS_BORDER = 0x00800000
WS_DLGFRAME = 0x00400000

SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040

SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9


class Win32WindowEmbedder(WindowEmbedder):
    """Embeds Chrome top-level HWNDs into Qt container widgets via Win32 SetParent."""

    def __init__(self) -> None:
        self._saved_styles: dict[int, tuple[int, int]] = {}
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None

    def is_available(self) -> bool:
        return sys.platform == "win32" and self._user32 is not None

    def _collect_pid_tree(self, root_pid: int) -> set[int]:
        pids = {root_pid}
        try:
            proc = psutil.Process(root_pid)
            for child in proc.children(recursive=True):
                pids.add(child.pid)
        except Exception:
            pass
        return pids

    def find_browser_window(self, pid: int, wm_class: str = "") -> int | None:
        if not self.is_available():
            return None
        user32 = self._user32
        target_pids = self._collect_pid_tree(pid)
        found: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            win_pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if win_pid.value not in target_pids:
                return True
            cls_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            cls_name = cls_buf.value
            if cls_name.startswith("Chrome_WidgetWin"):
                title_len = user32.GetWindowTextLengthW(hwnd)
                rect = wintypes.RECT()
                has_size = (
                    bool(user32.GetWindowRect(hwnd, ctypes.byref(rect)))
                    and (rect.right - rect.left) >= 100
                    and (rect.bottom - rect.top) >= 100
                )
                if title_len > 0 or has_size:
                    found.append(int(hwnd))
                    return False
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        return found[0] if found else None

    def embed(self, browser_win_id: int, container_win_id: int, width: int, height: int) -> bool:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return False
        user32 = self._user32
        try:
            if browser_win_id not in self._saved_styles:
                orig_style = user32.GetWindowLongW(browser_win_id, GWL_STYLE)
                orig_ex = user32.GetWindowLongW(browser_win_id, GWL_EXSTYLE)
                self._saved_styles[browser_win_id] = (orig_style, orig_ex)
            else:
                orig_style = self._saved_styles[browser_win_id][0]

            strip_mask = (
                WS_POPUP
                | WS_CAPTION
                | WS_THICKFRAME
                | WS_MINIMIZEBOX
                | WS_MAXIMIZEBOX
                | WS_SYSMENU
                | WS_BORDER
                | WS_DLGFRAME
            )
            new_style = (orig_style & ~strip_mask) | WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS
            user32.SetWindowLongW(browser_win_id, GWL_STYLE, new_style)
            user32.SetParent(browser_win_id, container_win_id)
            user32.SetWindowPos(
                browser_win_id,
                0,
                0,
                0,
                max(1, int(width)),
                max(1, int(height)),
                SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW,
            )
            return True
        except Exception:
            return False

    def resize(self, browser_win_id: int, width: int, height: int) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        self._user32.SetWindowPos(
            browser_win_id,
            0,
            0,
            0,
            max(1, int(width)),
            max(1, int(height)),
            SWP_NOZORDER | SWP_NOACTIVATE,
        )

    def set_visible(self, browser_win_id: int, visible: bool) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        self._user32.ShowWindow(browser_win_id, SW_SHOW if visible else SW_HIDE)

    def focus(self, browser_win_id: int) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        try:
            self._user32.SetFocus(browser_win_id)
        except Exception:
            pass

    def detach(self, browser_win_id: int) -> bool:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return False
        user32 = self._user32
        try:
            user32.SetParent(browser_win_id, 0)
            saved = self._saved_styles.pop(browser_win_id, None)
            if saved is not None:
                orig_style, orig_ex = saved
                user32.SetWindowLongW(browser_win_id, GWL_STYLE, orig_style)
                user32.SetWindowLongW(browser_win_id, GWL_EXSTYLE, orig_ex)
            user32.ShowWindow(browser_win_id, SW_RESTORE)
            user32.SetWindowPos(
                browser_win_id,
                0,
                100,
                100,
                1200,
                800,
                SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW,
            )
            return True
        except Exception:
            return False

    def is_window_alive(self, browser_win_id: int) -> bool:
        if not self.is_available() or not browser_win_id:
            return False
        return bool(self._user32.IsWindow(browser_win_id))
