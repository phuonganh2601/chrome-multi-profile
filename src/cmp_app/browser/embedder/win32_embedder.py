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
WS_MINIMIZE = 0x20000000
WS_MAXIMIZE = 0x01000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080

SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9


class Win32WindowEmbedder(WindowEmbedder):
    """Embeds Chrome top-level HWNDs into Qt container widgets via Win32 SetParent."""

    def __init__(self) -> None:
        self._saved_styles: dict[int, tuple[int, int]] = {}
        self._top_crops: dict[int, int] = {}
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
        visible_found: list[int] = []
        hidden_found: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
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
                    if user32.IsWindowVisible(hwnd):
                        visible_found.append(int(hwnd))
                        return False
                    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
                    if (style & WS_CAPTION) and has_size:
                        hidden_found.append(int(hwnd))
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        if visible_found:
            return visible_found[0]
        return hidden_found[0] if hidden_found else None

    def detect_top_inset(self, browser_win_id: int) -> int:
        """Measure Chrome App-Mode's internal titlebar height in physical pixels."""
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return 0
        user32 = self._user32
        try:
            render_hwnd = user32.FindWindowExW(
                browser_win_id, 0, "Chrome_RenderWidgetHostHWND", None
            )
            if render_hwnd:
                parent_rect = wintypes.RECT()
                child_rect = wintypes.RECT()
                if user32.GetWindowRect(browser_win_id, ctypes.byref(parent_rect)) and user32.GetWindowRect(
                    render_hwnd, ctypes.byref(child_rect)
                ):
                    inset = int(child_rect.top - parent_rect.top)
                    if 16 <= inset <= 96:
                        return inset
        except Exception:
            pass
        return 0

    def get_window_title(self, browser_win_id: int) -> str:
        """Read Chrome's current native window title (live page title)."""
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return ""
        user32 = self._user32
        try:
            length = user32.GetWindowTextLengthW(browser_win_id)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(browser_win_id, buf, length + 1)
            return _clean_chrome_title(buf.value)
        except Exception:
            return ""

    def prepare_clip_container(self, container_win_id: int) -> None:
        """Ensure a Qt container / scroll viewport clips child HWNDs cleanly."""
        if not self.is_available() or not container_win_id:
            return
        user32 = self._user32
        try:
            cont_style = user32.GetWindowLongW(container_win_id, GWL_STYLE)
            needed = WS_CLIPCHILDREN | WS_CLIPSIBLINGS
            if (cont_style & needed) != needed:
                user32.SetWindowLongW(container_win_id, GWL_STYLE, cont_style | needed)
        except Exception:
            pass

    def _ensure_frameless_child_style(
        self, browser_win_id: int, *, force_visible: bool | None = None
    ) -> bool:
        """Re-strip any Windows caption/frame bits that Chrome may re-apply after creation."""
        user32 = self._user32
        forbidden_mask = (
            WS_POPUP
            | WS_CAPTION
            | WS_THICKFRAME
            | WS_MINIMIZEBOX
            | WS_MAXIMIZEBOX
            | WS_SYSMENU
            | WS_BORDER
            | WS_DLGFRAME
            | WS_MINIMIZE
            | WS_MAXIMIZE
        )
        cur_style = user32.GetWindowLongW(browser_win_id, GWL_STYLE)
        new_style = (cur_style & ~forbidden_mask) | WS_CHILD | WS_CLIPSIBLINGS
        if force_visible is True:
            new_style |= WS_VISIBLE
        elif force_visible is False:
            new_style &= ~WS_VISIBLE
        if new_style != cur_style:
            user32.SetWindowLongW(browser_win_id, GWL_STYLE, new_style)
            return True
        return False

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
        user32 = self._user32
        try:
            if browser_win_id not in self._saved_styles:
                orig_style = user32.GetWindowLongW(browser_win_id, GWL_STYLE)
                orig_ex = user32.GetWindowLongW(browser_win_id, GWL_EXSTYLE)
                self._saved_styles[browser_win_id] = (orig_style, orig_ex)

            self.prepare_clip_container(container_win_id)
            self._ensure_frameless_child_style(browser_win_id)
            user32.SetParent(browser_win_id, container_win_id)
            # Re-verify style after SetParent because Windows/Chrome can mutate style during reparent
            self._ensure_frameless_child_style(browser_win_id)

            detected = self.detect_top_inset(browser_win_id)
            crop = max(0, int(detected if detected > 0 else top_crop))
            self._top_crops[browser_win_id] = crop

            pos_flags = SWP_NOZORDER | SWP_FRAMECHANGED | SWP_NOACTIVATE
            pos_flags |= SWP_SHOWWINDOW if visible else SWP_HIDEWINDOW
            user32.SetWindowPos(
                browser_win_id,
                0,
                0,
                -crop,
                max(1, int(width)),
                max(1, int(height) + crop),
                pos_flags,
            )
            user32.ShowWindow(browser_win_id, SW_SHOW if visible else SW_HIDE)
            return True
        except Exception:
            return False

    def resize(
        self, browser_win_id: int, width: int, height: int, top_crop: int | None = None
    ) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        style_fixed = self._ensure_frameless_child_style(browser_win_id)
        existing_crop = self._top_crops.get(browser_win_id, 0)
        if top_crop is not None:
            candidate = max(0, int(top_crop))
            # Never overwrite an active Windows titlebar crop with 0 from a premature hidden probe
            if candidate > 0 or existing_crop == 0:
                self._top_crops[browser_win_id] = candidate
        if self._top_crops.get(browser_win_id, 0) == 0:
            detected = self.detect_top_inset(browser_win_id)
            if detected > 0:
                self._top_crops[browser_win_id] = detected
        crop = self._top_crops.get(browser_win_id, 0)
        flags = SWP_NOZORDER | SWP_NOACTIVATE
        if style_fixed:
            flags |= SWP_FRAMECHANGED
        self._user32.SetWindowPos(
            browser_win_id,
            0,
            0,
            -crop,
            max(1, int(width)),
            max(1, int(height) + crop),
            flags,
        )

    def set_visible(self, browser_win_id: int, visible: bool) -> None:
        if not self.is_available() or not self.is_window_alive(browser_win_id):
            return
        user32 = self._user32
        if visible:
            # Keep WS_VISIBLE untouched during style cleanup so ShowWindow(SW_SHOW)
            # fires WM_SHOWWINDOW(TRUE) and Chromium calls WasShown().
            self._ensure_frameless_child_style(browser_win_id)
            user32.ShowWindow(browser_win_id, SW_SHOW)
            user32.SetWindowPos(
                browser_win_id,
                0,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
        else:
            # Fire both WM_SHOWWINDOW(FALSE) and WM_WINDOWPOSCHANGED(SWP_HIDEWINDOW)
            # so Chromium's DesktopWindowTreeHostWin::HandleVisibilityChanged(false)
            # marks WebContents HIDDEN and stops 60fps rendering on hidden tabs.
            user32.ShowWindow(browser_win_id, SW_HIDE)
            user32.SetWindowPos(
                browser_win_id,
                0,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW,
            )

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
            self._top_crops.pop(browser_win_id, None)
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


def _clean_chrome_title(raw: str) -> str:
    title = (raw or "").strip()
    for suffix in (" - Google Chrome", " - Chromium", " - Google Chrome for Testing"):
        if title.endswith(suffix):
            title = title[: -len(suffix)].strip()
    return title
