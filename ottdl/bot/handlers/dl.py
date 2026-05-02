"""
/dl command handler — fetches tracks with real-time status, shows VT-style track grid.
"""

import asyncio
import logging
import time

from pyrogram import Client
from pyrogram.types import Message

from ottdl.bot.utils import build_track_selection_keyboard, auto_select_tracks

log = logging.getLogger("DL.Handler")

# In-memory session store: user_id -> session data
_sessions: dict[int, dict] = {}


def get_session(user_id: int) -> dict:
    return _sessions.get(user_id, {})


def set_session(user_id: int, data: dict):
    _sessions[user_id] = data


def clear_session(user_id: int):
    _sessions.pop(user_id, None)


async def _edit(msg, text: str):
    """Edit msg text, ignoring not-modified errors."""
    try:
        await msg.edit_text(text)
    except Exception:
        pass


async def handle_dl(client: Client, message: Message):
    """Handle /dl <url> — show real-time step updates while fetching."""
    user_id = message.from_user.id

    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.reply_text(
            "❌ **Usage:** `/dl <url>`\n\nExample: `/dl https://www.primevideo.com/detail/...`",
            quote=True,
        )
        return

    url = args[1].strip()
    status_msg = await message.reply_text("🔍 **Detecting service...**", quote=True)

    try:
        from ottdl.services import detect_service
        result = detect_service(url)
        if not result:
            await _edit(status_msg, f"❌ Unsupported URL: `{url}`")
            return

        service_cls, service_tag, content_id = result
        await _edit(status_msg, f"✅ **{service_tag}** detected\n\n⏳ **Fetching title details...**")

        # Init service
        service = service_cls(service_tag, content_id)

        # Get titles
        await _edit(status_msg, f"📋 **Getting titles...**")
        titles = service.get_titles()
        if not titles:
            await _edit(status_msg, "❌ No titles found.")
            return

        title = titles[0]

        if title.type == title.Types.MOVIE:
            title_text = f"🎬 **{title.name}** ({title.year or 'N/A'})"
        else:
            title_text = f"📺 **{title.name}** S{title.season:02d}E{title.episode:02d}"

        await _edit(status_msg,
            f"{title_text}\n\n"
            f"☁️ **Fetching tracks and metadata...**\n"
        )

        # Get tracks (3-manifest fetch happens inside get_tracks)
        tracks = None

        async def _tracks_with_progress():
            nonlocal tracks
            tracks = service.get_tracks(title)

        task = asyncio.create_task(_tracks_with_progress())

        # Wait for track fetching to complete
        while not task.done():
            await asyncio.sleep(1)

        await task  # propagate any exception

        if not tracks or not tracks.audio:
            await _edit(status_msg, "❌ No audio tracks found for this content.")
            return

        # Auto-select highest bitrate per language
        selected_ids = auto_select_tracks(tracks.audio)

        # Store session
        set_session(user_id, {
            "url": url,
            "service_tag": service_tag,
            "service": service,
            "title": title,
            "titles": titles,
            "tracks": tracks,
            "track_map": {t.id: t for t in tracks.audio},
            "selected_ids": selected_ids,
            "chat_id": message.chat.id,
            "status_msg_id": status_msg.id,
        })

        keyboard = build_track_selection_keyboard(tracks.audio, selected_ids)

        await status_msg.edit_text(
            f"{title_text}\n\n"
            f"🔊 **{len(tracks.audio)} audio track(s)** found\n\n"
            f"Format: `Bitrate | Codec`\n"
            f"First quality from all languages will be selected after 60 seconds of inactivity.",
            reply_markup=keyboard,
        )

    except ValueError as e:
        await _edit(status_msg, f"❌ {str(e)}")
        clear_session(user_id)
    except Exception as e:
        log.error(f"DL command error: {e}", exc_info=True)
        await _edit(status_msg, f"❌ **Error:** `{str(e)[:200]}`\n\n_Check logs for details._")
        clear_session(user_id)
