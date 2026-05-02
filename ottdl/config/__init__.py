"""
Configuration module for OTT-DL.

Loads config.yml and provides Config, Directories, and Filenames classes.
"""

import os
import sys
import logging
from pathlib import Path
from typing import Any, Optional

import yaml

log = logging.getLogger("Config")


def merge_dict(base: dict, override: dict) -> dict:
    """Deep merge override into base dict."""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = merge_dict(result[key], value)
        else:
            result[key] = value
    return result


class Directories:
    """Manages all directory paths."""

    def __init__(self, base_dir: Path, dir_config: dict):
        self.base = base_dir
        self.downloads = self._resolve(dir_config.get("downloads", "downloads"))
        self.temp = self._resolve(dir_config.get("temp", "temp"))
        self.cache = self._resolve(dir_config.get("cache", "cache"))
        self.cookies = self._resolve(dir_config.get("cookies", "cookies"))
        self.devices = self._resolve(dir_config.get("devices", "devices"))
        self.binaries = self._resolve(dir_config.get("binaries", "binaries"))
        self.logs = self._resolve(dir_config.get("logs", "logs"))
        self.data = base_dir

    def _resolve(self, path_str: str) -> Path:
        """Resolve path relative to base or as absolute."""
        p = Path(path_str)
        if p.is_absolute():
            return p
        return self.base / p


class Filenames:
    """Standard filenames used across the project."""
    LOG = "ottdl.log"
    DATABASE = "ottdl.db"
    KEY_STORE = "key_store.db"


class Config:
    """Main configuration class."""

    def __init__(self, config_path: Optional[Path] = None):
        self._data: dict = {}
        self._base_dir = self._find_base_dir()

        if config_path is None:
            config_path = self._base_dir / "config.yml"

        if config_path.exists():
            with open(config_path, "r", encoding="utf-8") as f:
                self._data = yaml.safe_load(f) or {}
            log.info(f"Loaded config from {config_path}")
        else:
            log.warning(f"Config file not found: {config_path}")

    @staticmethod
    def _find_base_dir() -> Path:
        """Find the project base directory."""
        # Check if running from the project directory
        cwd = Path.cwd()
        if (cwd / "config.yml").exists():
            return cwd
        # Check relative to the package
        pkg_dir = Path(__file__).parent.parent.parent
        if (pkg_dir / "config.yml").exists():
            return pkg_dir
        return cwd

    @property
    def bot(self) -> dict:
        return self._data.get("bot", {})

    @property
    def bot_token(self) -> str:
        return self.bot.get("token", "")

    @property
    def api_id(self) -> int:
        return self.bot.get("api_id", 0)

    @property
    def api_hash(self) -> str:
        return self.bot.get("api_hash", "")

    @property
    def log_channel(self) -> int:
        return self.bot.get("log_channel", 0)

    @property
    def owner_ids(self) -> list:
        return self.bot.get("owner_ids", [])

    @property
    def cdm_config(self) -> dict:
        return self._data.get("cdm", {})

    @property
    def cdm_api_list(self) -> list:
        return self._data.get("cdm_api", [])

    @property
    def drm_system_config(self) -> dict:
        return self._data.get("drm_system", {"default": "widevine"})

    @property
    def credentials(self) -> dict:
        return self._data.get("credentials", {})

    @property
    def upload_config(self) -> dict:
        return self._data.get("upload", {"default": "telegram"})

    @property
    def key_vaults(self) -> list:
        return self._data.get("key_vaults", [])

    @property
    def downloaders(self) -> dict:
        return self._data.get("downloaders", {"default": "requests"})

    @property
    def headers(self) -> dict:
        return self._data.get("headers", {})

    @property
    def output_template(self) -> dict:
        return self._data.get("output_template", {
            "movies": "{title}.{year}.{quality}.{source}.WEB-DL.{audio}.{codec}-{tag}",
            "series": "{title}.{season_episode}.{episode_name}.{quality}.{source}.WEB-DL.{audio}.{codec}-{tag}",
        })

    @property
    def tag(self) -> str:
        return self._data.get("tag", "OTT-DL")

    @property
    def decrypter(self) -> str:
        return self._data.get("decrypter", "mp4decrypt")

    @property
    def proxies(self) -> dict:
        return self._data.get("proxies", {})

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    # --- CDM Resolution ---

    def get_cdm_device_name(self, service_tag: str) -> str:
        """Get the local CDM device name for a service."""
        return self.cdm_config.get(service_tag, self.cdm_config.get("default", ""))

    def get_drm_system(self, service_tag: str) -> str:
        """Get the DRM system preference for a service (widevine/playready)."""
        return self.drm_system_config.get(
            service_tag, self.drm_system_config.get("default", "widevine")
        )

    def get_cdm_api(self, drm_type: str = "WIDEVINE") -> Optional[dict]:
        """Get the first matching remote CDM API config for the given DRM type."""
        drm_type = drm_type.upper()
        for api in self.cdm_api_list:
            if api.get("type", "").upper() == drm_type:
                return api
        return None

    # --- Service Config Loading ---

    def load_service_config(self, service_tag: str) -> dict:
        """Load service-specific config.yaml from services/<TAG>/config.yaml."""
        config_path = (
            Path(__file__).parent.parent / "services" / service_tag / "config.yaml"
        )
        if config_path.exists():
            with open(config_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        return {}

    def get_credential(self, service_tag: str) -> Optional[tuple]:
        """Get credentials for a service as (username, password) or None."""
        cred = self.credentials.get(service_tag, "")
        if cred and ":" in cred:
            parts = cred.split(":", 1)
            return (parts[0], parts[1])
        return None

    def get_proxy(self, service_tag: str) -> Optional[str]:
        """Get proxy URL for a service."""
        return self.proxies.get(service_tag, self.proxies.get("default"))

    def __repr__(self) -> str:
        return f"Config(bot_token={'***' if self.bot_token else 'NOT SET'}, services={list(self.cdm_config.keys())})"


# --- Global instances ---
config = Config()
directories = Directories(config._base_dir, config._data.get("directories", {}))
filenames = Filenames()
