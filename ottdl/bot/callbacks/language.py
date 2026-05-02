"""
Track toggle callback handler — handles track_* and confirm_dl buttons.
"""

import logging
from pyrogram import Client
from pyrogram.types import CallbackQuery

from ottdl.bot.handlers.dl import get_session, set_session, clear_session
from ottdl.bot.utils import build_track_selection_keyboard

log = logging.getLogger("CB.Language")


async def handle_language_toggle(client: Client, callback_query: CallbackQuery):
    """Handle track toggle (track_<id>) and confirm_dl button presses."""
    user_id = callback_query.from_user.id
    session = get_session(user_id)

    if not session:
        await callback_query.answer("❌ Session expired. Run /dl again.", show_alert=True)
        return

    data = callback_query.data

    # ── No-op buttons (language headers, empty cells) ────────────────────
    if data == "noop":
        await callback_query.answer()
        return

    # ── Confirm / Download ────────────────────────────────────────────────
    if data == "confirm_dl":
        selected_ids = session.get("selected_ids", set())
        if not selected_ids:
            await callback_query.answer("⚠️ Select at least one track!", show_alert=True)
            return

        # Kick off download via confirm handler
        await callback_query.answer("🚀 Starting download...")
        from ottdl.bot.callbacks.confirm import handle_confirm_download
        await handle_confirm_download(client, callback_query, session)
        return

    # ── Pagination toggle: page_<num> ─────────────────────────────────────
    if data.startswith("page_"):
        page_num = int(data[len("page_"):])
        track_map = session.get("track_map", {})
        selected_ids = session.get("selected_ids", set())
        
        tracks = list(track_map.values())
        
        # Sort tracks consistently so pagination stays aligned across requests
        def sort_key(t):
            try:
                lname = t.language.display_name() or "Unknown"
            except:
                lname = str(t.language) or "Unknown"
            return (lname, getattr(t, 'bitrate', 0), getattr(t, 'codec', ''))
            
        tracks.sort(key=sort_key, reverse=True)
        
        keyboard = build_track_selection_keyboard(tracks, selected_ids, page=page_num)

        try:
            await callback_query.message.edit_reply_markup(reply_markup=keyboard)
        except Exception:
            pass
        await callback_query.answer()
        return

    # ── Track toggle: track_<id>_<page> ───────────────────────────────────
    if data.startswith("track_"):
        # Format: track_{id}_{page}
        # The track_id itself might contain underscores or hyphens.
        # We know the last part is the page number.
        parts = data.split("_")
        try:
            page_num = int(parts[-1])
            track_id = "_".join(parts[1:-1])
        except ValueError:
            # Fallback for old format or missing page
            page_num = 0
            track_id = data[len("track_"):]
        
        track_map = session.get("track_map", {})

        if track_id not in track_map:
            await callback_query.answer("⚠️ Track not found.", show_alert=True)
            return

        selected_ids: set = session.get("selected_ids", set())

        if track_id in selected_ids:
            selected_ids.discard(track_id)
        else:
            selected_ids.add(track_id)

        session["selected_ids"] = selected_ids
        set_session(user_id, session)

        tracks = list(track_map.values())
        
        # Sort tracks consistently so pagination stays aligned across requests
        def sort_key(t):
            try:
                lname = t.language.display_name() or "Unknown"
            except:
                lname = str(t.language) or "Unknown"
            return (lname, getattr(t, 'bitrate', 0), getattr(t, 'codec', ''))
            
        tracks.sort(key=sort_key, reverse=True)
        
        keyboard = build_track_selection_keyboard(tracks, selected_ids, page=page_num)

        try:
            await callback_query.message.edit_reply_markup(reply_markup=keyboard)
        except Exception:
            pass
        await callback_query.answer()
        return

    await callback_query.answer()
