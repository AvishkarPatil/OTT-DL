"""
/settings command handler.
"""

import logging
from pyrogram import Client
from pyrogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

log = logging.getLogger("Settings")


async def handle_settings(client: Client, message: Message):
    """Handle /settings command."""
    user_id = message.from_user.id

    # Get current setting
    current = await client.db.get_user_setting(user_id)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{'✅' if current == 'telegram' else '☐'} Telegram",
                callback_data="setting_upload_telegram",
            ),
            InlineKeyboardButton(
                f"{'✅' if current == 'gdrive' else '☐'} Google Drive",
                callback_data="setting_upload_gdrive",
            ),
        ],
    ])

    await message.reply_text(
        f"⚙️ **Settings**\n\n"
        f"📤 Upload destination: **{current.title()}**\n\n"
        f"Tap to change:",
        reply_markup=keyboard,
        quote=True,
    )
