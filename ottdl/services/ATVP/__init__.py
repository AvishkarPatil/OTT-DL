"""
Apple TV+ service for OTT-DL.
Adapted from vinetrimmer's appletv.py.
"""

import base64
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Optional, Union

import requests
from langcodes import Language

from ottdl.services.base import BaseService
from ottdl.objects.titles import Title, Titles
from ottdl.objects.tracks import AudioTrack, Track, Tracks

log = logging.getLogger("ATVP")


class ATVP(BaseService):
    """
    Apple TV+ service.
    Authorization: Cookies
    """

    ALIASES = ["ATVP", "appletv", "apple", "atv"]
    TITLE_RE = [
        r"^(?:https?://tv\.apple\.com/(?P<region>\w+)/(?:movie|show|episode)/[^/]+/)(?P<id>umc\.cmc\.[a-z0-9]+)",
        r"^(?P<id>umc\.cmc\.[a-z0-9]+)",
    ]
    COOKIE_NAME = "appletv"

    UTS_BASE = "https://uts-api.itunes.apple.com/uts/v3"

    def __init__(self, service_tag: str, title_id: str, **kwargs):
        super().__init__(service_tag, title_id)
        self.storefront = self.config.get("default_storefront", "143441")
        self.language = self.config.get("default_language", "en-US")
        self.storefront_map = self.config.get("storefront_map", {})
        self.content_type = None

    def configure(self):
        """Configure Apple TV+ headers and storefront."""
        # Set media-user-token from cookies
        media_token = None
        for cookie in self.session.cookies:
            if cookie.name == "media-user-token":
                media_token = cookie.value
                break

        self.session.headers.update({
            "Authorization": f"Bearer {media_token}" if media_token else "",
            "media-user-token": media_token or "",
            "x-apple-music-user-token": media_token or "",
        })

    def get_titles(self) -> Titles:
        """Retrieve title information from Apple TV+."""
        self.configure()

        # Determine content type from URL or API
        content_data = self._get_content_info(self.title_id)
        if not content_data:
            return Titles([
                Title(id_=self.title_id, type_=Title.Types.MOVIE, name="Unknown Apple TV+ Title", source="ATVP")
            ])

        content_type = content_data.get("type", "Movie")

        if content_type.lower() in ("movie", "film"):
            title_info = content_data.get("attributes", {})
            return Titles([
                Title(
                    id_=self.title_id,
                    type_=Title.Types.MOVIE,
                    name=title_info.get("name", "Unknown"),
                    year=self._extract_year(title_info.get("releaseDate", "")),
                    source="ATVP",
                    service_data=content_data,
                )
            ])
        else:
            # TV Show — get episodes
            return self._get_episodes(content_data)

    def _get_content_info(self, content_id: str) -> Optional[dict]:
        """Get content info from UTS API."""
        # Try as movie first
        for content_type in ["movies", "shows"]:
            try:
                url = f"{self.UTS_BASE}/{content_type}/{content_id}"
                res = self.session.get(
                    url=url,
                    params={
                        "sf": self.storefront,
                        "locale": self.language,
                        "pfm": "web",
                        "callerPlatform": "web",
                    },
                )
                if res.ok:
                    data = res.json().get("data", {})
                    if data:
                        data["type"] = "Movie" if content_type == "movies" else "TVShow"
                        self.content_type = data["type"]
                        return data
            except Exception:
                continue

        return None

    def _get_episodes(self, show_data: dict) -> Titles:
        """Get all episodes for a TV show."""
        episodes = []
        show_name = show_data.get("attributes", {}).get("name", "Unknown")

        # Get seasons
        relationships = show_data.get("relationships", {})
        seasons_data = relationships.get("seasons", {}).get("data", [])

        for season_ref in seasons_data:
            season_id = season_ref.get("id", "")
            try:
                res = self.session.get(
                    url=f"{self.UTS_BASE}/shows/{self.title_id}/seasons/{season_id}/episodes",
                    params={
                        "sf": self.storefront,
                        "locale": self.language,
                        "pfm": "web",
                    },
                )
                if not res.ok:
                    continue

                data = res.json()
                for ep in data.get("data", []):
                    attrs = ep.get("attributes", {})
                    episodes.append(
                        Title(
                            id_=ep.get("id", ""),
                            type_=Title.Types.TV,
                            name=show_name,
                            season=attrs.get("seasonNumber", 1),
                            episode=attrs.get("episodeNumber", 1),
                            episode_name=attrs.get("name", ""),
                            source="ATVP",
                            service_data=ep,
                        )
                    )
            except Exception as e:
                self.log.warning(f"Failed to get season {season_id}: {e}")

        return Titles(episodes) if episodes else Titles([
            Title(id_=self.title_id, type_=Title.Types.TV, name=show_name, season=1, episode=1, source="ATVP")
        ])

    def get_tracks(self, title: Title) -> Tracks:
        """Get audio tracks from Apple TV+ HLS manifest."""
        tracks = Tracks()

        try:
            # Get the playback info
            playback = self._get_playback_info(title)
            if not playback:
                return tracks

            # Get HLS master playlist URL
            hls_url = playback.get("hlsUrl", "")
            if not hls_url:
                self.log.error("No HLS URL in playback info")
                return tracks

            # Parse HLS for audio tracks
            tracks = self._parse_hls_audio(hls_url)

        except Exception as e:
            self.log.error(f"Failed to get tracks: {e}", exc_info=True)

        return tracks

    def _get_playback_info(self, title: Title) -> Optional[dict]:
        """Get playback streaming info."""
        try:
            res = self.session.get(
                url=f"https://play-edge.itunes.apple.com/WebObjects/MZPlayLocal.woa/hls/subscription/{title.id}",
                params={
                    "sf": self.storefront,
                    "locale": self.language,
                },
            )
            if res.ok:
                return res.json()
        except Exception as e:
            self.log.warning(f"Playback info request failed: {e}")

        return None

    def _parse_hls_audio(self, master_url: str) -> Tracks:
        """Parse HLS master playlist for audio tracks."""
        tracks = Tracks()

        try:
            import m3u8
            master = m3u8.load(master_url, headers=dict(self.session.headers))

            for media in master.media:
                if media.type != "AUDIO":
                    continue

                lang = media.language or "und"
                name = media.name or ""
                group_id = media.group_id or ""

                # Get bitrate from stream info or default
                bitrate = 0

                # Determine codec
                codec = "AAC"
                if "ac-3" in (media.codecs or "").lower():
                    codec = "DD"
                elif "ec-3" in (media.codecs or "").lower():
                    codec = "EAC3"

                channels = None
                if media.channels:
                    try:
                        channels = int(media.channels.split("/")[0])
                    except ValueError:
                        pass

                is_atmos = "atmos" in name.lower() or "JOC" in (media.characteristics or "")
                is_descriptive = "public.accessibility" in (media.characteristics or "")

                track = AudioTrack(
                    id_=f"{lang}_{group_id}",
                    source="ATVP",
                    url=media.uri or master_url,
                    codec=codec,
                    language=lang,
                    descriptor=Track.Descriptor.M3U,
                    encrypted=True,
                    bitrate=bitrate,
                    channels=channels,
                    descriptive=is_descriptive,
                    atmos=is_atmos,
                    extra={"hls_master": master_url, "group_id": group_id},
                )
                tracks.append(track)

        except Exception as e:
            self.log.error(f"Failed to parse HLS: {e}")

        return tracks

    @staticmethod
    def _extract_year(date_str: str) -> Optional[int]:
        """Extract year from date string like '2023-11-10'."""
        m = re.match(r"(\d{4})", date_str or "")
        return int(m.group(1)) if m else None

    def certificate(self, **kwargs) -> Optional[bytes]:
        """Get FairPlay certificate."""
        return None

    def license(self, challenge: bytes, title=None, track=None, **kwargs) -> Optional[bytes]:
        """Get license for Apple TV+ content."""
        try:
            license_url = self.config.get("endpoints", {}).get("license", "")
            if not license_url:
                return None

            res = self.session.post(
                url=license_url,
                json={
                    "challenge": base64.b64encode(challenge).decode("utf-8"),
                    "key-system": "com.widevine.alpha",
                    "uri": f"data:text/plain;base64,{base64.b64encode(title.id.encode()).decode()}" if title else "",
                    "adamId": title.id if title else self.title_id,
                    "isLibrary": False,
                },
                headers={
                    "Content-Type": "application/json",
                },
            )

            if res.ok:
                data = res.json()
                lic = data.get("license", "")
                if lic:
                    return base64.b64decode(lic)
        except Exception as e:
            self.log.error(f"License request failed: {e}")

        return None
