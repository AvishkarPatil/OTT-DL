"""
Base service class for OTT-DL.
All streaming service implementations inherit from this.
Adapted from vinetrimmer's BaseService and unshacklee's Service.
"""

import logging
import re
import os
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from typing import Optional, Union

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ottdl.config import config, directories
from ottdl.objects.titles import Titles
from ottdl.objects.tracks import Tracks
from ottdl.objects.credential import Credential
from ottdl.utils.collections import as_list


class BaseService:
    """
    Base class for all streaming service implementations.

    Subclasses must define:
        ALIASES: list[str] — service aliases (e.g., ["AMZN", "amazon", "prime"])
        TITLE_RE: str or list[str] — regex pattern(s) to match content URLs

    Subclasses should define:
        COOKIE_NAME: str — folder name inside cookies/ (e.g., "Amazon", "Netflix")
            If not set, falls back to service_tag (e.g., "AMZN")

    Subclasses must implement:
        get_titles() -> Titles
        get_tracks(title) -> Tracks
        certificate() -> bytes (optional)
        license(challenge, title, track) -> bytes
    """

    ALIASES: list[str] = []
    TITLE_RE: Union[str, list[str]] = []
    COOKIE_NAME: str = ""  # Override in subclass (e.g., "Amazon")

    def __init__(self, service_tag: str, title_id: str, profile: str = "default"):
        self.service_tag = service_tag
        self.title_id = title_id
        self.profile = profile
        self.log = logging.getLogger(self.service_tag)

        # Load service-specific config.yaml
        self.config = config.load_service_config(self.service_tag)

        # Load credentials
        cred_str = config.credentials.get(self.service_tag, "")
        self.credential = Credential.from_string(cred_str)

        # DRM system preference
        self.drm_system = config.get_drm_system(self.service_tag)

        # Session
        self.session = self.get_session()

        # Load cookies if available
        self._load_cookies()

    def get_session(self) -> requests.Session:
        """Create a requests session with retries and default headers."""
        session = requests.Session()

        # Retry strategy
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

        # Default headers
        session.headers.update(config.headers)

        # Proxy
        proxy = config.get_proxy(self.service_tag)
        if proxy:
            session.proxies.update({"http": proxy, "https": proxy})
            self.log.info(f"Using proxy for {self.service_tag}")

        return session

    def _load_cookies(self):
        """
        Load cookies using vinetrimmer's folder structure:
            cookies/<ServiceName>/<profile>.txt

        Examples:
            cookies/Amazon/default.txt
            cookies/Netflix/default.txt
            cookies/Hotstar/premium.txt

        COOKIE_NAME determines the folder name. Falls back to service_tag.
        Profile defaults to "default" — supports multiple accounts per service.
        """
        cookie_name = self.COOKIE_NAME or self.service_tag

        # Primary: cookies/<ServiceName>/<profile>.txt  (VT pattern)
        cookie_paths = [
            directories.cookies / cookie_name / f"{self.profile}.txt",
        ]

        # Fallback: also try the tag-based folder
        if cookie_name != self.service_tag:
            cookie_paths.append(
                directories.cookies / self.service_tag / f"{self.profile}.txt"
            )

        for cookie_path in cookie_paths:
            if cookie_path.exists():
                try:
                    jar = MozillaCookieJar(str(cookie_path))
                    jar.load(ignore_discard=True, ignore_expires=True)
                    self.session.cookies.update(jar)
                    self.log.info(f"Loaded cookies from {cookie_path.parent.name}/{cookie_path.name}")
                    return
                except Exception as e:
                    self.log.warning(f"Failed to load cookies from {cookie_path}: {e}")

        self.log.debug(
            f"No cookies found for {cookie_name}/{self.profile}.txt"
        )

    def get_cache_path(self, filename: str) -> Path:
        """Get a cache file path for this service."""
        cache_dir = directories.cache / self.service_tag
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / filename

    # --- Methods to implement in subclasses ---

    def get_titles(self) -> Titles:
        """Retrieve titles (movie/episodes) for the content ID."""
        raise NotImplementedError

    def get_tracks(self, title) -> Tracks:
        """Retrieve audio tracks for a given title."""
        raise NotImplementedError

    def get_chapters(self, title) -> list:
        """Retrieve chapters for a title. Optional."""
        return []

    def certificate(self, **kwargs) -> Optional[bytes]:
        """Get the Widevine service certificate. Optional."""
        return None

    def get_widevine_service_certificate(self, **kwargs) -> Optional[Union[str, bytes]]:
        """Get Widevine service certificate (unshacklee-style method name)."""
        return self.certificate(**kwargs)

    def license(self, challenge: bytes, title=None, track=None, **kwargs) -> Optional[bytes]:
        """Get license response for decryption (vinetrimmer-style)."""
        raise NotImplementedError

    def get_widevine_license(self, challenge: bytes, **kwargs) -> Optional[bytes]:
        """Get Widevine license (unshacklee-style method name)."""
        return self.license(challenge, **kwargs)

    def get_playready_license(self, challenge: bytes, **kwargs) -> Optional[bytes]:
        """Get PlayReady license. Override in services that support PlayReady."""
        return None

    def configure(self):
        """Service-specific initialization. Called after construction."""
        pass

    # --- URL Matching ---

    @classmethod
    def match_url(cls, url: str) -> Optional[dict]:
        """Match a URL against this service's TITLE_RE patterns.
        Returns match groups dict if matched, None otherwise.
        """
        for pattern in as_list(cls.TITLE_RE):
            m = re.search(pattern, url)
            if m:
                return m.groupdict()
        return None
