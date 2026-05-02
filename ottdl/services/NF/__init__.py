"""
Netflix service for OTT-DL.
Adapted from vinetrimmer's netflix.py.
Uses MSL protocol for manifest and license requests.
"""

import base64
import hashlib
import json
import logging
import os
import random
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

log = logging.getLogger("NF")


class NF(BaseService):
    """
    Netflix service.
    Authorization: Cookies
    """

    ALIASES = ["NF", "netflix"]
    TITLE_RE = [
        r"^(?:https?://(?:www\.)?netflix\.com/(?:\w+/)?title/)(?P<id>\d+)",
        r"^(?P<id>\d{7,})",
    ]
    COOKIE_NAME = "Netflix"

    def __init__(self, service_tag: str, title_id: str, **kwargs):
        super().__init__(service_tag, title_id)
        self.esn = None
        self.build_id = None
        self.auth_data = {}
        self.profiles = self.config.get("profiles", {})

    def configure(self):
        """Initialize Netflix authentication and MSL."""
        # Generate ESN
        device_id = str(uuid.uuid4()).replace("-", "").upper()[:30]
        esn_template = self.config.get("esn_map", {}).get("default", "NFCDIE-03-{device_id}")
        self.esn = esn_template.format(device_id=device_id)
        self.log.info(f"Using ESN: {self.esn[:15]}...")

    def get_titles(self) -> Titles:
        """Retrieve title info from Netflix API."""
        self.configure()

        # Use the Shakti API to get metadata
        try:
            res = self.session.get(
                url=self.config.get("endpoints", {}).get("metadata", ""),
                params={
                    "drmSystem": "widevine",
                    "isWatchlistEnabled": "false",
                    "isShortformEnabled": "false",
                    "isVolatileBillboardsEnabled": "false",
                    "falcor_server": "0.1.0",
                    "withSize": "true",
                    "materialize": "true",
                },
                headers={
                    "Accept": "application/json",
                    "x-netflix.client.request.name": "ui/fulldmcOff",
                },
            )

            if not res.ok:
                raise RuntimeError(f"Netflix API error: {res.status_code}")

            data = res.json()

            # Try to extract title metadata
            # Netflix API structure varies; try common paths
            video_data = data.get("value", {}).get("videos", {}).get(self.title_id, {})

            if not video_data:
                # Fallback: try as path query
                self.log.warning("Direct API call didn't return data, trying alternative...")
                return self._get_titles_fallback()

            title_name = video_data.get("title", {}).get("value", "Unknown")
            title_type = video_data.get("summary", {}).get("value", {}).get("type", "movie")

            if title_type in ("movie", "film"):
                year = video_data.get("releaseYear", {}).get("value")
                return Titles([
                    Title(
                        id_=self.title_id,
                        type_=Title.Types.MOVIE,
                        name=title_name,
                        year=year,
                        source="NF",
                        service_data=video_data,
                    )
                ])
            else:
                return self._get_episodes(video_data, title_name)

        except Exception as e:
            self.log.error(f"Failed to get titles: {e}")
            return self._get_titles_fallback()

    def _get_titles_fallback(self) -> Titles:
        """Fallback title retrieval using basic Netflix page scraping."""
        try:
            res = self.session.get(
                f"https://www.netflix.com/title/{self.title_id}",
                headers={"Accept-Language": "en-US"},
            )
            if res.ok:
                # Extract title from page
                title_match = re.search(r'"name":"([^"]+)"', res.text)
                type_match = re.search(r'"@type":"([^"]+)"', res.text)

                title_name = title_match.group(1) if title_match else "Unknown"
                content_type = type_match.group(1) if type_match else "Movie"

                if content_type.lower() in ("movie",):
                    year_match = re.search(r'"dateCreated":"(\d{4})', res.text)
                    year = int(year_match.group(1)) if year_match else None

                    return Titles([
                        Title(
                            id_=self.title_id,
                            type_=Title.Types.MOVIE,
                            name=title_name,
                            year=year,
                            source="NF",
                        )
                    ])
                else:
                    # For series, return basic title
                    return Titles([
                        Title(
                            id_=self.title_id,
                            type_=Title.Types.TV,
                            name=title_name,
                            season=1,
                            episode=1,
                            source="NF",
                        )
                    ])
        except Exception as e:
            self.log.error(f"Fallback title retrieval failed: {e}")

        return Titles([
            Title(
                id_=self.title_id,
                type_=Title.Types.MOVIE,
                name="Unknown Netflix Title",
                source="NF",
            )
        ])

    def _get_episodes(self, video_data: dict, show_name: str) -> Titles:
        """Extract episodes from video data."""
        episodes = []
        seasons = video_data.get("seasonList", {}).get("value", [])

        for season_data in seasons:
            season_num = season_data.get("seq", 0)
            episode_list = season_data.get("episodes", {}).get("value", [])

            for ep_data in episode_list:
                episodes.append(
                    Title(
                        id_=str(ep_data.get("episodeId", "")),
                        type_=Title.Types.TV,
                        name=show_name,
                        season=season_num,
                        episode=ep_data.get("seq", 0),
                        episode_name=ep_data.get("title", {}).get("value", ""),
                        source="NF",
                        service_data=ep_data,
                    )
                )

        return Titles(episodes) if episodes else Titles([
            Title(id_=self.title_id, type_=Title.Types.TV, name=show_name, season=1, episode=1, source="NF")
        ])

    def get_tracks(self, title: Title) -> Tracks:
        """Get audio tracks from Netflix manifest."""
        tracks = Tracks()

        try:
            # Request manifest using MSL
            manifest = self._get_manifest(title)
            if not manifest:
                return tracks

            # Parse audio tracks from manifest
            audio_tracks = manifest.get("audio_tracks", [])

            for audio in audio_tracks:
                lang = audio.get("language", "und")
                track_type = audio.get("type", "")

                for stream in audio.get("streams", []):
                    bitrate = stream.get("bitrate", 0) * 1000  # Netflix uses kbps
                    content_profile = stream.get("content_profile", "")
                    download_url = stream.get("downloadable_url", stream.get("url", ""))

                    # Determine codec
                    codec = "AAC"
                    if "ddplus" in content_profile or "dd-plus" in content_profile:
                        codec = "EAC3"
                    elif "dd-" in content_profile:
                        codec = "DD"

                    # Channels
                    channels = stream.get("channels", 2)

                    is_atmos = "atmos" in content_profile.lower()
                    is_descriptive = "assistive" in track_type.lower()

                    track = AudioTrack(
                        id_=stream.get("downloadable_id", f"{lang}_{bitrate}"),
                        source="NF",
                        url=download_url,
                        codec=codec,
                        language=lang,
                        descriptor=Track.Descriptor.URL,
                        encrypted=True,
                        pssh=stream.get("pssh", ""),
                        bitrate=bitrate,
                        channels=channels,
                        descriptive=is_descriptive,
                        atmos=is_atmos,
                        extra={"content_profile": content_profile},
                    )
                    tracks.append(track)

        except Exception as e:
            self.log.error(f"Failed to get tracks: {e}", exc_info=True)

        return tracks

    def _get_manifest(self, title: Title) -> Optional[dict]:
        """Request manifest via MSL protocol."""
        # Build manifest request
        audio_profiles = self.profiles.get("audio", [
            "heaac-2-dash", "heaac-2hq-dash",
            "ddplus-2.0-dash", "ddplus-5.1-dash", "ddplus-5.1hq-dash",
        ])

        manifest_request = {
            "version": 2,
            "url": "/manifest",
            "id": int(time.time() * 10000),
            "esn": self.esn,
            "languages": ["en-US"],
            "uiVersion": "shakti-v4bf615c3",
            "clientVersion": "6.0036.727.011",
            "params": {
                "type": "standard",
                "viewableId": int(title.id),
                "profiles": audio_profiles,
                "flavor": "STANDARD",
                "drmType": "widevine",
                "drmVersion": 25,
                "usePsshBox": True,
                "isBranching": False,
                "useHttpsStreams": True,
                "supportsUnequalizedDownloadables": True,
                "imageSubtitleHeight": 1080,
                "uiVersion": "shakti-v4bf615c3",
                "clientVersion": "6.0036.727.011",
                "supportsPreReleasePin": True,
                "supportsWatermark": True,
                "showAllSubDubTracks": True,
                "titleSpecificData": {str(title.id): {"unletterboxed": True}},
                "videoOutputInfo": [
                    {"type": "DigitalVideoOutputDescriptor", "outputType": "unknown",
                     "supportedHdcpVersions": ["1.4", "2.2"], "isHdcpEngaged": True}
                ],
                "preferAssistiveAudio": False,
                "isNonMember": False,
            },
        }

        try:
            res = self.session.post(
                url=self.config.get("endpoints", {}).get("manifest", ""),
                json=manifest_request,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            if res.ok:
                data = res.json()
                return data.get("result", {}).get("viewables", [{}])[0] if "result" in data else data
        except Exception as e:
            self.log.error(f"Manifest request failed: {e}")

        return None

    def certificate(self, **kwargs) -> Optional[bytes]:
        cert = self.config.get("certificate", "")
        if cert:
            return base64.b64decode(cert) if isinstance(cert, str) else cert
        return None

    def license(self, challenge: bytes, title=None, track=None, **kwargs) -> Optional[bytes]:
        """Get Widevine license from Netflix."""
        license_request = {
            "version": 2,
            "url": "/license",
            "id": int(time.time() * 10000),
            "esn": self.esn,
            "languages": ["en-US"],
            "params": [{
                "sessionId": str(uuid.uuid4()),
                "clientTime": int(time.time()),
                "challengeBase64": base64.b64encode(challenge).decode("utf-8"),
                "xid": str(int(title.id) if title else "0"),
            }],
        }

        try:
            res = self.session.post(
                url=self.config.get("endpoints", {}).get("license", ""),
                json=license_request,
                headers={"Content-Type": "application/json"},
            )
            if res.ok:
                data = res.json()
                lic_b64 = data.get("result", [{}])[0].get("licenseResponseBase64", "")
                if lic_b64:
                    return base64.b64decode(lic_b64)
        except Exception as e:
            self.log.error(f"License request failed: {e}")

        return None
