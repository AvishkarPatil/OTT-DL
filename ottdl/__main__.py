"""Entry point for OTT-DL bot."""

import asyncio
import logging
import sys
from pathlib import Path

from ottdl.config import config, directories
from ottdl.bot import create_bot
from ottdl.database import Database


# Ensure logs directory exists before setting up FileHandler
directories.logs.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(directories.logs / "ottdl.log", encoding="utf-8"),
    ],
)

# Suppress Pyrogram's noisy connection info
logging.getLogger("pyrogram").setLevel(logging.WARNING)

log = logging.getLogger("OTT-DL")


async def start():
    """Initialize database and start bot."""
    log.info("Starting OTT-DL Bot v1.0.0")

    # Initialize database
    db = Database(directories.data / "ottdl.db")
    await db.init()
    log.info("Database initialized")

    # Create and start bot
    bot = create_bot(config, db)

    log.info("Bot starting...")
    await bot.start()
    log.info("Bot started successfully! Waiting for messages...")
    await asyncio.Event().wait()


def main():
    """Main entry point."""
    # Ensure required directories exist
    for d in [
        directories.downloads,
        directories.temp,
        directories.cache,
        directories.cookies,
        directories.devices,
        directories.logs,
        directories.data,
    ]:
        d.mkdir(parents=True, exist_ok=True)

    try:
        asyncio.run(start())
    except KeyboardInterrupt:
        log.info("Bot stopped by user")
    except Exception as e:
        log.critical(f"Bot crashed: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
