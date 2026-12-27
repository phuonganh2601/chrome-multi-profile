"""End-to-end tests for LocalProxyBridge across Direct, HTTP Auth, SOCKS4a, SOCKS5 Auth, SSH, and hot-swap."""

from __future__ import annotations

import asyncio
import base64
import socket
import struct

import asyncssh
import pytest

from cmp_app.models import ProxyConfig, ProxyType
from cmp_app.proxy.bridge import LocalProxyBridge
from cmp_app.proxy.parser import parse_proxy_string


# ---------------------------------------------------------------------------
# Quick-paste parser tests
# ---------------------------------------------------------------------------


def test_parse_proxy_formats() -> None:
    p1 = parse_proxy_string("socks5://alice:p%40ss@1.2.3.4:1080")
    assert p1.proxy_type == ProxyType.SOCKS5
    assert p1.host == "1.2.3.4"
    assert p1.port == 1080
    assert p1.username == "alice"
    assert p1.password == "p@ss"

    p2 = parse_proxy_string("ssh://root:secret123@10.20.30.40:2222")
    assert p2.proxy_type == ProxyType.SSH
    assert p2.port == 2222
    assert p2.username == "root"
    assert p2.password == "secret123"

    p3 = parse_proxy_string("socks4://myuser@5.6.7.8:1080")
    assert p3.proxy_type == ProxyType.SOCKS4
    assert p3.username == "myuser"

    p4 = parse_proxy_string("192.168.1.5:8080:bob:pass:with:colon", default_type=ProxyType.HTTP)
    assert p4.proxy_type == ProxyType.HTTP
    assert p4.host == "192.168.1.5"
    assert p4.port == 8080
    assert p4.username == "bob"
    assert p4.password == "pass:with:colon"

    with pytest.raises(ValueError):
        parse_proxy_string("ftp://1.2.3.4:21")


# ---------------------------------------------------------------------------
# Helper servers for live integration tests
# ---------------------------------------------------------------------------


async def _start_target_http_server(tag: str = "OK"):
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            body = f"TARGET:{tag}".encode()
            writer.write(
                f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


async def _relay_streams(r1, w1, r2, w2) -> None:
    async def pump(src, dst):
        try:
            while data := await src.read(65536):
                dst.write(data)
                await dst.drain()
        except Exception:
            pass
        finally:
            try:
                dst.write_eof()
            except Exception:
                pass

    await asyncio.gather(pump(r1, w2), pump(r2, w1), return_exceptions=True)


async def _start_mock_http_proxy(expected_user: str, expected_pass: str):
    expected_auth = "Basic " + base64.b64encode(
        f"{expected_user}:{expected_pass}".encode()
    ).decode()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        u_writer = None
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            auth_ok = any(
                line.lower().startswith("proxy-authorization:")
                and line.split(":", 1)[1].strip() == expected_auth
                for line in lines[1:]
            )
            if not auth_ok:
                writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return

            method, target, _ = lines[0].split(" ", 2)
            if method == "CONNECT":
                host, port_s = target.rsplit(":", 1)
                u_reader, u_writer = await asyncio.open_connection(host, int(port_s))
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                await _relay_streams(reader, writer, u_reader, u_writer)
            else:
                from urllib.parse import urlsplit

                sp = urlsplit(target)
                u_reader, u_writer = await asyncio.open_connection(sp.hostname, sp.port or 80)
                u_writer.write(
                    f"{method} {sp.path or '/'} HTTP/1.1\r\nHost: {sp.netloc}\r\nConnection: close\r\n\r\n".encode()
                )
                await u_writer.drain()
                await _relay_streams(reader, writer, u_reader, u_writer)
        finally:
            if u_writer:
                u_writer.close()
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def _start_mock_socks4_proxy(expected_userid: str = ""):
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        u_writer = None
        try:
            hdr = await reader.readexactly(8)
            ver, cmd, port = struct.unpack("!BBH", hdr[:4])
            ip_bytes = hdr[4:8]
            userid = (await reader.readuntil(b"\x00"))[:-1].decode("utf-8")
            if ip_bytes[:3] == b"\x00\x00\x00" and ip_bytes[3] != 0:
                host = (await reader.readuntil(b"\x00"))[:-1].decode("utf-8")
            else:
                host = socket.inet_ntoa(ip_bytes)
            if ver != 4 or cmd != 1 or (expected_userid and userid != expected_userid):
                writer.write(b"\x00\x5b\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return
            u_reader, u_writer = await asyncio.open_connection(host, port)
            writer.write(b"\x00\x5a\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            await _relay_streams(reader, writer, u_reader, u_writer)
        finally:
            if u_writer:
                u_writer.close()
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def _start_mock_socks5_proxy(expected_user: str, expected_pass: str):
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        u_writer = None
        try:
            ver, nmethods = await reader.readexactly(2)
            methods = await reader.readexactly(nmethods)
            if ver != 5 or 0x02 not in methods:
                writer.write(b"\x05\xff")
                await writer.drain()
                return
            writer.write(b"\x05\x02")
            await writer.drain()

            subver, ulen = await reader.readexactly(2)
            user = (await reader.readexactly(ulen)).decode("utf-8")
            plen = (await reader.readexactly(1))[0]
            passwd = (await reader.readexactly(plen)).decode("utf-8")
            if subver != 1 or user != expected_user or passwd != expected_pass:
                writer.write(b"\x01\x01")
                await writer.drain()
                return
            writer.write(b"\x01\x00")
            await writer.drain()

            ver, cmd, _rsv, atyp = await reader.readexactly(4)
            if atyp == 1:
                host = socket.inet_ntoa(await reader.readexactly(4))
            elif atyp == 3:
                alen = (await reader.readexactly(1))[0]
                host = (await reader.readexactly(alen)).decode("utf-8")
            else:
                writer.write(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return
            port = struct.unpack("!H", await reader.readexactly(2))[0]
            u_reader, u_writer = await asyncio.open_connection(host, port)
            writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            await writer.drain()
            await _relay_streams(reader, writer, u_reader, u_writer)
        finally:
            if u_writer:
                u_writer.close()
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


class _MockSSHServer(asyncssh.SSHServer):
    def __init__(self, user: str, password: str) -> None:
        self._user = user
        self._password = password

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return username == self._user and password == self._password

    def connection_requested(self, dest_host: str, dest_port: int, orig_host: str, orig_port: int):
        return True  # allow TCP/IP forwarding


async def _request_via_local_bridge(
    bridge_port: int, target_host: str, target_port: int, use_connect: bool = True
) -> tuple[int, str]:
    reader, writer = await asyncio.open_connection("127.0.0.1", bridge_port)
    try:
        if use_connect:
            writer.write(
                f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                f"Host: {target_host}:{target_port}\r\n\r\n".encode()
            )
            await writer.drain()
            head = await reader.readuntil(b"\r\n\r\n")
            status_code = int(head.split(b" ", 2)[1])
            if status_code != 200:
                return status_code, head.decode("latin-1", errors="replace")
            writer.write(
                f"GET /ping HTTP/1.1\r\nHost: {target_host}:{target_port}\r\nConnection: close\r\n\r\n".encode()
            )
            await writer.drain()
        else:
            writer.write(
                f"GET http://{target_host}:{target_port}/ping HTTP/1.1\r\n"
                f"Host: {target_host}:{target_port}\r\nConnection: close\r\n\r\n".encode()
            )
            await writer.drain()

        raw = await reader.read()
        status_code = int(raw.split(b" ", 2)[1])
        body = raw.split(b"\r\n\r\n", 1)[1].decode("utf-8", errors="replace")
        return status_code, body
    finally:
        writer.close()


# ---------------------------------------------------------------------------
# Protocol tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bridge_direct_http_and_connect() -> None:
    target_srv, target_port = await _start_target_http_server("DIRECT")
    bridge = LocalProxyBridge(ProxyConfig(proxy_type=ProxyType.DIRECT, enabled=False))
    port = await bridge.start()
    try:
        code1, body1 = await _request_via_local_bridge(port, "127.0.0.1", target_port, True)
        code2, body2 = await _request_via_local_bridge(port, "127.0.0.1", target_port, False)
        assert code1 == 200 and body1 == "TARGET:DIRECT"
        assert code2 == 200 and body2 == "TARGET:DIRECT"
    finally:
        await bridge.stop()
        target_srv.close()


@pytest.mark.asyncio
async def test_bridge_http_proxy_with_auth() -> None:
    target_srv, target_port = await _start_target_http_server("HTTP_AUTH")
    proxy_srv, proxy_port = await _start_mock_http_proxy("user1", "pass1")

    ok_proxy = ProxyConfig(
        proxy_type=ProxyType.HTTP,
        host="127.0.0.1",
        port=proxy_port,
        username="user1",
        password="pass1",
        enabled=True,
    )
    bridge = LocalProxyBridge(ok_proxy)
    bport = await bridge.start()
    try:
        code, body = await _request_via_local_bridge(bport, "127.0.0.1", target_port, True)
        assert code == 200 and body == "TARGET:HTTP_AUTH"
        code_plain, body_plain = await _request_via_local_bridge(
            bport, "127.0.0.1", target_port, False
        )
        assert code_plain == 200 and body_plain == "TARGET:HTTP_AUTH"

        # Wrong password should return 502 from local bridge
        bad_proxy = ProxyConfig(
            proxy_type=ProxyType.HTTP,
            host="127.0.0.1",
            port=proxy_port,
            username="user1",
            password="wrong",
            enabled=True,
        )
        await bridge.update_proxy(bad_proxy)
        bad_code, _ = await _request_via_local_bridge(bport, "127.0.0.1", target_port, True)
        assert bad_code == 502
    finally:
        await bridge.stop()
        proxy_srv.close()
        target_srv.close()


@pytest.mark.asyncio
async def test_bridge_socks4_and_socks4a() -> None:
    target_srv, target_port = await _start_target_http_server("SOCKS4")
    s4_srv, s4_port = await _start_mock_socks4_proxy(expected_userid="s4user")

    bridge = LocalProxyBridge(
        ProxyConfig(
            proxy_type=ProxyType.SOCKS4,
            host="127.0.0.1",
            port=s4_port,
            username="s4user",
            enabled=True,
        )
    )
    bport = await bridge.start()
    try:
        # IPv4 (SOCKS4) and hostname (SOCKS4a)
        c1, b1 = await _request_via_local_bridge(bport, "127.0.0.1", target_port, True)
        c2, b2 = await _request_via_local_bridge(bport, "localhost", target_port, False)
        assert c1 == 200 and b1 == "TARGET:SOCKS4"
        assert c2 == 200 and b2 == "TARGET:SOCKS4"
    finally:
        await bridge.stop()
        s4_srv.close()
        target_srv.close()


@pytest.mark.asyncio
async def test_bridge_socks5_with_user_pass_auth() -> None:
    target_srv, target_port = await _start_target_http_server("SOCKS5_AUTH")
    s5_srv, s5_port = await _start_mock_socks5_proxy("s5user", "s5pass!@#")

    bridge = LocalProxyBridge(
        ProxyConfig(
            proxy_type=ProxyType.SOCKS5,
            host="127.0.0.1",
            port=s5_port,
            username="s5user",
            password="s5pass!@#",
            enabled=True,
        )
    )
    bport = await bridge.start()
    try:
        c1, b1 = await _request_via_local_bridge(bport, "localhost", target_port, True)
        assert c1 == 200 and b1 == "TARGET:SOCKS5_AUTH"

        # Hot-swap to wrong password -> must fail
        await bridge.update_proxy(
            ProxyConfig(
                proxy_type=ProxyType.SOCKS5,
                host="127.0.0.1",
                port=s5_port,
                username="s5user",
                password="bad",
                enabled=True,
            )
        )
        c_bad, _ = await _request_via_local_bridge(bport, "localhost", target_port, True)
        assert c_bad == 502
    finally:
        await bridge.stop()
        s5_srv.close()
        target_srv.close()


@pytest.mark.asyncio
async def test_bridge_ssh_tunnel_with_user_pass_and_hotswap() -> None:
    target_srv, target_port = await _start_target_http_server("SSH_TUNNEL")
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    ssh_server = await asyncssh.create_server(
        lambda: _MockSSHServer("sshuser", "sshpass99"),
        "127.0.0.1",
        0,
        server_host_keys=[host_key],
    )
    ssh_port = ssh_server.sockets[0].getsockname()[1]

    bridge = LocalProxyBridge(
        ProxyConfig(
            proxy_type=ProxyType.SSH,
            host="127.0.0.1",
            port=ssh_port,
            username="sshuser",
            password="sshpass99",
            enabled=True,
        )
    )
    bport = await bridge.start()
    try:
        c1, b1 = await _request_via_local_bridge(bport, "127.0.0.1", target_port, True)
        c2, b2 = await _request_via_local_bridge(bport, "127.0.0.1", target_port, False)
        assert c1 == 200 and b1 == "TARGET:SSH_TUNNEL"
        assert c2 == 200 and b2 == "TARGET:SSH_TUNNEL"

        # Hot-swap on the SAME local port to Direct without restarting bridge
        target_srv2, target_port2 = await _start_target_http_server("HOTSWAP_OK")
        try:
            await bridge.update_proxy(ProxyConfig(proxy_type=ProxyType.DIRECT, enabled=False))
            c3, b3 = await _request_via_local_bridge(bport, "127.0.0.1", target_port2, True)
            assert c3 == 200 and b3 == "TARGET:HOTSWAP_OK"
        finally:
            target_srv2.close()
    finally:
        await bridge.stop()
        ssh_server.close()
        await ssh_server.wait_closed()
        target_srv.close()
