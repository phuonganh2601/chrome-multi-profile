"""Core data models for Chrome Multi-Profile Manager."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ProxyType(str, Enum):
    DIRECT = "direct"
    HTTP = "http"
    HTTPS = "https"
    SOCKS4 = "socks4"
    SOCKS5 = "socks5"
    SSH = "ssh"

    @property
    def label(self) -> str:
        return {
            ProxyType.DIRECT: "Direct",
            ProxyType.HTTP: "HTTP",
            ProxyType.HTTPS: "HTTPS",
            ProxyType.SOCKS4: "SOCKS4",
            ProxyType.SOCKS5: "SOCKS5",
            ProxyType.SSH: "SSH",
        }[self]


class ExtensionLoadMode(str, Enum):
    CDP_PIPE = "cdp_pipe"
    LOAD_EXTENSION_FLAG = "load_extension_flag"


@dataclass
class ProxyConfig:
    proxy_type: ProxyType = ProxyType.DIRECT
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""
    ssh_private_key_path: str = ""
    enabled: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.proxy_type, ProxyType):
            try:
                self.proxy_type = ProxyType(str(self.proxy_type).lower())
            except ValueError:
                self.proxy_type = ProxyType.DIRECT

    def is_active(self) -> bool:
        return (
            self.enabled
            and self.proxy_type != ProxyType.DIRECT
            and bool(self.host.strip())
            and self.port > 0
        )

    def display_summary(self) -> str:
        if not self.is_active():
            return "Direct"
        auth = f"{self.username}@" if self.username else ""
        return f"{self.proxy_type.label} {auth}{self.host}:{self.port}"

    def to_dict(self) -> dict[str, Any]:
        pt = (
            self.proxy_type
            if isinstance(self.proxy_type, ProxyType)
            else ProxyType(str(self.proxy_type).lower())
        )
        return {
            "proxy_type": pt.value,
            "host": self.host,
            "port": int(self.port),
            "username": self.username,
            "password": self.password,
            "ssh_private_key_path": self.ssh_private_key_path,
            "enabled": bool(self.enabled),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ProxyConfig:
        if not data:
            return cls()
        raw_type = str(data.get("proxy_type", ProxyType.DIRECT.value)).lower()
        try:
            proxy_type = ProxyType(raw_type)
        except ValueError:
            proxy_type = ProxyType.DIRECT
        return cls(
            proxy_type=proxy_type,
            host=str(data.get("host", "")).strip(),
            port=int(data.get("port", 0) or 0),
            username=str(data.get("username", "")),
            password=str(data.get("password", "")),
            ssh_private_key_path=str(data.get("ssh_private_key_path", "")),
            enabled=bool(data.get("enabled", False)),
        )


@dataclass
class ProfileConfig:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str = "Profile 1"
    proxy: ProxyConfig = field(default_factory=ProxyConfig)
    startup_url: str = "https://www.google.com"
    extra_args: str = ""
    color_tag: str = "#3B82F6"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "proxy": self.proxy.to_dict(),
            "startup_url": self.startup_url,
            "extra_args": self.extra_args,
            "color_tag": self.color_tag,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProfileConfig:
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:10]),
            name=str(data.get("name") or "Profile"),
            proxy=ProxyConfig.from_dict(data.get("proxy")),
            startup_url=str(data.get("startup_url", "https://www.google.com")),
            extra_args=str(data.get("extra_args", "")),
            color_tag=str(data.get("color_tag", "#3B82F6")),
            notes=str(data.get("notes", "")),
        )


@dataclass
class ExtensionConfig:
    shared_dir: str = ""
    github_repo_url: str = ""
    github_branch: str = "main"
    github_token: str = ""
    subfolder: str = ""
    post_pull_command: str = ""
    force_reset_on_pull: bool = False
    auto_reload_tabs_after_ext_reload: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "shared_dir": self.shared_dir,
            "github_repo_url": self.github_repo_url,
            "github_branch": self.github_branch,
            "github_token": self.github_token,
            "subfolder": self.subfolder,
            "post_pull_command": self.post_pull_command,
            "force_reset_on_pull": bool(self.force_reset_on_pull),
            "auto_reload_tabs_after_ext_reload": bool(self.auto_reload_tabs_after_ext_reload),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ExtensionConfig:
        if not data:
            return cls()
        return cls(
            shared_dir=str(data.get("shared_dir", "")),
            github_repo_url=str(data.get("github_repo_url", "")),
            github_branch=str(data.get("github_branch", "main") or "main"),
            github_token=str(data.get("github_token", "")),
            subfolder=str(data.get("subfolder", "")),
            post_pull_command=str(data.get("post_pull_command", "")),
            force_reset_on_pull=bool(data.get("force_reset_on_pull", False)),
            auto_reload_tabs_after_ext_reload=bool(
                data.get("auto_reload_tabs_after_ext_reload", True)
            ),
        )


@dataclass
class AppConfig:
    chrome_binary_path: str = ""
    extension_load_mode: ExtensionLoadMode = ExtensionLoadMode.CDP_PIPE
    embed_browsers: bool = True
    portrait_width: int = 700
    throttle_hidden_tabs: bool = True
    auto_reload_on_crash: bool = True
    batch_delay_seconds: int = 10
    extension: ExtensionConfig = field(default_factory=ExtensionConfig)
    profiles: list[ProfileConfig] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.extension_load_mode, ExtensionLoadMode):
            try:
                self.extension_load_mode = ExtensionLoadMode(str(self.extension_load_mode))
            except ValueError:
                self.extension_load_mode = ExtensionLoadMode.CDP_PIPE
        try:
            self.portrait_width = max(380, min(1600, int(self.portrait_width)))
        except (TypeError, ValueError):
            self.portrait_width = 700
        self.throttle_hidden_tabs = bool(self.throttle_hidden_tabs)
        self.auto_reload_on_crash = bool(self.auto_reload_on_crash)
        try:
            self.batch_delay_seconds = max(0, min(300, int(self.batch_delay_seconds)))
        except (TypeError, ValueError):
            self.batch_delay_seconds = 10

    def to_dict(self) -> dict[str, Any]:
        mode = (
            self.extension_load_mode
            if isinstance(self.extension_load_mode, ExtensionLoadMode)
            else ExtensionLoadMode(str(self.extension_load_mode))
        )
        return {
            "chrome_binary_path": self.chrome_binary_path,
            "extension_load_mode": mode.value,
            "embed_browsers": bool(self.embed_browsers),
            "portrait_width": int(self.portrait_width),
            "throttle_hidden_tabs": bool(self.throttle_hidden_tabs),
            "auto_reload_on_crash": bool(self.auto_reload_on_crash),
            "batch_delay_seconds": int(self.batch_delay_seconds),
            "extension": self.extension.to_dict(),
            "profiles": [p.to_dict() for p in self.profiles],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AppConfig:
        if not data:
            return cls()
        raw_mode = str(data.get("extension_load_mode", ExtensionLoadMode.CDP_PIPE.value))
        try:
            load_mode = ExtensionLoadMode(raw_mode)
        except ValueError:
            load_mode = ExtensionLoadMode.CDP_PIPE
        profiles = [ProfileConfig.from_dict(p) for p in (data.get("profiles") or [])]
        return cls(
            chrome_binary_path=str(data.get("chrome_binary_path", "")),
            extension_load_mode=load_mode,
            embed_browsers=bool(data.get("embed_browsers", True)),
            portrait_width=int(data.get("portrait_width", 700)),
            throttle_hidden_tabs=bool(data.get("throttle_hidden_tabs", True)),
            auto_reload_on_crash=bool(data.get("auto_reload_on_crash", True)),
            batch_delay_seconds=int(data.get("batch_delay_seconds", 10)),
            extension=ExtensionConfig.from_dict(data.get("extension")),
            profiles=profiles,
        )
