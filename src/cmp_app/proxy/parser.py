"""Quick-paste parser for HTTP, HTTPS, SOCKS4, SOCKS5, and SSH proxy strings."""

from __future__ import annotations

from urllib.parse import unquote, urlparse

from cmp_app.models import ProxyConfig, ProxyType

_SCHEME_MAP = {
    "http": ProxyType.HTTP,
    "https": ProxyType.HTTPS,
    "socks4": ProxyType.SOCKS4,
    "socks4a": ProxyType.SOCKS4,
    "socks5": ProxyType.SOCKS5,
    "socks5h": ProxyType.SOCKS5,
    "socks": ProxyType.SOCKS5,
    "ssh": ProxyType.SSH,
}

_DEFAULT_PORTS = {
    ProxyType.HTTP: 8080,
    ProxyType.HTTPS: 443,
    ProxyType.SOCKS4: 1080,
    ProxyType.SOCKS5: 1080,
    ProxyType.SSH: 22,
}


def parse_proxy_string(raw: str, default_type: ProxyType = ProxyType.HTTP) -> ProxyConfig:
    """Parse common proxy string formats into a ProxyConfig.

    Supported formats:
    - scheme://[user[:pass]@]host[:port]
    - user:pass@host:port
    - host:port:user:pass
    - host:port
    """
    text = raw.strip()
    if not text:
        raise ValueError("Chuỗi proxy trống.")

    if "://" in text:
        parsed = urlparse(text)
        scheme = (parsed.scheme or "").lower()
        proxy_type = _SCHEME_MAP.get(scheme)
        if proxy_type is None:
            raise ValueError(f"Không hỗ trợ giao thức proxy: {scheme}")
        host = parsed.hostname or ""
        if not host:
            raise ValueError("Không tìm thấy host trong chuỗi proxy.")
        port = parsed.port or _DEFAULT_PORTS[proxy_type]
        username = unquote(parsed.username) if parsed.username else ""
        password = unquote(parsed.password) if parsed.password else ""
        return ProxyConfig(
            proxy_type=proxy_type,
            host=host,
            port=port,
            username=username,
            password=password,
            enabled=True,
        )

    effective_type = default_type if default_type != ProxyType.DIRECT else ProxyType.HTTP

    # user:pass@host:port
    if "@" in text:
        creds, hostport = text.rsplit("@", 1)
        if ":" in creds:
            username, password = creds.split(":", 1)
        else:
            username, password = creds, ""
        host, port = _split_host_port(hostport, _DEFAULT_PORTS[effective_type])
        return ProxyConfig(
            proxy_type=effective_type,
            host=host,
            port=port,
            username=username,
            password=password,
            enabled=True,
        )

    # host:port:user:pass or host:port
    parts = text.split(":")
    if len(parts) == 2:
        host, port_str = parts
        return ProxyConfig(
            proxy_type=effective_type,
            host=host.strip(),
            port=_parse_port(port_str),
            enabled=True,
        )
    if len(parts) >= 4:
        host = parts[0].strip()
        port = _parse_port(parts[1])
        username = parts[2]
        password = ":".join(parts[3:])
        return ProxyConfig(
            proxy_type=effective_type,
            host=host,
            port=port,
            username=username,
            password=password,
            enabled=True,
        )

    raise ValueError(
        "Định dạng proxy không hợp lệ. Ví dụ: socks5://user:pass@1.2.3.4:1080, "
        "ssh://user:pass@1.2.3.4:22, hoặc 1.2.3.4:8080:user:pass"
    )


def _split_host_port(hostport: str, default_port: int) -> tuple[str, int]:
    hostport = hostport.strip()
    if hostport.startswith("["):
        # IPv6 literal [::1]:8080
        end = hostport.find("]")
        if end == -1:
            raise ValueError("Địa chỉ IPv6 không hợp lệ.")
        host = hostport[1:end]
        rest = hostport[end + 1 :]
        if rest.startswith(":"):
            return host, _parse_port(rest[1:])
        return host, default_port
    if ":" in hostport:
        host, port_str = hostport.rsplit(":", 1)
        return host.strip(), _parse_port(port_str)
    return hostport, default_port


def _parse_port(port_str: str) -> int:
    try:
        port = int(port_str.strip())
    except ValueError as exc:
        raise ValueError(f"Port không hợp lệ: {port_str}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"Port phải nằm trong khoảng 1-65535 (nhận được {port}).")
    return port
