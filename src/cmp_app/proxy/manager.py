"""Background asyncio manager for all profile proxy bridges and proxy connectivity tests."""

from __future__ import annotations

import asyncio
import json
import ssl
import threading
import time
from dataclasses import dataclass

from cmp_app.models import ProxyConfig
from cmp_app.proxy.bridge import BridgeStats, LocalProxyBridge
from cmp_app.proxy.upstream import open_upstream_connection


@dataclass
class ProxyTestResult:
    ok: bool
    ip: str = ""
    country: str = ""
    isp: str = ""
    latency_ms: int = 0
    error: str = ""


class ProxyBridgeManager:
    """Runs all LocalProxyBridge instances on a single background asyncio event loop."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="ProxyBridgeLoop", daemon=True
        )
        self._ready = threading.Event()
        self._bridges: dict[str, LocalProxyBridge] = {}
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    def _run_coro(self, coro, timeout: float = 20.0):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    def start_bridge(self, profile_id: str, proxy: ProxyConfig) -> int:
        """Start (or replace) a local proxy bridge for a profile and return its local port."""
        return self._run_coro(self._start_bridge_async(profile_id, proxy))

    async def _start_bridge_async(self, profile_id: str, proxy: ProxyConfig) -> int:
        existing = self._bridges.get(profile_id)
        if existing is not None:
            await existing.update_proxy(proxy)
            return existing.port
        bridge = LocalProxyBridge(proxy)
        port = await bridge.start()
        self._bridges[profile_id] = bridge
        return port

    def update_bridge(self, profile_id: str, proxy: ProxyConfig) -> int | None:
        """Hot-swap proxy config for a running profile's bridge."""
        return self._run_coro(self._update_bridge_async(profile_id, proxy))

    async def _update_bridge_async(self, profile_id: str, proxy: ProxyConfig) -> int | None:
        existing = self._bridges.get(profile_id)
        if existing is None:
            return None
        await existing.update_proxy(proxy)
        return existing.port

    def stop_bridge(self, profile_id: str) -> None:
        if not self._loop.is_running():
            return
        try:
            self._run_coro(self._stop_bridge_async(profile_id), timeout=5.0)
        except Exception:
            pass

    async def _stop_bridge_async(self, profile_id: str) -> None:
        bridge = self._bridges.pop(profile_id, None)
        if bridge is not None:
            await bridge.stop()

    def get_port(self, profile_id: str) -> int | None:
        bridge = self._bridges.get(profile_id)
        return bridge.port if bridge is not None else None

    def get_stats(self, profile_id: str) -> BridgeStats | None:
        bridge = self._bridges.get(profile_id)
        return bridge.get_stats() if bridge is not None else None

    def test_proxy(self, proxy: ProxyConfig, timeout: float = 12.0) -> ProxyTestResult:
        """Test connectivity & exit IP through the exact same upstream dialer."""
        try:
            return self._run_coro(self._test_proxy_async(proxy, timeout=timeout), timeout=timeout + 3)
        except Exception as exc:
            return ProxyTestResult(ok=False, error=str(exc))

    async def _test_proxy_async(self, proxy: ProxyConfig, timeout: float = 12.0) -> ProxyTestResult:
        start_ts = time.perf_counter()
        # Try ip-api.com (HTTP) first for country+ISP, fallback to api.ipify.org (HTTPS)
        endpoints = [
            ("ip-api.com", 80, False, "/json/?fields=status,query,country,isp"),
            ("api.ipify.org", 443, True, "/?format=json"),
        ]
        last_err = ""
        for host, port, use_tls, path in endpoints:
            writer = None
            try:
                reader, writer = await open_upstream_connection(proxy, host, port, timeout=timeout)
                if use_tls:
                    # Upgrade raw socket if possible; for SSH/async streams use HTTP endpoint
                    transport = getattr(writer, "transport", None)
                    if transport is None or not hasattr(self._loop, "start_tls"):
                        raise RuntimeError("TLS upgrade skipped for stream")
                    ssl_ctx = ssl.create_default_context()
                    protocol = writer._protocol  # type: ignore[attr-defined]
                    new_transport = await asyncio.wait_for(
                        self._loop.start_tls(transport, protocol, ssl_ctx, server_hostname=host),
                        timeout=timeout,
                    )
                    writer._transport = new_transport  # type: ignore[attr-defined]

                req = (
                    f"GET {path} HTTP/1.1\r\n"
                    f"Host: {host}\r\n"
                    f"User-Agent: ChromeMultiProfile/1.0\r\n"
                    f"Accept: application/json\r\n"
                    f"Connection: close\r\n\r\n"
                ).encode("latin-1")
                writer.write(req)
                await asyncio.wait_for(writer.drain(), timeout=timeout)

                chunks: list[bytes] = []
                while True:
                    chunk = await asyncio.wait_for(reader.read(8192), timeout=timeout)
                    if not chunk:
                        break
                    chunks.append(chunk)
                raw = b"".join(chunks)
                sep = raw.find(b"\r\n\r\n")
                if sep == -1:
                    raise RuntimeError("Phản hồi HTTP không hợp lệ từ dịch vụ kiểm tra IP.")
                body = raw[sep + 4 :].decode("utf-8", errors="replace").strip()
                # Handle chunked transfer encoding if returned
                json_start = body.find("{")
                json_end = body.rfind("}")
                if json_start == -1 or json_end == -1:
                    raise RuntimeError(f"Không đọc được JSON IP: {body[:120]}")
                data = json.loads(body[json_start : json_end + 1])
                latency_ms = int((time.perf_counter() - start_ts) * 1000)
                ip = str(data.get("query") or data.get("ip") or "")
                country = str(data.get("country") or "")
                isp = str(data.get("isp") or "")
                if ip:
                    return ProxyTestResult(
                        ok=True,
                        ip=ip,
                        country=country,
                        isp=isp,
                        latency_ms=latency_ms,
                    )
            except Exception as exc:
                last_err = str(exc)
            finally:
                if writer is not None:
                    try:
                        writer.close()
                        if hasattr(writer, "wait_closed"):
                            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
                    except Exception:
                        pass

        return ProxyTestResult(ok=False, error=last_err or "Không thể kiểm tra proxy.")

    def shutdown(self) -> None:
        if self._loop.is_running():
            try:
                self._run_coro(self._shutdown_async(), timeout=5.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=3.0)
        if not self._loop.is_closed():
            try:
                self._loop.close()
            except Exception:
                pass

    async def _shutdown_async(self) -> None:
        for bridge in list(self._bridges.values()):
            await bridge.stop()
        self._bridges.clear()
