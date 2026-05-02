"""Credential class for service authentication."""

from typing import Optional


class Credential:
    """Simple credential holder."""

    def __init__(self, username: str, password: str):
        self.username = username
        self.password = password

    @classmethod
    def from_string(cls, cred_string: str) -> Optional["Credential"]:
        """Parse 'username:password' format."""
        if not cred_string or ":" not in cred_string:
            return None
        parts = cred_string.split(":", 1)
        return cls(username=parts[0], password=parts[1])

    def __repr__(self) -> str:
        return f"Credential(username={self.username!r})"

    def __bool__(self) -> bool:
        return bool(self.username and self.password)
