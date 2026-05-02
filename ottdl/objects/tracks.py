"""
Track and AudioTrack classes for OTT-DL.
Adapted from vinetrimmer's objects/tracks.py — audio-focused subset.
"""

import logging
import os
import re
import subprocess
from enum import Enum
from pathlib import Path
from typing import Optional, Union
from collections import defaultdict

from langcodes import Language

log = logging.getLogger("Tracks")

CODEC_MAP = {
    # Audio
    "aac": "AAC",
    "mp4a": "AAC",
    "mp4a.40.2": "AAC",
    "mp4a.40.5": "AAC",
    "ac-3": "DD",
    "ac3": "DD",
    "ec-3": "EAC3",
    "ec3": "EAC3",
    "eac-3": "EAC3",
    "eac3": "EAC3",
    "eac": "EAC3",
    "atmos": "EAC3",
    "ogg": "OGG",
    "vorbis": "OGG",
    "opus": "OPUS",
    "flac": "FLAC",
    "dts": "DTS",
}

EXTENSION_MAP = {
    "AAC": "m4a",
    "DD": "ac3",
    "EAC3": "eac3",
    "OGG": "ogg",
    "OPUS": "opus",
    "FLAC": "flac",
    "DTS": "dts",
}


class Track:
    """Base track class."""

    class Descriptor(Enum):
        URL = 1
        M3U = 2
        MPD = 3
        ISM = 4

    def __init__(
        self,
        id_: str,
        source: str,
        url: str,
        codec: Optional[str] = None,
        language: Optional[str] = None,
        descriptor: "Track.Descriptor" = None,
        needs_proxy: bool = False,
        encrypted: bool = False,
        pssh: Optional[str] = None,
        pr_pssh: Optional[str] = None,
        kid: Optional[str] = None,
        key: Optional[str] = None,
        extra: Optional[dict] = None,
    ):
        self.id = id_
        self.source = source
        self.url = url
        self.codec = self._normalize_codec(codec) if codec else None
        self.language = Language.get(language) if language else Language.get("und")
        self.descriptor = descriptor or Track.Descriptor.URL
        self.needs_proxy = needs_proxy
        self.encrypted = encrypted
        self.pssh = pssh
        self.pr_pssh = pr_pssh
        self.kid = kid
        self.key = key
        self.extra = extra or {}
        self.path: Optional[Path] = None

    @staticmethod
    def _normalize_codec(codec: str) -> str:
        """Normalize codec string to standard name."""
        codec_lower = codec.lower().strip()
        return CODEC_MAP.get(codec_lower, codec.upper())

    def get_extension(self) -> str:
        """Get file extension for this track's codec."""
        return EXTENSION_MAP.get(self.codec, "m4a")

    def __repr__(self) -> str:
        return f"Track({self.id}, {self.codec}, {self.language})"

    def __eq__(self, other):
        return isinstance(other, Track) and self.id == other.id


class AudioTrack(Track):
    """Audio track with bitrate and channel information."""

    def __init__(
        self,
        *args,
        bitrate: int = 0,
        channels: Optional[int] = None,
        descriptive: bool = False,
        atmos: bool = False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.bitrate = bitrate  # in bps
        self.channels = channels
        self.descriptive = descriptive
        self.atmos = atmos

    @property
    def bitrate_kbps(self) -> int:
        """Bitrate in kbps."""
        return (self.bitrate or 0) // 1000

    @property
    def language_code(self) -> str:
        """Short language code (e.g., 'hi', 'en')."""
        return str(self.language)

    @property
    def language_name(self) -> str:
        """Human-readable language name."""
        try:
            name = self.language.display_name()
            return name if name != "Unknown language" else self.language_code
        except Exception:
            return self.language_code

    @property
    def channels_label(self) -> str:
        """Human-readable channel layout label (e.g., '2.0', '5.1', '7.1')."""
        if self.channels is None:
            return ""  # Don't show if unknown
        
        ch = self.channels
        if ch == 1:
            return "1.0"
        elif ch == 2:
            return "2.0"
        elif ch == 6:
            return "5.1"
        elif ch == 8:
            return "7.1"
        else:
            return f"{ch}.0"

    def __str__(self) -> str:
        parts = [self.codec or "AUDIO"]
        if self.channels_label:
            parts.append(self.channels_label)
        if self.bitrate:
            parts.append(f"{self.bitrate_kbps}kbps")
        parts.append(self.language_name)
        if self.descriptive:
            parts.append("AD")
        return " | ".join(parts)

    def __repr__(self) -> str:
        return f"AudioTrack({self.language_code}, {self.bitrate_kbps}kbps, {self.codec})"


def _lang_matches(track_lang_code: str, filter_codes: list[str]) -> bool:
    """Check if a track's language code matches any of the filter codes.
    Supports both exact (hi-IN) and prefix (hi) matching so the user can
    select 'hi' and still get tracks tagged 'hi-IN'.
    """
    for code in filter_codes:
        code_lc = code.lower()
        track_lc = track_lang_code.lower()
        if track_lc == code_lc:
            return True
        # prefix match: "hi" should match "hi-in", "hi-latn", etc.
        if track_lc.startswith(code_lc + "-") or code_lc.startswith(track_lc + "-"):
            return True
    return False


class Tracks(list):
    """Collection of Track objects with audio-specific utility methods."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    @property
    def audio(self) -> list[AudioTrack]:
        """Get all audio tracks."""
        return [t for t in self if isinstance(t, AudioTrack)]

    def add(self, tracks, warn_only: bool = False):
        """Add tracks, optionally skipping duplicates."""
        if not isinstance(tracks, (list, tuple)):
            tracks = [tracks]
        for track in tracks:
            if track not in self:
                self.append(track)
            elif not warn_only:
                log.warning(f"Duplicate track skipped: {track}")

    def get_unique_languages(self) -> list[dict]:
        """Get unique audio languages with their display names.
        Returns list of dicts: [{"code": "hi", "name": "Hindi"}, ...]
        Uses short codes (hi, not hi-IN) so bot buttons work with _lang_matches.
        """
        seen = {}
        for track in self.audio:
            full_code = track.language_code  # e.g. "hi-IN"
            short_code = full_code.split("-")[0].split("_")[0]  # "hi"
            if short_code not in seen:
                seen[short_code] = {
                    "code": short_code,
                    "name": track.language_name,
                }
        return list(seen.values())


    def get_unique_bitrates(self, languages: Optional[list[str]] = None) -> list[int]:
        """Get unique bitrates (in kbps) across selected languages, sorted.
        Deduplicates across languages — if Hindi has 384k and English has 384k,
        only one 384 is returned.
        Matches both exact codes (hi-IN) and short codes (hi).
        """
        bitrates = set()
        for track in self.audio:
            if languages and not _lang_matches(track.language_code, languages):
                continue
            if track.bitrate_kbps > 0:
                bitrates.add(track.bitrate_kbps)
        return sorted(bitrates)

    def select_audio(
        self,
        languages: list[str],
        bitrate_kbps: int
    ) -> list[AudioTrack]:
        """Select audio tracks matching given languages and bitrate.
        For each language, picks the track closest to the requested bitrate.
        Matches both exact codes (hi-IN) and short codes (hi).
        """
        selected = []
        for lang in languages:
            lang_tracks = [
                t for t in self.audio
                if _lang_matches(t.language_code, [lang]) and not t.descriptive
            ]
            if not lang_tracks:
                continue

            # Find closest bitrate match
            best = min(lang_tracks, key=lambda t: abs(t.bitrate_kbps - bitrate_kbps))
            selected.append(best)

        return selected

    def __repr__(self) -> str:
        audio_count = len(self.audio)
        return f"Tracks(audio={audio_count})"
