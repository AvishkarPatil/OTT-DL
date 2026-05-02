"""
Widevine CDM utilities for OTT-DL.
Stub module — actual Widevine CDM handling should use
a full implementation like pywidevine or VT's widevine module.

This module provides the interface expected by the download pipeline.
For production, copy the widevine directory from vinetrimmer or
install pywidevine and adapt accordingly.
"""

import logging
from pathlib import Path
from typing import Optional

log = logging.getLogger("Widevine")


class PSSH:
    """PSSH box parser — stub."""

    def __init__(self, pssh_b64: Optional[str] = None):
        self.data = pssh_b64
        self.init_data = None

        if pssh_b64:
            import base64
            try:
                self.init_data = base64.b64decode(pssh_b64)
            except Exception:
                self.init_data = pssh_b64.encode()

    def __repr__(self):
        return f"PSSH({self.data[:20]}...)" if self.data else "PSSH(empty)"


class Key:
    """Represents a decryption key."""

    def __init__(self, kid: bytes, key: bytes, type_: str = "CONTENT"):
        self.kid = kid
        self.key = key
        self.type = type_

    @property
    def kid_hex(self) -> str:
        return self.kid.hex() if isinstance(self.kid, bytes) else str(self.kid)

    @property
    def key_hex(self) -> str:
        return self.key.hex() if isinstance(self.key, bytes) else str(self.key)


class CDM:
    """
    Widevine CDM stub.

    For production use, replace this with pywidevine or VT's CDM implementation.
    This stub provides the interface expected by dl.py.
    """

    def __init__(self, device=None):
        self.device = device
        self._sessions = {}
        self._counter = 0

    def open(self) -> str:
        """Open a CDM session."""
        self._counter += 1
        session_id = f"session_{self._counter}"
        self._sessions[session_id] = {"keys": [], "certificate": None}
        return session_id

    def close(self, session_id: str):
        """Close a CDM session."""
        self._sessions.pop(session_id, None)

    def set_service_certificate(self, session_id: str, certificate: bytes):
        """Set the service certificate."""
        if session_id in self._sessions:
            self._sessions[session_id]["certificate"] = certificate

    def get_license_challenge(self, session_id: str, pssh: PSSH) -> bytes:
        """
        Generate a license challenge.

        NOTE: This is a stub. For real Widevine challenges, use pywidevine:
            pip install pywidevine
            from pywidevine.cdm import Cdm
            from pywidevine.device import Device
            from pywidevine.pssh import PSSH
        """
        log.warning(
            "Using stub CDM — install pywidevine for real Widevine support. "
            "Remote CDM APIs are recommended instead."
        )
        # Return a minimal challenge that remote APIs can process
        return pssh.init_data or b""

    def parse_license(self, session_id: str, license_data: bytes):
        """Parse license response to extract keys."""
        log.warning("Stub CDM cannot parse licenses — use pywidevine or remote CDM API")

    def get_keys(self, session_id: str) -> list[Key]:
        """Get extracted keys from a session."""
        if session_id in self._sessions:
            return self._sessions[session_id].get("keys", [])
        return []
