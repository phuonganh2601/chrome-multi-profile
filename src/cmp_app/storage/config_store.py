"""Persistent JSON configuration store with encrypted secrets, Windows-safe saves, and 10-profile cap."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path

from cmp_app.constants import (
    MAX_PROFILES,
    PROFILE_COLORS,
    get_app_data_dir,
    get_default_shared_extension_dir,
    get_profiles_root,
)
from cmp_app.models import AppConfig, ProfileConfig
from cmp_app.storage.crypto import SecretCipher


class MaxProfilesReachedError(ValueError):
    """Raised when attempting to add more than MAX_PROFILES profiles."""


class ConfigStore:
    """Loads, validates, and reliably persists AppConfig on Windows & Linux."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = (data_dir or get_app_data_dir()).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.key_path = self.data_dir / ".secret.key"
        self._cipher = SecretCipher(self.key_path)

    def get_profile_user_data_dir(self, profile_id: str) -> Path:
        path = get_profiles_root(self.data_dir) / profile_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def load(self) -> AppConfig:
        if not self.config_path.exists():
            cfg = AppConfig()
            cfg.extension.shared_dir = str(get_default_shared_extension_dir(self.data_dir))
            cfg.profiles = [
                ProfileConfig(
                    name="Profile 1",
                    color_tag=PROFILE_COLORS[0],
                )
            ]
            self.save(cfg)
            return cfg

        raw_text = self.config_path.read_text(encoding="utf-8")
        raw_data = json.loads(raw_text)
        cfg = AppConfig.from_dict(raw_data)
        cfg.extension.github_token = self._cipher.decrypt(cfg.extension.github_token)
        if not cfg.extension.shared_dir:
            cfg.extension.shared_dir = str(get_default_shared_extension_dir(self.data_dir))
        for profile in cfg.profiles:
            profile.proxy.password = self._cipher.decrypt(profile.proxy.password)
        if len(cfg.profiles) > MAX_PROFILES:
            cfg.profiles = cfg.profiles[:MAX_PROFILES]
        return cfg

    def save(self, config: AppConfig) -> None:
        if len(config.profiles) > MAX_PROFILES:
            raise MaxProfilesReachedError(
                f"Chỉ hỗ trợ tối đa {MAX_PROFILES} profile (hiện có {len(config.profiles)})."
            )

        payload = copy.deepcopy(config.to_dict())
        ext_dict = payload.get("extension") or {}
        if ext_dict.get("github_token"):
            ext_dict["github_token"] = self._cipher.encrypt(str(ext_dict["github_token"]))

        for profile_dict in payload.get("profiles") or []:
            proxy_dict = profile_dict.get("proxy") or {}
            if proxy_dict.get("password"):
                proxy_dict["password"] = self._cipher.encrypt(str(proxy_dict["password"]))

        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._atomic_write_text(self.config_path, serialized)

    @staticmethod
    def _atomic_write_text(target: Path, content: str) -> None:
        """Write file atomically with Windows AV/Defender retry and direct-write fallback."""
        fd, tmp_path = tempfile.mkstemp(prefix=".config_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass

            last_err: OSError | None = None
            for attempt in range(8):
                try:
                    os.replace(tmp_path, target)
                    return
                except PermissionError as exc:
                    last_err = exc
                    time.sleep(0.025 * (attempt + 1))
                except OSError as exc:
                    last_err = exc
                    time.sleep(0.025 * (attempt + 1))

            # Fallback if Windows AV holds a transient rename lock on target
            try:
                with open(target, "w", encoding="utf-8") as fh:
                    fh.write(content)
                    fh.flush()
                return
            except OSError:
                if last_err is not None:
                    raise last_err
                raise
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def add_profile(self, config: AppConfig, profile: ProfileConfig) -> ProfileConfig:
        if len(config.profiles) >= MAX_PROFILES:
            raise MaxProfilesReachedError(f"Đã đạt giới hạn tối đa {MAX_PROFILES} profile.")
        config.profiles.append(profile)
        try:
            self.save(config)
        except Exception:
            # Roll back in-memory mutation if disk write fails
            if config.profiles and config.profiles[-1] is profile:
                config.profiles.pop()
            raise
        return profile

    def update_profile(self, config: AppConfig, updated: ProfileConfig) -> None:
        for idx, existing in enumerate(config.profiles):
            if existing.id == updated.id:
                previous = config.profiles[idx]
                config.profiles[idx] = updated
                try:
                    self.save(config)
                except Exception:
                    config.profiles[idx] = previous
                    raise
                return
        raise KeyError(f"Không tìm thấy profile với id={updated.id}")

    def delete_profile(self, config: AppConfig, profile_id: str) -> None:
        previous = list(config.profiles)
        config.profiles = [p for p in config.profiles if p.id != profile_id]
        try:
            self.save(config)
        except Exception:
            config.profiles = previous
            raise
