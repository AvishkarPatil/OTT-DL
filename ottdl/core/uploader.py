"""
Upload module for OTT-DL — Telegram upload as Document for fastest upload.
"""

import logging
import math
from pathlib import Path
from typing import Optional, Callable

from ottdl.config import config
from ottdl.config import directories
from ottdl.objects.titles import Title
from ottdl.objects.tracks import AudioTrack

log = logging.getLogger("Uploader")


def _codec_label(track: AudioTrack) -> str:
    """Human-readable codec label (VT naming)."""
    codec = (track.codec or "").upper()
    if codec in ("EAC3", "EC-3", "EAC-3"):
        return "DDP"  # Dolby Digital Plus
    if codec in ("AC3", "AC-3", "DD"):
        return "DD"   # Dolby Digital
    if codec in ("AAC", "MP4A"):
        return "AAC"
    return codec or "AAC"


def _channels_label(track: AudioTrack) -> str:
    """Human-readable channel layout."""
    ch = track.channels
    if ch == 6:
        return "5.1"
    if ch == 8:
        return "7.1"
    if ch == 2:
        return "2.0"
    if ch == 1:
        return "1.0"
    return f"{ch}ch" if ch else "2.0"


def _bitrate_kbps(track: AudioTrack) -> int:
    if track.bitrate:
        return round(track.bitrate / 1000)
    return 0


def _lang_name(track: AudioTrack) -> str:
    """Pretty language name e.g. 'Hindi', 'Tamil'."""
    try:
        name = track.language.display_name()
        return name if name and name != "Unknown language" else str(track.language)
    except Exception:
        return str(track.language) or "Unknown"


def build_filename(title: Title, track: AudioTrack) -> str:
    """
    Build filename:
    {Title} ({Year}) Org {Source} Untouched {Codec} {Channels} {Bitrate}Kbps {Language} Audio ~ VOiD.m4a
    """
    year = f" ({title.year})" if title.year else ""
    codec = _codec_label(track)
    channels = _channels_label(track)
    bitrate = _bitrate_kbps(track)
    lang = _lang_name(track)
    source = title.source or "AMZN"

    tag = getattr(config, "tag", "VOiD")
    
    name = f"{title.name}{year} Org {source} Untouched {codec} {channels} {bitrate}Kbps {lang} Audio ~ {tag}"
    # Sanitize for filesystem
    for ch in r'\/:*?"<>|':
        name = name.replace(ch, "")
    return name  # no extension — caller adds .m4a


async def upload_to_telegram(
    client,
    chat_id: int,
    file_path: Path,
    title: Title,
    track: AudioTrack,
    progress_callback: Optional[Callable] = None,
) -> dict:
    """
    Upload file as a Document to Telegram.
    Caption is just the bold filename — nothing else.
    """
    stem = build_filename(title, track)
    # Always upload with .m4a regardless of actual extension
    display_name = f"{stem}.m4a"
    caption = f"**{stem}**"

    file_size = file_path.stat().st_size if file_path.exists() else 0

    import time
    start_time = time.time()
    last_pct = [0]

    async def _progress(current, total):
        if total and progress_callback:
            pct = math.floor(current / total * 100)
            if pct > last_pct[0] or pct == 100:  # report every 1%
                last_pct[0] = pct
                
                elapsed = time.time() - start_time
                speed_bps = current / elapsed if elapsed > 0 else 0
                speed_mbps = speed_bps / 1024 / 1024

                bar = "■" * (pct // 10) + "□" * (10 - pct // 10)
                size_mb = total / 1024 / 1024
                done_mb = current / 1024 / 1024
                
                await progress_callback(
                    f"📤 **Uploading...**\n\n"
                    f"┣ `[{bar}]` **{pct}%**\n"
                    f"┣ **Speed : {speed_mbps:.2f}MBps**\n"
                    f"┗ **{done_mb:.1f} MB / {size_mb:.1f} MB**"
                )

    try:
        msg = await client.send_document(
            chat_id=chat_id,
            document=str(file_path),
            caption=caption,
            file_name=display_name,
            disable_content_type_detection=True,
            progress=_progress,
        )

        result = {
            "file_id": msg.document.file_id if msg.document else None,
            "message_id": msg.id,
            "file_size": file_size,
        }

        fid = result["file_id"]
        log.info(f"Uploaded: {display_name} (file_id: {fid[:20] if fid else 'N/A'}...)")
        return result

    except Exception as e:
        log.error(f"Telegram upload failed: {e}", exc_info=True)
        raise


async def forward_to_log_channel(
    client,
    message,
    title: Title,
    track: AudioTrack,
) -> Optional[int]:
    """Forward/copy the uploaded message to the log channel."""
    log_channel = config.log_channel
    if not log_channel:
        return None

    try:
        log_msg = await client.copy_message(
            chat_id=log_channel,
            from_chat_id=message.chat.id,
            message_id=message.id,
        )
        return log_msg.id
    except Exception as e:
        log.warning(f"Failed to forward to log channel: {e}")
        return None


async def send_cached_file(
    client,
    chat_id: int,
    file_id: str,
    title: Title,
    track: AudioTrack,
) -> dict:
    """Send a previously uploaded file using its file_id (instant, no re-upload)."""
    stem = build_filename(title, track)
    caption = f"**{stem}**\n\n⚡ _Sent from cache_"

    try:
        msg = await client.send_document(
            chat_id=chat_id,
            document=file_id,
            caption=caption,
            disable_content_type_detection=True,
        )

        return {
            "file_id": msg.document.file_id if msg.document else file_id,
            "message_id": msg.id,
        }

    except Exception as e:
        log.error(f"Cached file send failed: {e}")
        raise


async def upload_to_gdrive(
    file_path: Path,
    title: Title,
    track: AudioTrack,
) -> str:
    """Upload file to Google Drive using rclone. Returns GDrive URL."""
    from ottdl.utils.subprocess import rclone_upload

    remote = config.upload_config.get("rclone_remote", "gdrive")

    if title.type == Title.Types.TV:
        remote_path = f"{title.name}/Season {title.season:02d}"
    else:
        remote_path = title.name

    result = rclone_upload(
        file_path=file_path,
        remote=remote,
        remote_path=remote_path,
        binaries_dir=directories.binaries,
    )

    log.info(f"Uploaded to GDrive: {result}")
    return result
