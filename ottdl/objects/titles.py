"""
Title and Titles classes for OTT-DL.
Adapted from vinetrimmer's objects/titles.py.
"""

import re
import unicodedata
from enum import Enum
from typing import Optional

from unidecode import unidecode

# VT-style codec maps
AUDIO_CODEC_MAP = {
    # EAC3 / Dolby Digital Plus
    "ec-3": "EAC3",
    "ec3": "EAC3",
    "eac3": "EAC3",
    "eac-3": "EAC3",
    "E-AC-3": "EAC3",
    "E-AC3": "EAC3",
    # DD / AC3
    "ac-3": "DD",
    "ac3": "DD",
    "AC-3": "DD",
    # AAC variants
    "mp4a": "AAC",
    "aac": "AAC",
    "AAC": "AAC",
    "mp4a.40.2": "AAC",
    "mp4a.40.5": "AAC",
    # Dolby Atmos (on top of EAC3)
    "ec-3.9.2.1": "EAC3",
    "ec-3.9.2.2": "EAC3",
}

def _map_codec(raw: str) -> str:
    """Map a raw MPD codec string to a human-readable label."""
    if not raw:
        return "AAC"
    # Exact match first
    if raw in AUDIO_CODEC_MAP:
        return AUDIO_CODEC_MAP[raw]
    # Prefix match (handles ec-3.9.2.2 etc)
    raw_lower = raw.lower()
    if raw_lower.startswith("ec-3") or raw_lower.startswith("eac"):
        return "EAC3"
    if raw_lower.startswith("ac-3") or raw_lower.startswith("ac3"):
        return "DD"
    if raw_lower.startswith("mp4a") or raw_lower.startswith("aac"):
        return "AAC"
    return raw.upper()



class Title:
    """Represents a single content title (movie or TV episode)."""

    class Types(Enum):
        MOVIE = 1
        TV = 2

    def __init__(
        self,
        id_: str,
        type_: "Title.Types",
        name: Optional[str] = None,
        year: Optional[int] = None,
        season: Optional[int] = None,
        episode: Optional[int] = None,
        episode_name: Optional[str] = None,
        original_lang: Optional[str] = None,
        source: Optional[str] = None,
        service_data: Optional[dict] = None,
        filename: Optional[str] = None,
    ):
        self.id = id_
        self.type = type_
        self.name = name or ""
        self.year = year
        self.season = season
        self.episode = episode
        self.episode_name = episode_name
        self.original_lang = original_lang
        self.source = source or ""
        self.service_data = service_data or {}

        if filename:
            self.filename = filename
        else:
            self.filename = self.parse_filename()

    def parse_filename(self, media_info: Optional[dict] = None) -> str:
        """Generate a clean filename for this title."""
        name = self.normalize_filename(self.name)

        if self.type == Title.Types.MOVIE:
            parts = [name]
            if self.year:
                parts.append(str(self.year))
            return ".".join(parts)
        else:
            # TV format: Show.Name.S01E01.Episode.Name
            parts = [name]
            if self.season is not None and self.episode is not None:
                parts.append(f"S{self.season:02d}E{self.episode:02d}")
            if self.episode_name:
                parts.append(self.normalize_filename(self.episode_name))
            return ".".join(parts)

    def parse_audio_filename(
        self,
        track=None,
        codec: Optional[str] = None,
        channels: Optional[str] = None,
        bitrate: Optional[int] = None,
        language: Optional[str] = None,
    ) -> str:
        """
        Generate an audio-only filename using VT's --aud naming convention.

        Format: {title} S01E01 Org {source} Untouched {codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}

        Args:
            track: AudioTrack object (optional, used to auto-detect codec/channels/etc.)
            codec: Audio codec string (e.g. "DD+", "DD", "AAC", "HE-AAC")
            channels: Channel layout string (e.g. "5.1", "2.0")
            bitrate: Bitrate in kbps (e.g. 640, 128)
            language: Language name (e.g. "Hindi", "English")
        """
        from ottdl.config import config

        # Auto-detect from track if not provided
        if track and not all([codec, channels, bitrate, language]):
            if not codec:
                raw_codec = getattr(track, "codec", "") or ""
                # Netflix HE-AAC special case
                if self.source == "NF" and "heaac" in raw_codec.lower():
                    codec = "HE-AAC"
                else:
                    codec = _map_codec(raw_codec)
                    # Also check format_name from track extra
                    if not codec and hasattr(track, "extra"):
                        fmt = (track.extra or {}).get("format", "")
                        codec = _map_codec(fmt)
            if not channels:
                ch_int = getattr(track, "channels", None)
                if ch_int:
                    channels = {1: "1.0", 2: "2.0", 6: "5.1", 8: "7.1"}.get(int(ch_int), f"{ch_int}ch")
                else:
                    # Try to compute from channel_layout
                    layout = getattr(track, "channel_layout", None)
                    if layout and isinstance(layout, str):
                        channels = f"{float(sum({'LFE': 0.1}.get(x, 1) for x in layout.split())):.1f}"
                    else:
                        channels = "2.0"
            if not bitrate:
                br = getattr(track, "bitrate", None) or getattr(track, "bitrate_kbps", None)
                if br:
                    bitrate = int(br) if int(br) < 10000 else int(br) // 1000
                else:
                    bitrate = 0
            if not language:
                language = getattr(track, "language_name", None)
                if not language:
                    lang_code = getattr(track, "language", None) or getattr(track, "language_code", None) or "und"
                    language = str(lang_code)

        # Defaults
        codec = codec or "AAC"
        channels = channels or "2.0"
        bitrate = bitrate or 0
        language = language or "Unknown"

        tag = getattr(config, "tag", "VOiD")

        # Choose template from config
        templates = getattr(config, "output_template", {})
        if isinstance(templates, dict):
            if self.type == Title.Types.MOVIE:
                template = templates.get(
                    "audio_movies",
                    "{title} ({year}) Org {source} Untouched {audio_codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}"
                )
            else:
                template = templates.get(
                    "audio_series",
                    "{title} S{season}E{episode} Org {source} Untouched {audio_codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}"
                )
        else:
            # Fallback hardcoded format
            if self.type == Title.Types.MOVIE:
                template = "{title} ({year}) Org {source} Untouched {audio_codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}"
            else:
                template = "{title} S{season}E{episode} Org {source} Untouched {audio_codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}"

        filename = template.format(
            title=self.name,
            year=self.year or "",
            season=f"{self.season:02d}" if self.season is not None else "00",
            episode=f"{self.episode:02d}" if self.episode is not None else "00",
            source=self.source,
            audio_codec=codec,
            channels=channels,
            bitrate=bitrate,
            language=language,
            tag=tag,
        )

        return self.sanitize_filename(filename)

    def parse_audio_folder(
        self,
        track=None,
        codec: Optional[str] = None,
        channels: Optional[str] = None,
        bitrate: Optional[int] = None,
        language: Optional[str] = None,
    ) -> str:
        """
        Generate audio folder name (VT --aud style, no episode number).

        Format: {title} ({year}) S{season} Org {source} Untouched {codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}
        """
        from ottdl.config import config

        # Reuse the same detection logic
        if track and not all([codec, channels, bitrate, language]):
            if not codec:
                raw_codec = getattr(track, "codec", "") or ""
                if self.source == "NF" and "heaac" in raw_codec.lower():
                    codec = "HE-AAC"
                else:
                    codec = AUDIO_CODEC_MAP.get(raw_codec, raw_codec)
            if not channels:
                channels = getattr(track, "channels", None)
                if not channels:
                    layout = getattr(track, "channel_layout", None)
                    if layout and isinstance(layout, str):
                        channels = f"{float(sum({'LFE': 0.1}.get(x, 1) for x in layout.split())):.1f}"
                    else:
                        channels = "2.0"
            if not bitrate:
                br = getattr(track, "bitrate", None) or getattr(track, "bitrate_kbps", None)
                if br:
                    bitrate = int(br) if int(br) < 10000 else int(br) // 1000
                else:
                    bitrate = 0
            if not language:
                language = getattr(track, "language_name", None)
                if not language:
                    lang_code = getattr(track, "language", None) or getattr(track, "language_code", None) or "und"
                    language = str(lang_code)

        codec = codec or "AAC"
        channels = channels or "2.0"
        bitrate = bitrate or 0
        language = language or "Unknown"

        tag = getattr(config, "tag", "VOiD")

        templates = getattr(config, "output_template", {})
        if isinstance(templates, dict):
            template = templates.get(
                "audio_folder",
                "{title} ({year}) S{season} Org {source} Untouched {audio_codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}"
            )
        else:
            template = "{title} ({year}) S{season} Org {source} Untouched {audio_codec} {channels} {bitrate}Kbps {language} Audio ~ {tag}"

        folder_name = template.format(
            title=self.name,
            year=self.year or "",
            season=f"{self.season:02d}" if self.season is not None else "00",
            source=self.source,
            audio_codec=codec,
            channels=channels,
            bitrate=bitrate,
            language=language,
            tag=tag,
        )

        return self.sanitize_filename(folder_name)

    @staticmethod
    def sanitize_filename(filename: str) -> str:
        """Clean a filename for filesystem safety, preserving spaces (VT --aud style)."""
        filename = filename.replace("/", "-").replace("\\", "-")
        filename = filename.replace(":", "-").replace("*", "")
        filename = filename.replace("?", "").replace('"', "")
        filename = filename.replace("<", "").replace(">", "")
        filename = filename.replace("|", "")
        # Collapse multiple spaces
        filename = re.sub(r"  +", " ", filename)
        return filename.strip()

    @staticmethod
    def normalize_filename(filename: str) -> str:
        """Normalize a string for use as a filename."""
        if not filename:
            return ""
        # Transliterate unicode to ASCII
        filename = unidecode(filename)
        # Remove special characters, keep alphanumeric, spaces, dots, dashes
        filename = re.sub(r"[^\w\s.\-]", "", filename)
        # Replace spaces and multiple dots/dashes with single dot
        filename = re.sub(r"[\s]+", ".", filename)
        filename = re.sub(r"[.]+", ".", filename)
        filename = re.sub(r"[-]+", "-", filename)
        # Remove leading/trailing dots and dashes
        filename = filename.strip(".-")
        return filename

    def is_wanted(self, wanted: Optional[list] = None) -> bool:
        """Check if this title matches the wanted criteria."""
        if not wanted:
            return True
        # For movies, always wanted
        if self.type == Title.Types.MOVIE:
            return True
        # For TV, check season/episode
        for w in wanted:
            if isinstance(w, str):
                # Parse formats like "S01E01", "S01E01-E05", "S01"
                m = re.match(r"S(\d+)(?:E(\d+)(?:-E(\d+))?)?", w, re.IGNORECASE)
                if m:
                    s = int(m.group(1))
                    e_start = int(m.group(2)) if m.group(2) else None
                    e_end = int(m.group(3)) if m.group(3) else e_start
                    if self.season == s:
                        if e_start is None:
                            return True  # Whole season wanted
                        if e_start <= (self.episode or 0) <= (e_end or e_start):
                            return True
        return False

    def __repr__(self) -> str:
        if self.type == Title.Types.MOVIE:
            return f"Title(MOVIE, {self.name!r}, {self.year})"
        return f"Title(TV, {self.name!r}, S{self.season:02d}E{self.episode:02d})"


class Titles(list):
    """A list of Title objects with utility methods."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.title_name = None
        if self:
            self.title_name = self[0].name

    def print(self) -> str:
        """Return a formatted string of all titles."""
        lines = []
        for title in self:
            if title.type == Title.Types.MOVIE:
                lines.append(f"  📽️ {title.name} ({title.year or 'N/A'})")
            else:
                lines.append(
                    f"  📺 S{title.season:02d}E{title.episode:02d} - {title.episode_name or title.name}"
                )
        return "\n".join(lines)

    def order(self):
        """Sort titles: movies first, then by season/episode."""
        self.sort(key=lambda t: (
            t.type.value,
            t.season or 0,
            t.episode or 0,
        ))
        return self

    def with_wanted(self, wanted: Optional[list] = None):
        """Yield only wanted titles."""
        for title in self:
            if title.is_wanted(wanted):
                yield title
