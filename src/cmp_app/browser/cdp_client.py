"""Thread-safe Chrome DevTools Protocol client supporting both Pipe and WebSocket transports."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, BinaryIO

import websocket


CRASH_RECOVERY_STORAGE_KEY = "cmp_crash_recovery"
CRASH_RECOVERY_EVENT_NAME = "cmp:crash-recovery"
EXTENSION_RELOAD_STORAGE_KEY = "cmp_extension_reloaded"
EXTENSION_RELOAD_EVENT_NAME = "cmp:extension-reloaded"


class CdpError(RuntimeError):
    """Raised when a CDP command fails or times out."""


class CdpClient:
    """Minimal, reliable CDP JSON-RPC client for extension loading/reloading & tab refresh."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._crashed_targets: set[str] = set()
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
            method = str(msg.get("method") or "")
            if method in ("Inspector.targetCrashed", "Target.targetCrashed"):
                params = msg.get("params") or {}
                tid = str(params.get("targetId") or msg.get("sessionId") or "unknown")
                with self._lock:
                    self._crashed_targets.add(tid)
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

    def _find_web_page_targets(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        """List non-internal page targets (web apps/pages, including chrome-error://)."""
        targets = self.send("Target.getTargets", timeout=timeout).get("targetInfos") or []
        pages: list[dict[str, Any]] = []
        for info in targets:
            if info.get("type") != "page":
                continue
            url = str(info.get("url") or "")
            if url.startswith(("chrome://", "chrome-extension://", "devtools://")):
                continue
            pages.append(info)
        return pages

    @staticmethod
    def _is_aw_snap_title(title: str) -> bool:
        low = (title or "").strip().lower()
        return any(
            marker in low
            for marker in ("aw, snap", "ôi, hỏng", "he's dead, jim", "page unresponsive")
        )

    def has_crashed_target_event(self) -> bool:
        """Non-blocking check whether Chrome already emitted Inspector/Target.targetCrashed."""
        with self._lock:
            return bool(self._crashed_targets)

    def enable_crash_observer(self, timeout: float = 3.0) -> bool:
        """Attach a lightweight passive Inspector observer so Aw, Snap! crashes fire instantly even when hidden."""
        if self._closed:
            return False
        try:
            pages = self._find_web_page_targets(timeout=timeout)
        except Exception:
            return False
        if not pages:
            return False
        target_id = str(pages[0].get("targetId") or "")
        if not target_id:
            return False
        prev_sid = getattr(self, "_observer_session_id", "")
        prev_tid = getattr(self, "_observer_target_id", "")
        if prev_sid and prev_tid == target_id:
            return True
        if prev_sid:
            try:
                self.send("Target.detachFromTarget", {"sessionId": prev_sid}, timeout=1.5)
            except Exception:
                pass
            self._observer_session_id = ""
            self._observer_target_id = ""
        try:
            attached = self.send(
                "Target.attachToTarget",
                {"targetId": target_id, "flatten": True},
                timeout=timeout,
            )
            sid = str(attached.get("sessionId") or "")
            if not sid:
                return False
            self.send("Inspector.enable", session_id=sid, timeout=timeout)
            self._observer_session_id = sid
            self._observer_target_id = target_id
            return True
        except Exception:
            return False

    def is_page_responsive(self, timeout: float = 4.0) -> tuple[bool, str]:
        """Probe whether the active Chrome web renderer is alive, responsive, and not on Aw Snap / chrome-error."""
        if self._closed:
            return False, "cdp_closed"
        with self._lock:
            if self._crashed_targets:
                self._crashed_targets.clear()
                return False, "target_crashed"

        try:
            pages = self._find_web_page_targets(timeout=timeout)
        except Exception as exc:
            return False, f"cdp_error: {exc}"

        if not pages:
            return False, "no_page_target"

        target = pages[0]
        url = str(target.get("url") or "")
        title = str(target.get("title") or "")
        if url.startswith("chrome-error://"):
            return False, "chrome_error_page"
        if self._is_aw_snap_title(title):
            return False, "aw_snap_title"

        target_id = str(target.get("targetId") or "")
        if not target_id:
            return False, "missing_target_id"

        sid = ""
        try:
            attached = self.send(
                "Target.attachToTarget",
                {"targetId": target_id, "flatten": True},
                timeout=timeout,
            )
            sid = str(attached.get("sessionId") or "")
            if not sid:
                return False, "attach_failed"
            res = self.send(
                "Runtime.evaluate",
                {
                    "expression": (
                        "({ ok: 1, href: String(location.href || ''), "
                        "docUrl: String(document.URL || ''), "
                        "title: String(document.title || '') })"
                    ),
                    "returnByValue": True,
                },
                session_id=sid,
                timeout=timeout,
            )
            val = (res.get("result") or {}).get("value")
            if isinstance(val, dict) and val.get("ok") == 1:
                doc_url = str(val.get("docUrl") or "")
                href = str(val.get("href") or "")
                doc_title = str(val.get("title") or "")
                if doc_url.startswith("chrome-error://") or href.startswith("chrome-error://"):
                    return False, "chrome_error_page"
                if self._is_aw_snap_title(doc_title):
                    return False, "aw_snap_title"
                return True, ""
            return False, "eval_unexpected"
        except Exception as exc:
            return False, f"renderer_unresponsive: {exc}"
        finally:
            if sid:
                try:
                    self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                except Exception:
                    pass

    def _wait_renderer_alive(self, timeout: float = 4.0) -> bool:
        deadline = time.monotonic() + max(0.5, timeout)
        while time.monotonic() < deadline and not self._closed:
            ok, _reason = self.is_page_responsive(timeout=2.0)
            if ok:
                return True
            time.sleep(0.35)
        return False

    def _reset_observer_session(self) -> None:
        prev_sid = getattr(self, "_observer_session_id", "")
        self._observer_session_id = ""
        self._observer_target_id = ""
        if prev_sid and not self._closed:
            try:
                self.send("Target.detachFromTarget", {"sessionId": prev_sid}, timeout=1.5)
            except Exception:
                pass

    def recover_web_page(self, startup_url: str) -> bool:
        """Recover a crashed/Aw-Snap web page target with 2-tier escalation & liveness verification.

        Tier 1: Page.reload(ignoreCache=True) (or Page.navigate if about:/chrome-error://) + verify alive.
        Tier 2: Page.navigate(startup_url), then Target.createTarget(startup_url) + close dead target + verify alive.
        Returns True ONLY when a responsive renderer is verified; otherwise returns False so caller escalates
        to a full Chrome process restart (Tier 3).
        """
        if self._closed:
            return False
        target_url = (startup_url or "").strip() or "https://www.google.com"
        self._reset_observer_session()
        with self._lock:
            self._crashed_targets.clear()

        try:
            pages = self._find_web_page_targets(timeout=5.0)
        except Exception:
            pages = []

        if not pages:
            try:
                self.send("Target.createTarget", {"url": target_url}, timeout=8.0)
                if self._wait_renderer_alive(timeout=4.5):
                    self.enable_crash_observer()
                    return True
            except Exception:
                pass
            return False

        old_target_ids: list[str] = []
        # --- Tier 1: Reload / Navigate existing target(s) ---
        for info in pages:
            target_id = str(info.get("targetId") or "")
            url = str(info.get("url") or "")
            if not target_id:
                continue
            old_target_ids.append(target_id)
            sid = ""
            try:
                attached = self.send(
                    "Target.attachToTarget",
                    {"targetId": target_id, "flatten": True},
                    timeout=5.0,
                )
                sid = str(attached.get("sessionId") or "")
                if not sid:
                    continue
                try:
                    self.send("Page.setWebLifecycleState", {"state": "active"}, session_id=sid, timeout=2.0)
                except Exception:
                    pass
                if not url or url.startswith(("about:", "chrome-error://")):
                    self.send("Page.navigate", {"url": target_url}, session_id=sid, timeout=8.0)
                else:
                    self.send("Page.reload", {"ignoreCache": True}, session_id=sid, timeout=8.0)
            except Exception:
                pass
            finally:
                if sid:
                    try:
                        self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                    except Exception:
                        pass

        if self._wait_renderer_alive(timeout=4.5):
            self.enable_crash_observer()
            return True

        # --- Tier 2a: Explicit Page.navigate(startup_url) on primary target ---
        if old_target_ids:
            sid = ""
            try:
                attached = self.send(
                    "Target.attachToTarget",
                    {"targetId": old_target_ids[0], "flatten": True},
                    timeout=5.0,
                )
                sid = str(attached.get("sessionId") or "")
                if sid:
                    self.send("Page.navigate", {"url": target_url}, session_id=sid, timeout=8.0)
            except Exception:
                pass
            finally:
                if sid:
                    try:
                        self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                    except Exception:
                        pass
            if self._wait_renderer_alive(timeout=4.0):
                self.enable_crash_observer()
                return True

        # --- Tier 2b: Open a brand-new page target & close the dead Sad-Tab target ---
        try:
            created = self.send("Target.createTarget", {"url": target_url}, timeout=8.0)
            new_tid = str(created.get("targetId") or "")
            if new_tid:
                for dead_tid in old_target_ids:
                    if dead_tid != new_tid:
                        try:
                            self.send("Target.closeTarget", {"targetId": dead_tid}, timeout=3.0)
                        except Exception:
                            pass
                if self._wait_renderer_alive(timeout=4.5):
                    self.enable_crash_observer()
                    return True
        except Exception:
            pass

        return False

    def wait_for_page_load(
        self,
        *,
        startup_url: str = "",
        timeout: float = 30.0,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        """Wait until the active web page target reaches document.readyState === 'complete'."""
        deadline = time.monotonic() + max(1.0, timeout)
        expect_http = (startup_url or "").strip().lower().startswith(("http://", "https://"))
        last_status = "Đang chờ trang web khởi tạo..."

        while time.monotonic() < deadline and not self._closed:
            if cancel_event is not None and cancel_event.is_set():
                return False, "Đã hủy."
            try:
                pages = self._find_web_page_targets(timeout=3.0)
            except Exception as exc:
                last_status = str(exc)
                time.sleep(0.3)
                continue

            http_pages = [
                p for p in pages if str(p.get("url") or "").startswith(("http://", "https://"))
            ]
            candidates = http_pages if expect_http else (http_pages or pages)
            if not candidates:
                time.sleep(0.3)
                continue

            target_id = str(candidates[0].get("targetId") or "")
            if not target_id:
                time.sleep(0.3)
                continue

            sid = ""
            try:
                attached = self.send(
                    "Target.attachToTarget",
                    {"targetId": target_id, "flatten": True},
                    timeout=4.0,
                )
                sid = str(attached.get("sessionId") or "")
                if not sid:
                    time.sleep(0.3)
                    continue
                res = self.send(
                    "Runtime.evaluate",
                    {
                        "expression": (
                            "({ state: document.readyState, href: String(location.href || '') })"
                        ),
                        "returnByValue": True,
                    },
                    session_id=sid,
                    timeout=4.0,
                )
                val = (res.get("result") or {}).get("value") or {}
                doc_state = str(val.get("state") or "")
                href = str(val.get("href") or "")
                if doc_state == "complete" and (not expect_http or href.startswith(("http://", "https://"))):
                    return True, href or "complete"
                last_status = f"Đang tải ({doc_state or 'loading'}): {href or 'about:blank'}"
            except Exception as exc:
                last_status = str(exc)
            finally:
                if sid:
                    try:
                        self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                    except Exception:
                        pass
            time.sleep(0.35)

        return False, f"Quá thời gian chờ tải trang ({int(timeout)}s): {last_status}"

    def stamp_pre_reload_token(self, token: str) -> bool:
        """Stamp a transient token on the active web page window before calling Page.reload.

        Allows dispatch_extension_signal to confirm the old document has actually unloaded and
        the fresh post-reload document has reached readyState === 'complete' before injecting.
        """
        if not token or self._closed:
            return False
        try:
            pages = self._find_web_page_targets(timeout=3.0)
        except Exception:
            return False
        http_pages = [
            p for p in pages if str(p.get("url") or "").startswith(("http://", "https://"))
        ]
        if not http_pages:
            return False
        target_id = str(http_pages[0].get("targetId") or "")
        if not target_id:
            return False
        sid = ""
        try:
            attached = self.send(
                "Target.attachToTarget",
                {"targetId": target_id, "flatten": True},
                timeout=3.0,
            )
            sid = str(attached.get("sessionId") or "")
            if not sid:
                return False
            self.send(
                "Runtime.evaluate",
                {"expression": f"window.__cmpPreReloadToken = {json.dumps(token)}; true;", "returnByValue": True},
                session_id=sid,
                timeout=3.0,
            )
            return True
        except Exception:
            return False
        finally:
            if sid:
                try:
                    self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                except Exception:
                    pass

    def dispatch_extension_signal(
        self,
        *,
        storage_key: str,
        event_name: str,
        payload: dict[str, Any],
        extension_id: str = "",
        wait_ready_timeout: float = 15.0,
        ignore_window_token: str = "",
        label: str = "tín hiệu",
    ) -> tuple[bool, str]:
        """Wait for the active web page to finish loading, then signal the extension via:
        1. window.localStorage.setItem(storage_key, JSON.stringify(payload))
        2. window.dispatchEvent(new CustomEvent(event_name, { detail: payload }))
        3. Best-effort chrome.storage.local.set({ [storage_key]: payload }) in extension SW
        """
        start_time = time.monotonic()
        deadline = start_time + max(2.0, wait_ready_timeout)
        payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        storage_key_json = json.dumps(storage_key)
        event_name_json = json.dumps(event_name)

        page_ok = False
        page_url = ""
        last_err = "Trang web chưa sẵn sàng để ghi localStorage."

        while time.monotonic() < deadline and not self._closed:
            try:
                pages = self._find_web_page_targets(timeout=3.0)
            except Exception as exc:
                last_err = str(exc)
                time.sleep(0.3)
                continue

            # Prefer real http(s) origins where localStorage is writable
            http_pages = [
                p for p in pages if str(p.get("url") or "").startswith(("http://", "https://"))
            ]
            candidates = http_pages or [
                p
                for p in pages
                if not str(p.get("url") or "").startswith(("about:", "chrome-error://"))
            ]
            if not candidates:
                time.sleep(0.3)
                continue

            target_id = str(candidates[0].get("targetId") or "")
            sid = ""
            try:
                attached = self.send(
                    "Target.attachToTarget",
                    {"targetId": target_id, "flatten": True},
                    timeout=4.0,
                )
                sid = str(attached.get("sessionId") or "")
                if not sid:
                    time.sleep(0.3)
                    continue

                ready_res = self.send(
                    "Runtime.evaluate",
                    {
                        "expression": (
                            "({ state: document.readyState, "
                            "href: String(location.href || ''), "
                            "token: String(window.__cmpPreReloadToken || '') })"
                        ),
                        "returnByValue": True,
                    },
                    session_id=sid,
                    timeout=4.0,
                )
                ready_val = (ready_res.get("result") or {}).get("value") or {}
                doc_state = str(ready_val.get("state") or "")
                href = str(ready_val.get("href") or "")
                win_token = str(ready_val.get("token") or "")

                # Wait until the old pre-reload window has actually unloaded (fallback after 4s)
                if (
                    ignore_window_token
                    and win_token == ignore_window_token
                    and (time.monotonic() - start_time) < 4.0
                ):
                    last_err = "Đang chờ trang cũ tải lại xong..."
                    time.sleep(0.25)
                    continue

                if doc_state != "complete" or not href.startswith(("http://", "https://")):
                    last_err = f"Đang tải trang ({doc_state or 'loading'}): {href or 'about:blank'}"
                    time.sleep(0.3)
                    continue

                inject_js = (
                    "(() => {"
                    f"  const key = {storage_key_json};"
                    f"  const eventName = {event_name_json};"
                    f"  const payload = {payload_json};"
                    "  try {"
                    "    window.localStorage.setItem(key, JSON.stringify(payload));"
                    "  } catch (e) {"
                    "    return { ok: false, error: 'localStorage: ' + String(e), url: location.href };"
                    "  }"
                    "  try {"
                    "    window.dispatchEvent(new CustomEvent(eventName, { detail: payload }));"
                    "  } catch (_) {}"
                    "  return { ok: true, url: location.href };"
                    "})()"
                )
                eval_res = self.send(
                    "Runtime.evaluate",
                    {"expression": inject_js, "returnByValue": True},
                    session_id=sid,
                    timeout=5.0,
                )
                val = (eval_res.get("result") or {}).get("value") or {}
                if isinstance(val, dict) and val.get("ok"):
                    page_ok = True
                    page_url = str(val.get("url") or href)
                    break
                last_err = str((val or {}).get("error") or "Không ghi được localStorage.")
            except Exception as exc:
                last_err = str(exc)
            finally:
                if sid:
                    try:
                        self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                    except Exception:
                        pass
            time.sleep(0.3)

        sw_ok = False
        if extension_id and not self._closed:
            sw_ok = self._write_signal_to_extension_storage(
                extension_id, storage_key, payload_json
            )

        if page_ok:
            sw_note = " + chrome.storage.local" if sw_ok else ""
            return (
                True,
                f"Đã gửi {label} vào localStorage['{storage_key}'] "
                f"+ event '{event_name}'{sw_note} ({page_url}).",
            )
        if sw_ok:
            return (
                True,
                f"Đã gửi {label} vào chrome.storage.local['{storage_key}'] "
                f"(localStorage trang web chưa ghi được: {last_err}).",
            )
        return False, f"Không thể gửi {label} cho Extension: {last_err}"

    def dispatch_crash_recovery_signal(
        self,
        payload: dict[str, Any],
        *,
        extension_id: str = "",
        wait_ready_timeout: float = 15.0,
    ) -> tuple[bool, str]:
        """Wait for the recovered web page to load, then signal the extension after a crash."""
        return self.dispatch_extension_signal(
            storage_key=CRASH_RECOVERY_STORAGE_KEY,
            event_name=CRASH_RECOVERY_EVENT_NAME,
            payload=payload,
            extension_id=extension_id,
            wait_ready_timeout=wait_ready_timeout,
            label="tín hiệu khôi phục sau crash",
        )

    def dispatch_extension_reload_signal(
        self,
        payload: dict[str, Any],
        *,
        extension_id: str = "",
        wait_ready_timeout: float = 12.0,
        ignore_window_token: str = "",
    ) -> tuple[bool, str]:
        """Signal the extension after Pull & Reload, Reload All, single Reload, or page F5."""
        return self.dispatch_extension_signal(
            storage_key=EXTENSION_RELOAD_STORAGE_KEY,
            event_name=EXTENSION_RELOAD_EVENT_NAME,
            payload=payload,
            extension_id=extension_id,
            wait_ready_timeout=wait_ready_timeout,
            ignore_window_token=ignore_window_token,
            label="tín hiệu reload extension",
        )

    def _write_signal_to_extension_storage(
        self,
        extension_id: str,
        storage_key: str,
        payload_json: str,
        *,
        wait_sw_timeout: float = 3.0,
    ) -> bool:
        """Best-effort write into extension's chrome.storage.local via its MV3 service worker."""
        sw_deadline = time.monotonic() + max(0.5, wait_sw_timeout)
        storage_key_json = json.dumps(storage_key)
        js = (
            "(async () => {"
            "  if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {"
            f"    await chrome.storage.local.set({{ [{storage_key_json}]: {payload_json} }});"
            "    return true;"
            "  }"
            "  return false;"
            "})()"
        )

        while time.monotonic() < sw_deadline and not self._closed:
            try:
                targets = self.send("Target.getTargets", timeout=3.0).get("targetInfos") or []
            except Exception:
                return False
            sw_targets = [
                t
                for t in targets
                if t.get("type") == "service_worker" and extension_id in str(t.get("url") or "")
            ]
            for sw in sw_targets:
                sid = ""
                try:
                    attached = self.send(
                        "Target.attachToTarget",
                        {"targetId": str(sw.get("targetId") or ""), "flatten": True},
                        timeout=3.0,
                    )
                    sid = str(attached.get("sessionId") or "")
                    if not sid:
                        continue
                    res = self.send(
                        "Runtime.evaluate",
                        {"expression": js, "awaitPromise": True, "returnByValue": True},
                        session_id=sid,
                        timeout=4.0,
                    )
                    if bool((res.get("result") or {}).get("value")):
                        return True
                except Exception:
                    pass
                finally:
                    if sid:
                        try:
                            self.send("Target.detachFromTarget", {"sessionId": sid}, timeout=2.0)
                        except Exception:
                            pass
            time.sleep(0.25)

        return False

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
