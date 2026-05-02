"""
/start and /help command handlers.
"""

from pyrogram import Client
from pyrogram.types import Message


WELCOME_TEXT = """
🎵 **OTT-DL Bot**

Download audio tracks from streaming services.

**Commands:**
• `/dl <url>` — Download audio from a streaming URL
• `/settings` — Configure upload destination

**Supported Services:**
• 🟠 Amazon Prime Video
• 🔴 Netflix
• 🟢 Hotstar / JioCinema
• ⚫ Apple TV+

**How it works:**
1️⃣ Send `/dl <url>` with a content URL
2️⃣ Select audio languages using inline buttons
3️⃣ Choose audio bitrate/quality
4️⃣ Bot downloads, decrypts, and uploads the audio

_Send /help for more details._
"""

HELP_TEXT = """
📖 **OTT-DL Help**

**Download Command:**
`/dl <url>` — Start an audio download

**URL Examples:**
• `https://www.amazon.com/dp/B0ABC123XY`
• `https://www.netflix.com/title/80100172`
• `https://www.hotstar.com/1260123456`
• `https://tv.apple.com/us/movie/name/umc.cmc.abc123`

**Download Flow:**
1. Bot detects the service from the URL
2. Fetches available audio tracks
3. Shows language selection (tap to toggle ✅)
4. Shows bitrate selection
5. Downloads, decrypts, and uploads

**Settings:**
`/settings` — Choose upload destination
• **Telegram** — Upload directly as audio file
• **Google Drive** — Upload via rclone

**Notes:**
• Previously downloaded files are cached — instant re-delivery
• Files are tagged with title metadata
• Log channel receives copies of all uploads
"""


async def handle_start(client: Client, message: Message):
    """Handle /start command."""
    await message.reply_text(WELCOME_TEXT, quote=True)


async def handle_help(client: Client, message: Message):
    """Handle /help command."""
    await message.reply_text(HELP_TEXT, quote=True)
