"""
Bot utility functions — keyboard builders, progress tracker, formatting.
"""

import time
import logging
from collections import defaultdict
from typing import Optional

from pyrogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    Message,
)

log = logging.getLogger("Bot.Utils")


def _codec_display(codec: str) -> str:
    """Short codec display: DDP, DD, AAC."""
    c = (codec or "").upper()
    if c in ("EAC3", "EC-3", "EAC-3"):
        return "DDP"
    if c in ("AC3", "AC-3", "DD"):
        return "DD"
    if c in ("AAC", "MP4A"):
        return "AAC"
    return c or "AAC"


def build_track_selection_keyboard(
    tracks: list,
    selected_ids: set,
    page: int = 0,
) -> InlineKeyboardMarkup:
    """
    Build the VT-style track selection keyboard with pagination (5 languages per page).
    """
    # Group tracks by language name
    by_lang: dict[str, list] = defaultdict(list)
    for t in tracks:
        try:
            lang_name = t.language.display_name()
            if not lang_name or lang_name == "Unknown language":
                lang_name = str(t.language)
        except Exception:
            lang_name = str(t.language) or "Unknown"
        by_lang[lang_name].append(t)

    sorted_langs = sorted(by_lang.keys())
    total_langs = len(sorted_langs)
    
    # Pagination
    PER_PAGE = 5
    total_pages = max(1, (total_langs + PER_PAGE - 1) // PER_PAGE)
    
    # Ensure page is within bounds
    page = max(0, min(page, total_pages - 1))
    
    start_idx = page * PER_PAGE
    end_idx = start_idx + PER_PAGE
    langs_to_display = sorted_langs[start_idx:end_idx]

    buttons = []

    for lang_name in langs_to_display:
        lang_tracks = sorted(
            by_lang[lang_name],
            key=lambda t: (t.bitrate or 0),
            reverse=True,
        )

        buttons.append([
            InlineKeyboardButton(
                f"🔊 {lang_name} 🔊",
                callback_data="noop",
            )
        ])

        row = []
        for t in lang_tracks:
            br = round((t.bitrate or 0) / 1000)
            codec = _codec_display(t.codec or "")
            label_text = f"{br} kB/s | {codec}"
            icon = "✅" if t.id in selected_ids else "❌"
            label = f"{icon} {label_text}"

            row.append(
                InlineKeyboardButton(label, callback_data=f"track_{t.id}_{page}")
            )
            if len(row) == 2:
                buttons.append(row)
                row = []

        if row:
            row.append(InlineKeyboardButton("-", callback_data="noop"))
            buttons.append(row)

    # Pagination Navigation Buttons
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("◄", callback_data=f"page_{page-1}"))
        else:
            nav_row.append(InlineKeyboardButton(" ", callback_data="noop"))
            
        nav_row.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
        
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton("►", callback_data=f"page_{page+1}"))
        else:
            nav_row.append(InlineKeyboardButton(" ", callback_data="noop"))
            
        buttons.append(nav_row)

    # Download button
    n = len(selected_ids)
    buttons.append([
        InlineKeyboardButton(
            f"▶️ Download ({n} selected)",
            callback_data="confirm_dl",
        )
    ])

    return InlineKeyboardMarkup(buttons)


def auto_select_tracks(tracks: list) -> set:
    """
    Auto-select the highest-bitrate track per language (VT default behaviour).
    Returns a set of track IDs.
    """
    by_lang: dict[str, list] = defaultdict(list)
    for t in tracks:
        try:
            lang_name = t.language.display_name()
            if not lang_name or lang_name == "Unknown language":
                lang_name = str(t.language)
        except Exception:
            lang_name = str(t.language) or "Unknown"
        by_lang[lang_name].append(t)

    selected: set = set()
    for lang_tracks in by_lang.values():
        best = max(lang_tracks, key=lambda t: (t.bitrate or 0))
        selected.add(best.id)
    return selected


class ProgressTracker:
    """
    Manages status message updates with rate limiting.
    Avoids Telegram API flood by limiting edit frequency.
    """

    def __init__(self, message: Message, min_interval: float = 3.0):
        self.message = message
        self.min_interval = min_interval
        self._last_update = 0.0
        self._last_text = ""

    async def update(self, text: str, force: bool = False):
        """Update the status message if enough time has passed."""
        now = time.time()
        if not force and (now - self._last_update) < self.min_interval:
            return
        if text == self._last_text:
            return

        try:
            await self.message.edit_text(text)
            self._last_update = now
            self._last_text = text
        except Exception as e:
            log.debug(f"Message edit skipped: {e}")


def format_file_size(size_bytes: int) -> str:
    """Format bytes to human-readable size."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 ** 2:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 ** 3:
        return f"{size_bytes / (1024 ** 2):.1f} MB"
    else:
        return f"{size_bytes / (1024 ** 3):.2f} GB"


def format_duration(seconds: int) -> str:
    """Format seconds to MM:SS."""
    m, s = divmod(seconds, 60)
    return f"{m:02d}:{s:02d}"
