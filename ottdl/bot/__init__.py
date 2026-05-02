"""
Telegram bot client for OTT-DL.
Uses PyroTGFork for fast uploads.
"""

import logging
from pyrogram import Client, filters
from pyrogram.handlers import MessageHandler, CallbackQueryHandler

from ottdl.config import Config
from ottdl.database import Database

log = logging.getLogger("Bot")


def create_bot(config: Config, db: Database) -> Client:
    """Create and configure the PyroTGFork bot client."""
    bot = Client(
        name="ottdl_bot",
        api_id=config.api_id,
        api_hash=config.api_hash,
        bot_token=config.bot_token,
        workdir=".",
    )

    # Store config and db on bot instance for access in handlers
    bot.config = config
    bot.db = db

    # Register handlers
    _register_handlers(bot, config, db)

    log.info("Bot client configured")
    return bot


def _register_handlers(bot: Client, config: Config, db: Database):
    """Register all message and callback handlers."""
    from ottdl.bot.handlers.start import handle_start, handle_help
    from ottdl.bot.handlers.dl import handle_dl
    from ottdl.bot.handlers.settings import handle_settings
    from ottdl.bot.callbacks.language import handle_language_toggle
    from ottdl.bot.callbacks.confirm import handle_confirm

    # Owner filter
    owner_ids = config.owner_ids
    if owner_ids:
        owner_filter = filters.user(owner_ids)
    else:
        owner_filter = filters.all  # No restriction if no owners set

    # --- Message Handlers ---
    bot.add_handler(MessageHandler(
        handle_start,
        filters.command("start") & filters.private & owner_filter,
    ))

    bot.add_handler(MessageHandler(
        handle_help,
        filters.command("help") & filters.private & owner_filter,
    ))

    bot.add_handler(MessageHandler(
        handle_dl,
        filters.command("dl") & filters.private & owner_filter,
    ))

    bot.add_handler(MessageHandler(
        handle_settings,
        filters.command("settings") & filters.private & owner_filter,
    ))

    # --- Callback Handlers ---

    # Track toggle buttons (✅/❌ per track), language header noop, pagination, and download confirm
    bot.add_handler(CallbackQueryHandler(
        handle_language_toggle,
        filters.regex(r"^(track_|noop$|page_|confirm_dl)"),
    ))

    # Download confirmation (▶️ Download button = confirm_dl, or legacy confirm_yes/no)
    bot.add_handler(CallbackQueryHandler(
        handle_confirm,
        filters.regex(r"^confirm_"),
    ))

    # Settings callback
    bot.add_handler(CallbackQueryHandler(
        lambda client, cb: _handle_settings_callback(client, cb, db),
        filters.regex(r"^setting_"),
    ))


async def _handle_settings_callback(client, callback_query, db: Database):
    """Handle settings inline button callbacks."""
    data = callback_query.data
    user_id = callback_query.from_user.id

    if data.startswith("setting_upload_"):
        choice = data.replace("setting_upload_", "")
        await db.set_user_setting(user_id, choice)
        await callback_query.answer(f"✅ Upload set to: {choice}")
        await callback_query.message.edit_text(
            f"⚙️ **Settings**\n\n"
            f"📤 Upload to: **{choice.title()}**\n\n"
            f"_Use /settings to change._",
        )
