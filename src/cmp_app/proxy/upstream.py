"""Async upstream dialers for Direct, HTTP/HTTPS, SOCKS4/4a, SOCKS5, and SSH tunnels."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import socket
import ssl
import struct
from typing import Any

import asyncssh

from cmp_app.models import ProxyConfig, ProxyType


class ProxyConnectionError(ConnectionError):
    """Raised when connecting or authenticating to an upstream proxy fails."""


class SSHTunnelPool:
    """Maintains a reusable asyncssh connection for a single profile's SSH tunnel."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._conn: asyncssh.SSHClientConnection | None = None
        self._fingerprint: tuple[str, int, str, str, str] | None = None

    async def get_connection(
        self, proxy: ProxyConfig, timeout: float = 15.0
    ) -> asyncssh.SSHClientConnection:
        fp = (
            proxy.host,
            proxy.port or 22,
            proxy.username,
            proxy.password,
            proxy.ssh_private_key_path,
        )
        async with self._lock:
            if self._conn is not None and self._fingerprint == fp:
                # Check whether the underlying transport is still alive
                transport = getattr(self._conn, "_transport", None)
                if transport is not None and not transport.is_closing():
                    return self._conn
                await self._close_locked()

            connect_kwargs: dict[str, Any] = {
                "host": proxy.host,
                "port": proxy.port or 22,
                "username": proxy.username or None,
                "known_hosts": None,
                "keepalive_interval": 20,
                "keepalive_count_max": 3,
            }
            if proxy.password:
                connect_kwargs["password"] = proxy.password
            if proxy.ssh_private_key_path:
                connect_kwargs["client_keys"] = [proxy.ssh_private_key_path]
            else:
                connect_kwargs["client_keys"] = []

            try:
                self._conn = await asyncio.wait_for(
                    asyncssh.connect(**connect_kwargs), timeout=timeout
                )
                self._fingerprint = fp
                return self._conn
            except Exception as exc:
                self._conn = None
                self._fingerprint = None
                raise ProxyConnectionError(
                    f"Không thể kết nối SSH {proxy.host}:{proxy.port or 22}: {exc}"
                ) from exc

    async def close(self) -> None:
        async with self._lock:
            await self._close_locked()

    async def _close_locked(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
                await asyncio.wait_for(self._conn.wait_closed(), timeout=2.0)
            except Exception:
                pass
            finally:
                self._conn = None
                self._fingerprint = None


def build_proxy_auth_header(username: str, password: str) -> str | None:
    if not username and not password:
        return None
    raw = f"{username}:{password}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


async def open_upstream_connection(
    proxy: ProxyConfig,
    target_host: str,
    target_port: int,
    *,
    ssh_pool: SSHTunnelPool | None = None,
    timeout: float = 15.0,
) -> tuple[Any, Any]:
    """Open an async stream to (target_host, target_port) through the configured proxy."""
    if not proxy.is_active() or proxy.proxy_type == ProxyType.DIRECT:
        try:
            return await asyncio.wait_for(
                asyncio.open_connection(target_host, target_port), timeout=timeout
            )
        except Exception as exc:
            raise ProxyConnectionError(
                f"Không thể kết nối trực tiếp tới {target_host}:{target_port}: {exc}"
            ) from exc

    if proxy.proxy_type in (ProxyType.HTTP, ProxyType.HTTPS):
        return await _dial_http_connect(proxy, target_host, target_port, timeout=timeout)
    if proxy.proxy_type == ProxyType.SOCKS4:
        return await _dial_socks4(proxy, target_host, target_port, timeout=timeout)
    if proxy.proxy_type == ProxyType.SOCKS5:
        return await _dial_socks5(proxy, target_host, target_port, timeout=timeout)
    if proxy.proxy_type == ProxyType.SSH:
        return await _dial_ssh(proxy, target_host, target_port, ssh_pool=ssh_pool, timeout=timeout)

    raise ProxyConnectionError(f"Loại proxy không được hỗ trợ: {proxy.proxy_type}")


async def _dial_http_connect(
    proxy: ProxyConfig, target_host: str, target_port: int, *, timeout: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    ssl_ctx = ssl.create_default_context() if proxy.proxy_type == ProxyType.HTTPS else None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(proxy.host, proxy.port, ssl=ssl_ctx), timeout=timeout
        )
    except Exception as exc:
        raise ProxyConnectionError(
            f"Không thể kết nối HTTP proxy {proxy.host}:{proxy.port}: {exc}"
        ) from exc

    try:
        host_formatted = f"[{target_host}]" if ":" in target_host else target_host
        lines = [
            f"CONNECT {host_formatted}:{target_port} HTTP/1.1",
            f"Host: {host_formatted}:{target_port}",
            "Proxy-Connection: Keep-Alive",
        ]
        auth_val = build_proxy_auth_header(proxy.username, proxy.password)
        if auth_val:
            lines.append(f"Proxy-Authorization: {auth_val}")
        req = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        writer.write(req)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        status_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not status_line:
            raise ProxyConnectionError("HTTP proxy đóng kết nối khi đang handshake CONNECT.")

        # Read remaining response headers until CRLF
        while True:
            hdr_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
            if not hdr_line or hdr_line in (b"\r\n", b"\n"):
                break

        status_str = status_line.decode("latin-1", errors="replace").strip()
        parts = status_str.split(" ", 2)
        if len(parts) < 2 or parts[1] != "200":
            raise ProxyConnectionError(f"HTTP proxy từ chối CONNECT: {status_str}")
        return reader, writer
    except Exception:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        raise


async def _dial_socks4(
    proxy: ProxyConfig, target_host: str, target_port: int, *, timeout: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(proxy.host, proxy.port), timeout=timeout
        )
    except Exception as exc:
        raise ProxyConnectionError(
            f"Không thể kết nối SOCKS4 proxy {proxy.host}:{proxy.port}: {exc}"
        ) from exc

    try:
        userid = proxy.username.encode("utf-8")
        try:
            ipv4 = ipaddress.IPv4Address(target_host)
            # Standard SOCKS4 with IPv4
            packet = (
                struct.pack("!BBH4s", 0x04, 0x01, target_port, ipv4.packed) + userid + b"\x00"
            )
        except ipaddress.AddressValueError:
            # SOCKS4a: 0.0.0.1 + userid\0 + domain\0
            host_bytes = target_host.encode("idna")
            packet = (
                struct.pack("!BBH4s", 0x04, 0x01, target_port, b"\x00\x00\x00\x01")
                + userid
                + b"\x00"
                + host_bytes
                + b"\x00"
            )

        writer.write(packet)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        reply = await asyncio.wait_for(reader.readexactly(8), timeout=timeout)
        if reply[0] != 0x00 or reply[1] != 0x5A:
            raise ProxyConnectionError(f"SOCKS4 từ chối kết nối (mã phản hồi: 0x{reply[1]:02x}).")
        return reader, writer
    except Exception:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        raise


async def _dial_socks5(
    proxy: ProxyConfig, target_host: str, target_port: int, *, timeout: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(proxy.host, proxy.port), timeout=timeout
        )
    except Exception as exc:
        raise ProxyConnectionError(
            f"Không thể kết nối SOCKS5 proxy {proxy.host}:{proxy.port}: {exc}"
        ) from exc

    try:
        has_auth = bool(proxy.username or proxy.password)
        methods = bytes([0x00, 0x02]) if has_auth else bytes([0x00])
        writer.write(bytes([0x05, len(methods)]) + methods)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        greeting_reply = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
        if greeting_reply[0] != 0x05:
            raise ProxyConnectionError("SOCKS5 proxy trả về phiên bản không hợp lệ.")
        chosen_method = greeting_reply[1]
        if chosen_method == 0xFF:
            raise ProxyConnectionError("SOCKS5 proxy không chấp nhận phương thức xác thực.")

        if chosen_method == 0x02:
            if not has_auth:
                raise ProxyConnectionError("SOCKS5 proxy yêu cầu username/password.")
            user_b = proxy.username.encode("utf-8")
            pass_b = proxy.password.encode("utf-8")
            if len(user_b) > 255 or len(pass_b) > 255:
                raise ProxyConnectionError("Username hoặc password SOCKS5 vượt quá 255 bytes.")
            auth_pkt = bytes([0x01, len(user_b)]) + user_b + bytes([len(pass_b)]) + pass_b
            writer.write(auth_pkt)
            await asyncio.wait_for(writer.drain(), timeout=timeout)

            auth_reply = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
            if auth_reply[1] != 0x00:
                raise ProxyConnectionError("Xác thực SOCKS5 thất bại (sai username/password).")
        elif chosen_method != 0x00:
            raise ProxyConnectionError(f"SOCKS5 yêu cầu phương thức không hỗ trợ: {chosen_method}")

        # Build CONNECT request (ATYP=0x01 IPv4, 0x04 IPv6, 0x03 Domain)
        addr_part: bytes
        try:
            ip_obj = ipaddress.ip_address(target_host)
            if isinstance(ip_obj, ipaddress.IPv4Address):
                addr_part = b"\x01" + ip_obj.packed
            else:
                addr_part = b"\x04" + ip_obj.packed
        except ValueError:
            domain_b = target_host.encode("idna")
            if len(domain_b) > 255:
                raise ProxyConnectionError(f"Tên miền quá dài: {target_host}")
            addr_part = bytes([0x03, len(domain_b)]) + domain_b

        connect_req = b"\x05\x01\x00" + addr_part + struct.pack("!H", target_port)
        writer.write(connect_req)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        hdr = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
        if hdr[0] != 0x05 or hdr[1] != 0x00:
            raise ProxyConnectionError(f"SOCKS5 CONNECT thất bại (mã lỗi: 0x{hdr[1]:02x}).")

        atyp = hdr[3]
        if atyp == 0x01:
            await asyncio.wait_for(reader.readexactly(4 + 2), timeout=timeout)
        elif atyp == 0x03:
            alen = (await asyncio.wait_for(reader.readexactly(1), timeout=timeout))[0]
            await asyncio.wait_for(reader.readexactly(alen + 2), timeout=timeout)
        elif atyp == 0x04:
            await asyncio.wait_for(reader.readexactly(16 + 2), timeout=timeout)
        else:
            raise ProxyConnectionError(f"SOCKS5 trả về ATYP không hợp lệ: {atyp}")

        return reader, writer
    except Exception:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        raise


async def _dial_ssh(
    proxy: ProxyConfig,
    target_host: str,
    target_port: int,
    *,
    ssh_pool: SSHTunnelPool | None,
    timeout: float,
) -> tuple[Any, Any]:
    ephemeral_pool = ssh_pool is None
    pool = ssh_pool or SSHTunnelPool()
    conn = await pool.get_connection(proxy, timeout=timeout)
    try:
        reader, writer = await asyncio.wait_for(
            conn.open_connection(target_host, target_port), timeout=timeout
        )
        if ephemeral_pool:
            # Attach cleanup reference to writer so closing closes the ephemeral SSH conn
            orig_close = writer.close

            def _close_with_conn() -> None:
                orig_close()
                try:
                    conn.close()
                except Exception:
                    pass

            writer.close = _close_with_conn  # type: ignore[method-assign]
        return reader, writer
    except Exception as exc:
        if ephemeral_pool:
            await pool.close()
        raise ProxyConnectionError(
            f"SSH forwarding tới {target_host}:{target_port} thất bại: {exc}"
        ) from exc
