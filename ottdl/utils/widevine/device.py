"""
Widevine device loader — stub.
"""

import logging
from pathlib import Path
from typing import Optional

log = logging.getLogger("Widevine.Device")


class LocalDevice:
    """
    Load a local Widevine .wvd device file.

    NOTE: This is a stub. For real device loading, use pywidevine:
        from pywidevine.device import Device
        device = Device.load(path)
    """

    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.name = path.stem if path else "unknown"
        self.security_level = 3

    @classmethod
    def load(cls, path: Path) -> "LocalDevice":
        """Load a .wvd device file."""
        if not path.exists():
            raise FileNotFoundError(f"Device file not found: {path}")
        log.info(f"Loaded device: {path.name}")
        return cls(path=path)

    def __repr__(self):
        return f"LocalDevice({self.name})"
