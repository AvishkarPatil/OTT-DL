"""
Audio muxer/packager using FFmpeg.
Packages all audio codecs (AAC, EAC3, AC3, etc.) into an .m4a container.
"""

import logging
import shutil
from pathlib import Path

from ottdl.config import directories
from ottdl.objects.titles import Title
from ottdl.objects.tracks import AudioTrack
from ottdl.utils.subprocess import run_subprocess, _find_binary

log = logging.getLogger("Muxer")


def package_audio(
    input_path: Path,
    output_path: Path,
    title: Title,
    track: AudioTrack,
) -> Path:
    """
    Package audio using FFmpeg (stream copy, no re-encode).
    Forces the MP4 muxer to allow EAC3/AC3 inside the .m4a extension.
    """
    output_path = output_path.with_suffix(".m4a")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # If input == output path (would happen if copy already landed there), just return
    if input_path.resolve() == output_path.resolve():
        log.info(f"Input equals output, skipping FFmpeg: {output_path.name}")
        return output_path

    ffmpeg = _find_binary("ffmpeg", directories.binaries)

    cmd = [ffmpeg, "-y", "-i", str(input_path)]
    cmd.extend(["-c:a", "copy"])
    
    # Crucial: Force the standard mp4 muxer instead of iPod muxer.
    # FFmpeg default for .m4a is iPod which rigidly rejects EAC3/AC3.
    cmd.extend(["-f", "mp4"])

    # Metadata
    cmd.extend(["-metadata", f"title={title.name}"])
    cmd.extend(["-metadata", f"artist={title.source}"])
    cmd.extend(["-metadata", f"language={track.language_code}"])

    if title.type == Title.Types.TV:
        cmd.extend(["-metadata", f"album={title.name}"])
        if title.season is not None:
            cmd.extend(["-metadata", f"disc={title.season}"])
        if title.episode is not None:
            cmd.extend(["-metadata", f"track={title.episode}"])
        if title.episode_name:
            cmd.extend(["-metadata", f"title={title.episode_name}"])

    if track.bitrate_kbps:
        cmd.extend(["-metadata", f"comment={track.bitrate_kbps}kbps {track.codec}"])

    cmd.append(str(output_path))

    try:
        run_subprocess(cmd, timeout=180)
        log.info(f"Packaged: {output_path.name}")
    except Exception as e:
        log.error(f"FFmpeg packaging failed: {e}")
        # Fallback: raw copy
        try:
            shutil.copy2(str(input_path), str(output_path))
            log.info(f"Copied without repackaging: {output_path.name}")
        except Exception as copy_err:
            log.error(f"Copy fallback also failed: {copy_err}")
            raise

    return output_path
