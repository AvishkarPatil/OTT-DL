"""
SQLite database for caching downloads and user settings.
"""

import aiosqlite
import logging
from pathlib import Path
from typing import Optional
from datetime import datetime

log = logging.getLogger("Database")

SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service     TEXT NOT NULL,
    content_url TEXT NOT NULL,
    title_name  TEXT,
    season      INTEGER,
    episode     INTEGER,
    language    TEXT NOT NULL,
    bitrate     INTEGER NOT NULL,
    codec       TEXT,
    file_id     TEXT,
    message_id  INTEGER,
    gdrive_link TEXT,
    file_size   INTEGER,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id     INTEGER PRIMARY KEY,
    upload_to   TEXT DEFAULT 'telegram',
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_downloads_lookup
    ON downloads(service, content_url, language, bitrate);

CREATE INDEX IF NOT EXISTS idx_downloads_title
    ON downloads(title_name, season, episode, language, bitrate);
"""


class Database:
    """Async SQLite database wrapper."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._db: Optional[aiosqlite.Connection] = None

    async def init(self):
        """Initialize database and create tables."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(str(self.db_path))
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(SCHEMA)
        await self._db.commit()
        log.info(f"Database ready: {self.db_path}")

    async def close(self):
        """Close database connection."""
        if self._db:
            await self._db.close()

    # --- Downloads ---

    async def find_cached(
        self,
        service: str,
        content_url: str,
        language: str,
        bitrate: int
    ) -> Optional[dict]:
        """Find a cached download matching service, URL, language, and bitrate.
        Returns dict with file_id/gdrive_link if found, None otherwise.
        """
        async with self._db.execute(
            """
            SELECT file_id, gdrive_link, message_id, file_size, title_name
            FROM downloads
            WHERE service = ? AND content_url = ? AND language = ? AND bitrate = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (service, content_url, language, bitrate),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "file_id": row["file_id"],
                    "gdrive_link": row["gdrive_link"],
                    "message_id": row["message_id"],
                    "file_size": row["file_size"],
                    "title_name": row["title_name"],
                }
        return None

    async def find_cached_by_title(
        self,
        title_name: str,
        season: Optional[int],
        episode: Optional[int],
        language: str,
        bitrate: int
    ) -> Optional[dict]:
        """Find cached download by title metadata."""
        if season is not None and episode is not None:
            query = """
                SELECT file_id, gdrive_link, message_id, file_size
                FROM downloads
                WHERE title_name = ? AND season = ? AND episode = ?
                    AND language = ? AND bitrate = ?
                ORDER BY created_at DESC LIMIT 1
            """
            params = (title_name, season, episode, language, bitrate)
        else:
            query = """
                SELECT file_id, gdrive_link, message_id, file_size
                FROM downloads
                WHERE title_name = ? AND season IS NULL AND episode IS NULL
                    AND language = ? AND bitrate = ?
                ORDER BY created_at DESC LIMIT 1
            """
            params = (title_name, language, bitrate)

        async with self._db.execute(query, params) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "file_id": row["file_id"],
                    "gdrive_link": row["gdrive_link"],
                    "message_id": row["message_id"],
                    "file_size": row["file_size"],
                }
        return None

    async def save_download(
        self,
        service: str,
        content_url: str,
        title_name: str,
        language: str,
        bitrate: int,
        codec: Optional[str] = None,
        season: Optional[int] = None,
        episode: Optional[int] = None,
        file_id: Optional[str] = None,
        message_id: Optional[int] = None,
        gdrive_link: Optional[str] = None,
        file_size: Optional[int] = None,
    ) -> int:
        """Save a completed download to the database. Returns row ID."""
        async with self._db.execute(
            """
            INSERT INTO downloads
                (service, content_url, title_name, season, episode,
                 language, bitrate, codec, file_id, message_id, gdrive_link, file_size)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (service, content_url, title_name, season, episode,
             language, bitrate, codec, file_id, message_id, gdrive_link, file_size),
        ) as cursor:
            await self._db.commit()
            return cursor.lastrowid

    # --- User Settings ---

    async def get_user_setting(self, user_id: int) -> str:
        """Get user's upload preference. Returns 'telegram' or 'gdrive'."""
        async with self._db.execute(
            "SELECT upload_to FROM user_settings WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return row["upload_to"] if row else "telegram"

    async def set_user_setting(self, user_id: int, upload_to: str):
        """Set user's upload preference."""
        await self._db.execute(
            """
            INSERT INTO user_settings (user_id, upload_to, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                upload_to = excluded.upload_to,
                updated_at = excluded.updated_at
            """,
            (user_id, upload_to, datetime.utcnow().isoformat()),
        )
        await self._db.commit()
