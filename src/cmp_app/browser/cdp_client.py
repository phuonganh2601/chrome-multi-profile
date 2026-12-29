"""Thread-safe Chrome DevTools Protocol client supporting both Pipe and WebSocket transports."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, BinaryIO

import websocket


class CdpError(RuntimeError):
    """Raised when a CDP command fails or times out."""


class CdpClient:
    """Minimal, reliable CDP JSON-RPC client for extension loading/reloading & tab refresh."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._closed = False
        self._reader_thread: threading.Thread | None = None

        # Pipe transport streams
        self._write_stream: BinaryIO | None = None
        self._read_stream: BinaryIO | None = None

        # WebSocket transport
        self._ws: websocket.WebSocket | None = None
        self._mode: str = ""

    @classmethod
    def from_pipe(cls, write_stream: BinaryIO, read_stream: BinaryIO) -> CdpClient:
        client = cls()
        client._mode = "pipe"
        client._write_stream = write_stream
        client._read_stream = read_stream
        client._reader_thread = threading.Thread(
            target=client._pipe_reader_loop, name="CdpPipeReader", daemon=True
        )
        client._reader_thread.start()
        return client

    @classmethod
    def from_websocket_port(cls, port: int, timeout: float = 15.0) -> CdpClient:
        deadline = time.monotonic() + timeout
        ws_url = ""
        last_err = ""
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json/version", timeout=2.0
                ) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    ws_url = data.get("webSocketDebuggerUrl", "")
                    if ws_url:
                        break
            except Exception as exc:
                last_err = str(exc)
            time.sleep(0.2)
        if not ws_url:
            raise CdpError(f"Không thể kết nối CDP WebSocket trên port {port}: {last_err}")

        client = cls()
        client._mode = "ws"
        client._ws = websocket.create_connection(ws_url, timeout=10.0)
        client._reader_thread = threading.Thread(
            target=client._ws_reader_loop, name="CdpWsReader", daemon=True
        )
        client._reader_thread.start()
        return client

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_connected(self) -> bool:
        return not self._closed

    def _pipe_reader_loop(self) -> None:
        buf = bytearray()
        stream = self._read_stream
        if stream is None:
            return
        try:
            while not self._closed:
                chunk = stream.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    nul_idx = buf.find(b"\x00")
                    if nul_idx == -1:
                        break
                    raw_msg = bytes(buf[:nul_idx])
                    del buf[: nul_idx + 1]
                    if raw_msg:
                        self._dispatch_raw(raw_msg.decode("utf-8", errors="replace"))
        except Exception:
            pass
        finally:
            self._mark_closed()

    def _ws_reader_loop(self) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            while not self._closed:
                raw = ws.recv()
                if not raw:
                    break
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                self._dispatch_raw(raw)
        except Exception:
            pass
        finally:
            self._mark_closed()

    def _dispatch_raw(self, raw_json: str) -> None:
        try:
            msg = json.loads(raw_json)
        except json.JSONDecodeError:
            return
        msg_id = msg.get("id")
        if msg_id is None:
            return
        with self._lock:
            entry = self._pending.pop(int(msg_id), None)
        if entry is not None:
            ev, box = entry
            box["response"] = msg
            ev.set()

    def _mark_closed(self) -> None:
        self._closed = True
        with self._lock:
            for ev, box in self._pending.values():
                box["error"] = "CDP connection closed"
                ev.set()
            self._pending.clear()

    def send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        if self._closed:
            raise CdpError("Kết nối CDP đã đóng.")

        ev = threading.Event()
        box: dict[str, Any] = {}
        with self._lock:
            msg_id = self._next_id
            self._next_id += 1
            self._pending[msg_id] = (ev, box)
            payload: dict[str, Any] = {"id": msg_id, "method": method}
            if params:
                payload["params"] = params
            if session_id:
                payload["sessionId"] = session_id
            encoded = json.dumps(payload, separators=(",", ":"))
            try:
                if self._mode == "pipe" and self._write_stream is not None:
                    self._write_stream.write(encoded.encode("utf-8") + b"\x00")
                    self._write_stream.flush()
                elif self._mode == "ws" and self._ws is not None:
                    self._ws.send(encoded)
                else:
                    raise CdpError("CDP transport chưa được khởi tạo.")
            except Exception as exc:
                self._pending.pop(msg_id, None)
                raise CdpError(f"Gửi lệnh CDP {method} thất bại: {exc}") from exc

        if not ev.wait(timeout=timeout):
            with self._lock:
                self._pending.pop(msg_id, None)
            raise CdpError(f"Lệnh CDP {method} quá thời gian chờ ({timeout}s).")

        if "error" in box:
            raise CdpError(str(box["error"]))

        resp = box.get("response", {})
        if "error" in resp:
            err_obj = resp["error"]
            raise CdpError(f"CDP {method} error: {err_obj.get('message', err_obj)}")
        return dict(resp.get("result") or {})

    # --- High-level Extension & Browser helpers ---

    def wait_ready(self, timeout: float = 15.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        last_err = ""
        while time.monotonic() < deadline and not self._closed:
            try:
                return self.send("Browser.getVersion", timeout=3.0)
            except Exception as exc:
                last_err = str(exc)
                time.sleep(0.15)
        raise CdpError(f"Chrome CDP không phản hồi: {last_err}")

    def load_unpacked_extension(self, extension_path: str) -> str:
        """Load an unpacked extension via CDP Extensions.loadUnpacked (Pipe mode)."""
        res = self.send("Extensions.loadUnpacked", {"path": extension_path}, timeout=15.0)
        ext_id = str(res.get("id") or "")
        if not ext_id:
            raise CdpError(f"Extensions.loadUnpacked không trả về extension id: {res}")
        return ext_id

    def uninstall_extension(self, extension_id: str) -> None:
        """Uninstall an extension via CDP Extensions.uninstall (Pipe mode)."""
        self.send("Extensions.uninstall", {"id": extension_id}, timeout=10.0)

    def reload_extension_via_pipe(
        self, extension_path: str, previous_extension_id: str = ""
    ) -> str:
        """Reload an unpacked extension in-place over CDP pipe while preserving all extension storage.

        IMPORTANT: Never call Extensions.uninstall here — uninstalling wipes chrome.storage.local,
        chrome.storage.sync, IndexedDB, and per-extension settings tied to the extension ID.
        Calling Extensions.loadUnpacked directly on the same path reloads manifest and scripts
        in-place while preserving the extension ID and all saved data.
        """
        _ = previous_extension_id
        return self.load_unpacked_extension(extension_path)

    def reload_extension_via_extensions_page(self, extension_id: str = "") -> int:
        """Fallback reload for WebSocket CDP mode using chrome://extensions developerPrivate API."""
        created = self.send("Target.createTarget", {"url": "chrome://extensions/"})
        target_id = created["targetId"]
        try:
            attached = self.send(
                "Target.attachToTarget", {"targetId": target_id, "flatten": True}
            )
            sid = attached["sessionId"]
            time.sleep(0.6)
            js = (
                "(async () => {"
                "  if (!chrome || !chrome.developerPrivate) return -1;"
                "  const list = await chrome.developerPrivate.getExtensionsInfo();"
                f"  const targetId = {json.dumps(extension_id)};"
                "  const unpacked = list.filter(e => e.location === 'UNPACKED' && (!targetId || e.id === targetId));"
                "  for (const ext of unpacked) {"
                "    await chrome.developerPrivate.reload(ext.id, {failQuietly: true});"
                "  }"
                "  return unpacked.length;"
                "})()"
            )
            eval_res = self.send(
                "Runtime.evaluate",
                {"expression": js, "awaitPromise": True, "returnByValue": True},
                session_id=sid,
                timeout=15.0,
            )
            val = (eval_res.get("result") or {}).get("value")
            if val == -1:
                raise CdpError("Không truy cập được chrome.developerPrivate trên chrome://extensions.")
            return int(val or 0)
        finally:
            try:
                self.send("Target.closeTarget", {"targetId": target_id}, timeout=5.0)
            except Exception:
                pass

    def reload_open_pages(self) -> int:
        """Reload all non-chrome:// page tabs so updated content scripts re-inject."""
        targets = self.send("Target.getTargets").get("targetInfos") or []
        reloaded = 0
        for info in targets:
            if info.get("type") != "page":
                continue
            url = str(info.get("url") or "")
            if url.startswith(("chrome://", "chrome-extension://", "devtools://", "about:")):
                continue
            try:
                attached = self.send(
                    "Target.attachToTarget",
                    {"targetId": info["targetId"], "flatten": True},
                    timeout=5.0,
                )
                sid = attached["sessionId"]
                self.send("Page.reload", {"ignoreCache": False}, session_id=sid, timeout=5.0)
                self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=3.0)
                reloaded += 1
            except Exception:
                pass
        return reloaded

    def get_active_page_info(self) -> dict[str, str]:
        """Return {'title', 'url', 'targetId'} for the active web page target."""
        try:
            targets = self.send("Target.getTargets", timeout=3.0).get("targetInfos") or []
        except Exception:
            return {}
        for info in targets:
            if info.get("type") != "page":
                continue
            url = str(info.get("url") or "")
            if url.startswith(("chrome://", "chrome-extension://", "devtools://", "about:")):
                continue
            return {
                "title": str(info.get("title") or "").strip(),
                "url": url,
                "targetId": str(info.get("targetId") or ""),
            }
        return {}

    def measure_chrome_top_inset_px(self) -> int | None:
        """Measure Chrome's internal App-Mode titlebar height in physical pixels via outerHeight - innerHeight."""
        info = self.get_active_page_info()
        target_id = info.get("targetId")
        if not target_id:
            return None
        sid = ""
        try:
            attached = self.send(
                "Target.attachToTarget",
                {"targetId": target_id, "flatten": True},
                timeout=3.0,
            )
            sid = str(attached.get("sessionId") or "")
            if not sid:
                return None
            eval_res = self.send(
                "Runtime.evaluate",
                {
                    "expression": (
                        "Math.round(Math.max(0, (window.outerHeight - window.innerHeight)) "
                        "* (window.devicePixelRatio || 1))"
                    ),
                    "returnByValue": True,
                },
                session_id=sid,
                timeout=3.0,
            )
            val = (eval_res.get("result") or {}).get("value")
            if isinstance(val, (int, float)):
                inset = int(round(val))
                if 0 <= inset <= 120:
                    return inset
        except Exception:
            return None
        finally:
            if sid:
                try:
                    self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                except Exception:
                    pass
        return None

    def close_browser(self) -> None:
        try:
            self.send("Browser.close", timeout=3.0)
        except Exception:
            pass
        self.close()

    def close(self) -> None:
        self._closed = True
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._mark_closed()
