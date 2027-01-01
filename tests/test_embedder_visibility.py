"""Unit tests for Linux X11 and Windows Win32 embedded window hide/show visibility signals."""

from __future__ import annotations

import types
from typing import Any

from cmp_app.browser.embedder.linux_x11_embedder import LinuxX11WindowEmbedder
from cmp_app.browser.embedder.win32_embedder import (
    SW_HIDE,
    SW_SHOW,
    SWP_HIDEWINDOW,
    SWP_SHOWWINDOW,
    WS_CHILD,
    WS_CLIPSIBLINGS,
    WS_VISIBLE,
    Win32WindowEmbedder,
)


class _FakeX11Prop:
    def __init__(self, value: list[int]) -> None:
        self.value = value


class _FakeX11Window:
    def __init__(self, win_id: int) -> None:
        self.id = win_id
        self.props: dict[int, list[int]] = {}
        self.ops: list[str] = []

    def get_geometry(self) -> Any:
        return types.SimpleNamespace(width=700, height=860)

    def get_full_property(self, atom: int, _ptype: int) -> Any:
        val = self.props.get(atom)
        return _FakeX11Prop(list(val)) if val is not None else None

    def change_property(self, atom: int, _ptype: int, _fmt: int, data: list[int]) -> None:
        self.props[atom] = list(data)
        self.ops.append(f"change_property:{atom}:{list(data)}")

    def delete_property(self, atom: int) -> None:
        self.props.pop(atom, None)
        self.ops.append(f"delete_property:{atom}")

    def unmap(self) -> None:
        self.ops.append("unmap")

    def map(self) -> None:
        self.ops.append("map")


class _FakeX11Display:
    def __init__(self) -> None:
        self._atoms = {
            "_NET_WM_STATE": 100,
            "_NET_WM_STATE_HIDDEN": 200,
        }
        self.windows: dict[int, _FakeX11Window] = {42: _FakeX11Window(42)}
        self.flushed = 0

    def intern_atom(self, name: str) -> int:
        return self._atoms[name]

    def create_resource_object(self, _kind: str, win_id: int) -> _FakeX11Window:
        return self.windows[win_id]

    def flush(self) -> None:
        self.flushed += 1


def test_linux_x11_embedder_sets_and_clears_net_wm_state_hidden() -> None:
    emb = LinuxX11WindowEmbedder.__new__(LinuxX11WindowEmbedder)
    emb._display = _FakeX11Display()
    emb._xlib_available = True
    emb._top_crops = {}
    win = emb._display.windows[42]

    # Hide tab -> unmaps and sets _NET_WM_STATE = [_NET_WM_STATE_HIDDEN]
    emb.set_visible(42, False)
    assert win.props[100] == [200]
    assert win.ops == ["unmap", "change_property:100:[200]"]

    # Show tab again -> clears _NET_WM_STATE before mapping
    win.ops.clear()
    emb.set_visible(42, True)
    assert 100 not in win.props
    assert win.ops == ["delete_property:100", "map"]

    # Invisible background wake on hidden tab -> clears _NET_WM_STATE_HIDDEN WITHOUT mapping!
    emb.set_visible(42, False)
    win.ops.clear()
    emb.set_background_wake(42, True)
    assert 100 not in win.props
    assert win.ops == ["delete_property:100"]
    assert "map" not in win.ops

    # Put hidden tab back to sleep -> restores _NET_WM_STATE_HIDDEN without touching map state
    win.ops.clear()
    emb.set_background_wake(42, False)
    assert win.props[100] == [200]
    assert win.ops == ["change_property:100:[200]"]


def test_win32_embedder_fires_showwindow_and_swp_visibility_flags() -> None:
    calls: list[tuple[str, Any]] = []
    style_box = [WS_CHILD | WS_CLIPSIBLINGS]  # starts hidden (WS_VISIBLE not set)

    class _FakeUser32:
        def IsWindow(self, _hwnd: int) -> int:
            return 1

        def GetWindowLongW(self, _hwnd: int, _idx: int) -> int:
            return style_box[0]

        def SetWindowLongW(self, _hwnd: int, _idx: int, new_style: int) -> int:
            prev = style_box[0]
            style_box[0] = new_style
            calls.append(("SetWindowLongW", new_style))
            return prev

        def ShowWindow(self, hwnd: int, cmd: int) -> int:
            calls.append(("ShowWindow", (hwnd, cmd)))
            if cmd == SW_SHOW:
                style_box[0] |= WS_VISIBLE
            elif cmd == SW_HIDE:
                style_box[0] &= ~WS_VISIBLE
            return 1

        def SetWindowPos(
            self,
            hwnd: int,
            _after: int,
            _x: int,
            _y: int,
            _w: int,
            _h: int,
            flags: int,
        ) -> int:
            calls.append(("SetWindowPos", (hwnd, flags)))
            return 1

    emb = Win32WindowEmbedder.__new__(Win32WindowEmbedder)
    emb._saved_styles = {}
    emb._top_crops = {}
    emb._user32 = _FakeUser32()
    emb.is_available = lambda: True  # type: ignore[method-assign]

    # Showing a hidden child window must NOT mutate WS_VISIBLE via SetWindowLongW before ShowWindow
    emb.set_visible(99, True)
    assert ("ShowWindow", (99, SW_SHOW)) in calls
    swp_flags = [args[1] for name, args in calls if name == "SetWindowPos"]
    assert any(flags & SWP_SHOWWINDOW for flags in swp_flags)
    assert not any(name == "SetWindowLongW" for name, _ in calls)

    # Hiding must fire ShowWindow(SW_HIDE) and SetWindowPos(..., SWP_HIDEWINDOW)
    calls.clear()
    emb.set_visible(99, False)
    assert ("ShowWindow", (99, SW_HIDE)) in calls
    swp_flags = [args[1] for name, args in calls if name == "SetWindowPos"]
    assert any(flags & SWP_HIDEWINDOW for flags in swp_flags)
