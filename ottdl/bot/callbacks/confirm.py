"""
Download + upload pipeline triggered by ▶️ Download button.
Shows real-time status with animated spinner during download and % during upload.
"""

import asyncio
import logging
import time

from pathlib import Path

from pyrogram import Client
from pyrogram.types import CallbackQuery

from ottdl.bot.handlers.dl import get_session, clear_session

log = logging.getLogger("CB.Confirm")

def _bar(pct: int, width: int = 10) -> str:
    filled = int(pct / 100 * width)
    return "■" * filled + "□" * (width - filled)


async def _safe_edit(msg, text: str, rl: list):
    """Edit message, rate-limited to 1 update/s. rl = [last_time, last_text]"""
    now = time.time()
    if now - rl[0] < 1.2:
        return
    if text == rl[1]:
        return
    try:
        await msg.edit_text(text)
        rl[0] = now
        rl[1] = text
    except Exception:
        pass


async def _force_edit(msg, text: str):
    """Edit message ignoring all errors."""
    try:
        await msg.edit_text(text)
    except Exception:
        pass


async def handle_confirm(client: Client, callback_query: CallbackQuery):
    """Routes confirm_dl / confirm_yes / confirm_no."""
    data = callback_query.data
    user_id = callback_query.from_user.id

    if data == "confirm_dl":
        session = get_session(user_id)
        if not session:
            await callback_query.answer("❌ Session expired. Run /dl again.", show_alert=True)
            return
        if not session.get("selected_ids"):
            await callback_query.answer("⚠️ Select at least one track!", show_alert=True)
            return
        await callback_query.answer("🚀 Starting download...")
        await handle_confirm_download(client, callback_query, session)
        return

    if data == "confirm_no":
        clear_session(user_id)
        await callback_query.message.edit_text("❌ **Download cancelled.**")
        await callback_query.answer()
        return

    if data == "confirm_yes":
        session = get_session(user_id)
        if not session:
            await callback_query.answer("❌ Session expired.", show_alert=True)
            return
        await callback_query.answer("🚀 Starting...")
        await handle_confirm_download(client, callback_query, session)


async def handle_confirm_download(client: Client, callback_query: CallbackQuery, session: dict):
    """Download each selected track, show animated progress, then upload."""
    user_id = callback_query.from_user.id
    msg = callback_query.message

    service = session["service"]
    title = session["title"]
    selected_ids: set = session.get("selected_ids", set())
    track_map: dict = session.get("track_map", {})
    chat_id = session["chat_id"]
    url = session["url"]
    service_tag = session["service_tag"]

    selected_tracks = [track_map[tid] for tid in selected_ids if tid in track_map]
    if not selected_tracks:
        await _force_edit(msg, "❌ No tracks selected.")
        clear_session(user_id)
        return

    selected_tracks.sort(key=lambda t: (str(t.language), -(t.bitrate or 0)))
    total = len(selected_tracks)
    db = client.db

    try:
        from ottdl.core.dl import _download_single_track
        from ottdl.core.uploader import (
            upload_to_telegram, forward_to_log_channel,
            _codec_label, _channels_label, _bitrate_kbps,
        )

        uploaded = 0
        for i, track in enumerate(selected_tracks):
            codec = _codec_label(track)
            channels = _channels_label(track)
            br = _bitrate_kbps(track)
            lang = track.language_name
            track_label = f"[{i+1}/{total}] {lang} | {codec} {channels} {br}kbps"
            
            if title.type == title.Types.MOVIE:
                title_name = f"{title.name} ({title.year or 'N/A'})"
            else:
                title_name = f"{title.name} S{title.season:02d}E{title.episode:02d}"

            header = f"🎬 **{title_name}**\n\n{track_label}\n\n"

            current_step = [""]

            # We use a rate-limited edit directly since N_m3u8DL-RE outputs very fast
            dl_rl = [0.0, ""]
            async def dl_progress(text: str):
                current_step[0] = text
                await _safe_edit(msg, header + text, dl_rl)

            try:
                # The first immediate render
                await _force_edit(msg, header + (f"⬇️ **Downloading...**\n\n"
                                                 f"┣ `[□□□□□□□□□□]` **0%**\n"
                                                 f"┣ **Speed : 0.0MBps**\n"
                                                 f"┗ **0.0 MB / 0.0 MB**"))
                
                file_path = await _download_single_track(
                    service=service,
                    title=title,
                    track=track,
                    progress_callback=dl_progress,
                )
            except Exception as e:
                log.error(f"Download error for {track}: {e}", exc_info=True)
                await _force_edit(msg, header + f"❌ Download failed: `{str(e)[:120]}`")
                continue

            if not file_path or not file_path.exists() or file_path.stat().st_size == 0:
                await _force_edit(msg, header + "❌ Download produced empty file.")
                continue

            size_mb = file_path.stat().st_size / 1024 / 1024

            # Show last step that the download reported
            last = current_step[0] or f"✅ Downloaded ({size_mb:.1f} MB)"
            await _force_edit(msg, header + last)

            await asyncio.sleep(0.5)

            # ── Upload with % progress ───────────────────────────────────
            await _force_edit(msg, header + (f"📤 **Uploading...**\n\n"
                                             f"┣ `[□□□□□□□□□□]` **0%**\n"
                                             f"┗ **0.0 MB / 0.0 MB**"))

            ul_rl = [0.0, ""]

            async def ul_progress(text: str):
                await _safe_edit(msg, header + text, ul_rl)

            try:
                upload_result = await upload_to_telegram(
                    client=client,
                    chat_id=chat_id,
                    file_path=file_path,
                    title=title,
                    track=track,
                    progress_callback=ul_progress,
                )
            except Exception as e:
                log.error(f"Upload error for {track}: {e}", exc_info=True)
                await _force_edit(msg, header + f"❌ Upload failed:\n`{str(e)[:120]}`")
                continue

            # ── Log + DB ─────────────────────────────────────────────────
            try:
                sent_msg = await client.get_messages(chat_id, upload_result["message_id"])
                log_msg_id = await forward_to_log_channel(client, sent_msg, title, track)
            except Exception:
                log_msg_id = None

            try:
                await db.save_download(
                    service=service_tag,
                    content_url=url,
                    title_name=title.name,
                    language=track.language_code,
                    bitrate=br,
                    codec=track.codec,
                    season=title.season,
                    episode=title.episode,
                    file_id=upload_result.get("file_id"),
                    message_id=log_msg_id or upload_result["message_id"],
                    file_size=upload_result.get("file_size"),
                )
            except Exception as e:
                log.warning(f"DB save failed: {e}")

            uploaded += 1
            await _force_edit(msg, header + f"✅ **Uploaded** ({size_mb:.1f} MB)")

            # Clean up the file 10 seconds after upload finishes
            async def delayed_delete(p: Path):
                await asyncio.sleep(10)
                try:
                    if p.exists():
                        p.unlink()
                        log.info(f"Deleted downloaded file: {p.name}")
                except Exception as e:
                    log.warning(f"Failed to delete {p.name}: {e}")
            
            asyncio.create_task(delayed_delete(file_path))

        # ── Final ────────────────────────────────────────────────────────
        await _force_edit(msg,
            f"✅ **Done!** {uploaded}/{total} file(s) uploaded.\n"
            f"📁 **{title.name}**"
        )

    except Exception as e:
        log.error(f"Pipeline error: {e}", exc_info=True)
        await _force_edit(msg, f"❌ **Error:** `{str(e)[:200]}`")
    finally:
        clear_session(user_id)
