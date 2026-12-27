"""Per-profile local HTTP/CONNECT proxy server forwarding to any upstream protocol."""

from __future__ import annotations

import asyncio
import ssl
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from cmp_app.models import ProxyConfig, ProxyType
from cmp_app.proxy.upstream import (
    ProxyConnectionError,
    SSHTunnelPool,
    build_proxy_auth_header,
    open_upstream_connection,
)

BUFFER_SIZE = 65536


@dataclass
class BridgeStats:
    local_port: int = 0
    active_connections: int = 0
    total_connections: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    last_error: str = ""
    proxy_summary: str = "Direct"


class LocalProxyBridge:
    """Listens on 127.0.0.1:<ephemeral_port> and forwards browser traffic upstream.

    Supports hot-swapping the upstream ProxyConfig without changing the local port
    or restarting Chrome.
    """

    def __init__(self, proxy: ProxyConfig, timeout: float = 20.0) -> None:
        self._proxy: ProxyConfig = proxy
        self._timeout = timeout
        self._ssh_pool = SSHTunnelPool()
        self._server: asyncio.AbstractServer | None = None
        self._port: int = 0
        self._stats = BridgeStats(proxy_summary=proxy.display_summary())
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def port(self) -> int:
        return self._port

    @property
    def proxy(self) -> ProxyConfig:
        return self._proxy

    def get_stats(self) -> BridgeStats:
        return BridgeStats(
            local_port=self._port,
            active_connections=self._stats.active_connections,
            total_connections=self._stats.total_connections,
            bytes_sent=self._stats.bytes_sent,
            bytes_received=self._stats.bytes_received,
            last_error=self._stats.last_error,
            proxy_summary=self._proxy.display_summary(),
        )

    async def start(self) -> int:
        self._server = await asyncio.start_server(
            self._handle_client, host="127.0.0.1", port=0
        )
        sock = self._server.sockets[0]
        self._port = int(sock.getsockname()[1])
        self._stats.local_port = self._port
        return self._port

    async def update_proxy(self, new_proxy: ProxyConfig) -> None:
        """Hot-swap upstream proxy configuration."""
        old_type = self._proxy.proxy_type
        self._proxy = new_proxy
        self._stats.proxy_summary = new_proxy.display_summary()
        self._stats.last_error = ""
        if old_type == ProxyType.SSH or new_proxy.proxy_type == ProxyType.SSH:
            await self._ssh_pool.close()

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            except Exception:
                pass
            self._server = None
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self._ssh_pool.close()

    async def _handle_client(
        self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        self._stats.active_connections += 1
        self._stats.total_connections += 1
        upstream_writer: Any = None
        try:
            raw_head = await asyncio.wait_for(
                client_reader.readuntil(b"\r\n\r\n"), timeout=self._timeout
            )
            lines = raw_head.split(b"\r\n")
            if not lines or not lines[0]:
                return
            request_line = lines[0].decode("latin-1", errors="replace")
            parts = request_line.split(" ", 2)
            if len(parts) < 3:
                await self._send_error(client_writer, 400, "Bad Request")
                return

            method, target, version = parts
            headers = lines[1:-2]  # exclude trailing empty lines
            proxy = self._proxy

            if method.upper() == "CONNECT":
                target_host, target_port = _parse_connect_target(target)
                upstream_reader, upstream_writer = await open_upstream_connection(
                    proxy,
                    target_host,
                    target_port,
                    ssh_pool=self._ssh_pool,
                    timeout=self._timeout,
                )
                client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await client_writer.drain()
                await self._relay(client_reader, client_writer, upstream_reader, upstream_writer)
            else:
                upstream_reader, upstream_writer = await self._forward_plain_http(
                    proxy, method, target, version, headers
                )
                await self._relay(client_reader, client_writer, upstream_reader, upstream_writer)
        except asyncio.IncompleteReadError:
            pass
        except asyncio.CancelledError:
            raise
        except ProxyConnectionError as exc:
            self._stats.last_error = str(exc)
            await self._send_error(client_writer, 502, "Bad Gateway", str(exc))
        except Exception as exc:
            self._stats.last_error = str(exc)
            await self._send_error(client_writer, 502, "Bad Gateway", str(exc))
        finally:
            self._stats.active_connections = max(0, self._stats.active_connections - 1)
            await _safe_close(upstream_writer)
            await _safe_close(client_writer)
            if task is not None:
                self._tasks.discard(task)

    async def _forward_plain_http(
        self,
        proxy: ProxyConfig,
        method: str,
        target: str,
        version: str,
        headers: list[bytes],
    ) -> tuple[Any, Any]:
        split = urlsplit(target)
        host = split.hostname
        port = split.port or (443 if split.scheme == "https" else 80)

        if not host:
            # Extract from Host header if origin-form request was sent
            for h in headers:
                if h.lower().startswith(b"host:"):
                    host_val = h.split(b":", 1)[1].decode("latin-1").strip()
                    host, port = _parse_connect_target(host_val, default_port=80)
                    break
        if not host:
            raise ProxyConnectionError("Không xác định được host cho HTTP request.")

        # If upstream is HTTP/HTTPS proxy, forward the absolute-URI HTTP request directly
        if proxy.is_active() and proxy.proxy_type in (ProxyType.HTTP, ProxyType.HTTPS):
            ssl_ctx = ssl.create_default_context() if proxy.proxy_type == ProxyType.HTTPS else None
            try:
                u_reader, u_writer = await asyncio.wait_for(
                    asyncio.open_connection(proxy.host, proxy.port, ssl=ssl_ctx),
                    timeout=self._timeout,
                )
            except Exception as exc:
                raise ProxyConnectionError(
                    f"Không thể kết nối HTTP proxy {proxy.host}:{proxy.port}: {exc}"
                ) from exc

            filtered = [
                h for h in headers if not h.lower().startswith(b"proxy-authorization:")
            ]
            auth_val = build_proxy_auth_header(proxy.username, proxy.password)
            if auth_val:
                filtered.append(f"Proxy-Authorization: {auth_val}".encode("latin-1"))

            abs_url = target if split.scheme else f"http://{host}:{port}{target}"
            req_bytes = (
                f"{method} {abs_url} {version}\r\n".encode("latin-1")
                + b"\r\n".join(filtered)
                + b"\r\n\r\n"
            )
            u_writer.write(req_bytes)
            await u_writer.drain()
            return u_reader, u_writer

        # For Direct / SOCKS4 / SOCKS5 / SSH: dial target directly via tunnel & send origin-form
        u_reader, u_writer = await open_upstream_connection(
            proxy, host, port, ssh_pool=self._ssh_pool, timeout=self._timeout
        )
        path = split.path or "/"
        if split.query:
            path = f"{path}?{split.query}"
        filtered_headers: list[bytes] = []
        has_host = False
        for h in headers:
            lower = h.lower()
            if lower.startswith(b"proxy-connection:") or lower.startswith(b"proxy-authorization:"):
                continue
            if lower.startswith(b"host:"):
                has_host = True
            filtered_headers.append(h)
        if not has_host:
            host_hdr = host if port == 80 else f"{host}:{port}"
            filtered_headers.insert(0, f"Host: {host_hdr}".encode("latin-1"))

        req_bytes = (
            f"{method} {path} {version}\r\n".encode("latin-1")
            + b"\r\n".join(filtered_headers)
            + b"\r\n\r\n"
        )
        u_writer.write(req_bytes)
        await u_writer.drain()
        return u_reader, u_writer

    async def _relay(
        self,
        c_reader: Any,
        c_writer: Any,
        u_reader: Any,
        u_writer: Any,
    ) -> None:
        async def pipe(src: Any, dst: Any, is_upload: bool) -> None:
            try:
                while True:
                    data = await src.read(BUFFER_SIZE)
                    if not data:
                        break
                    dst.write(data)
                    await dst.drain()
                    if is_upload:
                        self._stats.bytes_sent += len(data)
                    else:
                        self._stats.bytes_received += len(data)
            except Exception:
                pass
            finally:
                try:
                    if hasattr(dst, "can_write_eof") and dst.can_write_eof():
                        dst.write_eof()
                    elif hasattr(dst, "write_eof"):
                        dst.write_eof()
                except Exception:
                    pass

        t1 = asyncio.create_task(pipe(c_reader, u_writer, True))
        t2 = asyncio.create_task(pipe(u_reader, c_writer, False))
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            # Give the other half a brief grace period to flush remaining response bytes
            try:
                await asyncio.wait_for(p, timeout=0.5)
            except Exception:
                p.cancel()

    async def _send_error(
        self, writer: asyncio.StreamWriter, code: int, reason: str, detail: str = ""
    ) -> None:
        try:
            body = detail.encode("utf-8", errors="replace")
            resp = (
                f"HTTP/1.1 {code} {reason}\r\n"
                f"Content-Type: text/plain; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("latin-1") + body
            writer.write(resp)
            await writer.drain()
        except Exception:
            pass


def _parse_connect_target(target: str, default_port: int = 443) -> tuple[str, int]:
    target = target.strip()
    if target.startswith("["):
        end = target.find("]")
        if end == -1:
            raise ProxyConnectionError(f"Target IPv6 không hợp lệ: {target}")
        host = target[1:end]
        rest = target[end + 1 :]
        if rest.startswith(":"):
            return host, int(rest[1:])
        return host, default_port
    if ":" in target:
        host, port_s = target.rsplit(":", 1)
        return host, int(port_s)
    return target, default_port


async def _safe_close(writer: Any) -> None:
    if writer is None:
        return
    try:
        writer.close()
        if hasattr(writer, "wait_closed"):
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
    except Exception:
        pass
