"""
Service registry and auto-discovery for OTT-DL.
Discovers services from subfolders and provides detect_service().
"""

import importlib
import logging
import os
import re
from pathlib import Path
from typing import Optional

from ottdl.services.base import BaseService
from ottdl.utils.collections import as_list

log = logging.getLogger("Services")

# Service registry: maps service tag -> service class
SERVICE_MAP: dict[str, type] = {}


def _discover_services():
    """Auto-discover service classes from subdirectories."""
    services_dir = Path(__file__).parent
    for item in services_dir.iterdir():
        if not item.is_dir():
            continue
        if item.name.startswith("_") or item.name.startswith("."):
            continue
        init_file = item / "__init__.py"
        if not init_file.exists():
            continue
        try:
            module = importlib.import_module(f"ottdl.services.{item.name}")
            # Find the service class in the module
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if (
                    isinstance(attr, type)
                    and issubclass(attr, BaseService)
                    and attr is not BaseService
                    and hasattr(attr, "ALIASES")
                    and attr.ALIASES
                ):
                    SERVICE_MAP[item.name] = attr
                    log.debug(f"Registered service: {item.name} -> {attr.__name__}")
                    break
        except Exception as e:
            log.warning(f"Failed to load service {item.name}: {e}")


def detect_service(url: str) -> Optional[tuple[type, str, str]]:
    """
    Detect which service a URL belongs to.

    Args:
        url: Content URL to match.

    Returns:
        Tuple of (service_class, service_tag, content_id) if matched, None otherwise.
    """
    for tag, service_cls in SERVICE_MAP.items():
        match = service_cls.match_url(url)
        if match:
            content_id = match.get("id", "")
            log.info(f"Detected service: {tag} (ID: {content_id})")
            return (service_cls, tag, content_id)
    return None


def get_service_class(tag: str) -> Optional[type]:
    """Get a service class by its tag name."""
    return SERVICE_MAP.get(tag)


def list_services() -> list[str]:
    """List all registered service tags."""
    return list(SERVICE_MAP.keys())


# Auto-discover on import
_discover_services()
