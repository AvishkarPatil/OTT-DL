"""
Bitrate selection callback handler.
"""

import logging
from pyrogram import Client
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from ottdl.bot.handlers.dl import get_session, set_session

log = logging.getLogger("CB.Bitrate")


async def handle_bitrate_select(client: Client, callback_query: CallbackQuery):
    """Handle bitrate selection button press."""
    user_id = callback_query.from_user.id
    session = get_session(user_id)

    if not session:
        await callback_query.answer("❌ Session expired. Run /dl again.", show_alert=True)
        return

    data = callback_query.data  # e.g., "bitrate_384", "bitrate_640"
    bitrate = int(data.replace("bitrate_", ""))

    session["selected_bitrate"] = bitrate
    set_session(user_id, session)

    # Show confirmation
    title = session["title"]
    selected_langs = session["selected_languages"]
    lang_names = [
        l["name"] for l in session["languages"]
        if l["code"] in selected_langs
    ]

    if title.type == title.Types.MOVIE:
        title_text = f"🎬 {title.name} ({title.year or 'N/A'})"
    else:
        title_text = f"📺 {title.name} S{title.season:02d}E{title.episode:02d}"

    confirm_keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Download", callback_data="confirm_yes"),
            InlineKeyboardButton("❌ Cancel", callback_data="confirm_no"),
        ],
    ])

    await callback_query.message.edit_text(
        f"📋 **Download Summary**\n\n"
        f"📌 {title_text}\n"
        f"🔊 Languages: {', '.join(lang_names)}\n"
        f"🎚️ Bitrate: {bitrate}kbps\n"
        f"📤 Source: {session['service_tag']}\n\n"
        f"**Confirm download?**",
        reply_markup=confirm_keyboard,
    )
    await callback_query.answer()
