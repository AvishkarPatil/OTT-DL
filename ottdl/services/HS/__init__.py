"""
Hotstar (JioCinema / Disney+ Hotstar) service for OTT-DL.
Adapted from vinetrimmer's hotstar.py and unshacklee's HS/__init__.py.
"""

import base64
import hashlib
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Optional, Union

import requests
from langcodes import Language

from ottdl.services.base import BaseService
from ottdl.objects.titles import Title, Titles
from ottdl.objects.tracks import AudioTrack, Track, Tracks

log = logging.getLogger("HS")


class HS(BaseService):
    """
    Hotstar / JioCinema service.
    Authorization: Cookies / Token
    """

    ALIASES = ["HS", "hotstar", "jiocinema"]
    TITLE_RE = [
        r"^(?:https?://(?:www\.)?hotstar\.com(?:/\w+)?/(?:\w+-)?)?(?P<id>\d{10})",
        r"^(?:https?://(?:www\.)?jiocinema\.com/[^/]+/[^/]+/)(?P<id>[a-f0-9]+)",
    ]
    COOKIE_NAME = "Hotstar"

    def __init__(self, service_tag: str, title_id: str, **kwargs):
        super().__init__(service_tag, title_id)
        self.device = self.config.get("device", {})
        self.api_headers = self.config.get("headers", {})
        self.token = None

    def configure(self):
        """Initialize auth token and headers."""
        # Apply service-specific headers
        self.session.headers.update(self.api_headers)

        # Generate device ID if not set
        if not self.device.get("device_id") or self.device["device_id"] == "device_id_placeholder":
            self.device["device_id"] = str(uuid.uuid4())

        # Try to refresh token or use existing cookies
        self._authenticate()

    def _authenticate(self):
        """Authenticate with Hotstar API."""
        # First try cookies
        auth_cookie = None
        for cookie in self.session.cookies:
            if cookie.name in ("hotstarauth", "userUP"):
                auth_cookie = cookie.value
                break

        if auth_cookie:
            self.token = auth_cookie
            self.session.headers["hotstarauth"] = self.token
            self.log.info("Using cookie-based authentication")
        else:
            self.log.warning("No auth token found — some content may not be accessible")

    def get_titles(self) -> Titles:
        """Retrieve title information from Hotstar."""
        self.configure()

        endpoint = self.config.get("endpoints", {}).get("content", "")
        url = endpoint.format(content_id=self.title_id) if "{content_id}" in endpoint else endpoint

        try:
            res = self.session.get(
                url=self.config.get("endpoints", {}).get("tv_title", ""),
                params={
                    "contentId": self.title_id,
                    "responseType": "JEEPNEY",
                    "tas": 30,
                },
                headers={"Accept": "application/json"},
            )

            if not res.ok:
                raise RuntimeError(f"Hotstar API error: {res.status_code}")

            data = res.json()
            items = data.get("body", {}).get("results", {}).get("trays", {}).get("items", [])

            if not items:
                # Try direct content endpoint
                items = [data.get("body", {}).get("results", {}).get("item", {})]

            titles = []
            for item in items:
                if not item:
                    continue

                content_type = item.get("assetType", item.get("contentType", "")).upper()
                is_movie = content_type in ("MOVIE", "FILM", "SHORT_FILM")

                if is_movie:
                    titles.append(
                        Title(
                            id_=str(item.get("contentId", self.title_id)),
                            type_=Title.Types.MOVIE,
                            name=item.get("title", item.get("showName", "Unknown")),
                            year=item.get("year"),
                            source="HS",
                            service_data=item,
                        )
                    )
                else:
                    # Episode
                    titles.append(
                        Title(
                            id_=str(item.get("contentId", self.title_id)),
                            type_=Title.Types.TV,
                            name=item.get("showName", item.get("title", "Unknown")),
                            season=item.get("seasonNo", 1),
                            episode=item.get("episodeNo", 1),
                            episode_name=item.get("title", ""),
                            source="HS",
                            service_data=item,
                        )
                    )

            return Titles(titles) if titles else Titles([
                Title(id_=self.title_id, type_=Title.Types.MOVIE, name="Unknown Hotstar Title", source="HS")
            ])

        except Exception as e:
            self.log.error(f"Failed to get titles: {e}", exc_info=True)
            return Titles([
                Title(id_=self.title_id, type_=Title.Types.MOVIE, name="Unknown Hotstar Title", source="HS")
            ])

    def get_tracks(self, title: Title) -> Tracks:
        """Get audio tracks from Hotstar manifest."""
        tracks = Tracks()

        try:
            manifest_url = self.config.get("endpoints", {}).get("manifest", "")
            manifest_url = manifest_url.format(content_id=title.id)

            res = self.session.get(
                url=manifest_url,
                params={
                    "desired-config": "audio_channel:stereo|container:fmp4br|dynamic_range:sdr|encryption:widevine|ladder:phone|package:dash|resolution:fhd|subs-tag:HotstarVIP|video_codec:h265",
                    "os-name": "Windows",
                    "os-version": "10",
                },
                headers={"Accept": "application/json"},
            )

            if not res.ok:
                self.log.error(f"Manifest request failed: {res.status_code}")
                return tracks

            data = res.json()
            playback_sets = data.get("data", {}).get("playBackSets", [])

            for pb_set in playback_sets:
                mpd_url = pb_set.get("playbackUrl", "")
                if not mpd_url or ".mpd" not in mpd_url:
                    continue

                # Parse the MPD
                mpd_tracks = self._parse_mpd(mpd_url)
                tracks.add(mpd_tracks.audio, warn_only=True)

                if tracks.audio:
                    break  # Got tracks from first valid MPD

        except Exception as e:
            self.log.error(f"Failed to get tracks: {e}", exc_info=True)

        return tracks

    def _parse_mpd(self, mpd_url: str) -> Tracks:
        """Parse audio tracks from an MPD manifest."""
        tracks = Tracks()

        try:
            res = self.session.get(mpd_url)
            if not res.ok:
                return tracks

            from xml.etree import ElementTree as ET
            root = ET.fromstring(res.text)

            ns = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}
            for period in root.findall(".//mpd:Period", ns):
                for adapt_set in period.findall("mpd:AdaptationSet", ns):
                    content_type = adapt_set.get("contentType", "").lower()
                    mime_type = adapt_set.get("mimeType", "").lower()

                    if content_type != "audio" and "audio" not in mime_type:
                        continue

                    lang = adapt_set.get("lang", "und")

                    for rep in adapt_set.findall("mpd:Representation", ns):
                        codec = rep.get("codecs", adapt_set.get("codecs", ""))
                        bitrate = int(rep.get("bandwidth", 0))
                        rep_id = rep.get("id", f"{lang}_{bitrate}")

                        channels = None
                        ch_elem = rep.find("mpd:AudioChannelConfiguration", ns) or \
                                  adapt_set.find("mpd:AudioChannelConfiguration", ns)
                        if ch_elem is not None:
                            try:
                                channels = int(ch_elem.get("value", "2"))
                            except ValueError:
                                channels = 2

                        encrypted = any(
                            "edef8ba9" in cp.get("schemeIdUri", "").lower()
                            for cp in adapt_set.findall("mpd:ContentProtection", ns)
                        )

                        pssh = None
                        for cp in adapt_set.findall("mpd:ContentProtection", ns):
                            if "edef8ba9" in cp.get("schemeIdUri", "").lower():
                                pssh_elem = cp.find("{urn:mpeg:cenc:2013}pssh")
                                if pssh_elem is not None and pssh_elem.text:
                                    pssh = pssh_elem.text.strip()

                        track = AudioTrack(
                            id_=rep_id,
                            source="HS",
                            url=mpd_url,
                            codec=codec,
                            language=lang,
                            descriptor=Track.Descriptor.MPD,
                            encrypted=encrypted,
                            pssh=pssh,
                            bitrate=bitrate,
                            channels=channels,
                            extra={"mpd_url": mpd_url},
                        )
                        tracks.append(track)

        except Exception as e:
            self.log.error(f"Failed to parse MPD: {e}")

        return tracks

    def certificate(self, **kwargs) -> Optional[bytes]:
        return None  # Hotstar uses default Widevine certificate

    def license(self, challenge: bytes, title=None, track=None, **kwargs) -> Optional[bytes]:
        """Get Widevine license from Hotstar."""
        try:
            license_url = f"https://api.hotstar.com/play/v1/playback/license/content/{title.id if title else self.title_id}"

            res = self.session.post(
                url=license_url,
                data=challenge,
                headers={
                    "Content-Type": "application/octet-stream",
                },
            )

            if res.ok:
                return res.content
            else:
                self.log.error(f"License request failed: {res.status_code}")
        except Exception as e:
            self.log.error(f"License request failed: {e}")

        return None
