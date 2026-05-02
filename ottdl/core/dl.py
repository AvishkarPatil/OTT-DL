"""
Download orchestrator for OTT-DL.
Adapted from vinetrimmer's commands/dl.py — the main pipeline.
"""

import base64
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Optional

from ottdl.config import config, directories
from ottdl.objects.titles import Title, Titles
from ottdl.objects.tracks import AudioTrack, Tracks
from ottdl.services import detect_service
from ottdl.services.base import BaseService
from ottdl.utils.subprocess import mp4decrypt, shaka_decrypt, aria2c_download

log = logging.getLogger("DL")


async def fetch_audio_info(url: str) -> dict:
    """
    Fetch audio content info from a URL.

    Returns dict with:
        service_tag: str — "AMZN", "NF", etc.
        service_cls: type — the service class
        title: Title — primary title object
        titles: Titles — all titles
        tracks: Tracks — available audio tracks
        languages: list[dict] — unique languages [{code, name}]
        bitrates: list[int] — unique bitrates in kbps
    """
    result = detect_service(url)
    if not result:
        raise ValueError(f"Unsupported URL: {url}")

    service_cls, service_tag, content_id = result
    log.info(f"Service: {service_tag}, Content ID: {content_id}")

    # Initialize service
    service = service_cls(service_tag, content_id)

    # Get titles
    titles = service.get_titles()
    if not titles:
        raise RuntimeError(f"No titles found for: {url}")

    log.info(f"Found {len(titles)} title(s)")

    # Use first title for track info
    title = titles[0]
    tracks = service.get_tracks(title)

    if not tracks.audio:
        raise RuntimeError(f"No audio tracks found for: {title.name}")

    log.info(f"Found {len(tracks.audio)} audio track(s)")

    return {
        "service_tag": service_tag,
        "service_cls": service_cls,
        "service": service,
        "title": title,
        "titles": titles,
        "tracks": tracks,
        "languages": tracks.get_unique_languages(),
        "bitrates": tracks.get_unique_bitrates(),
    }


async def download_audio(
    service: BaseService,
    title: Title,
    tracks: Tracks,
    languages: list[str],
    bitrate_kbps: int,
    progress_callback=None,
) -> list[dict]:
    """
    Full download pipeline for selected audio tracks.

    Returns list of dicts with:
        path: Path — output file path
        track: AudioTrack — the track object
        title: Title — title info
    """
    selected = tracks.select_audio(languages, bitrate_kbps)
    if not selected:
        raise RuntimeError(f"No tracks match: languages={languages}, bitrate={bitrate_kbps}")

    log.info(f"Downloading {len(selected)} track(s)")

    results = []
    for i, track in enumerate(selected):
        try:
            if progress_callback:
                await progress_callback(
                    f"⬇️ Downloading ({i+1}/{len(selected)}): {track.language_name} {track.bitrate_kbps}kbps"
                )

            output_path = await _download_single_track(service, title, track, progress_callback)
            if output_path and output_path.exists():
                results.append({
                    "path": output_path,
                    "track": track,
                    "title": title,
                })
            else:
                log.error(f"Download failed for track: {track}")

        except Exception as e:
            log.error(f"Error downloading track {track}: {e}", exc_info=True)

    return results


async def _download_single_track(
    service: BaseService,
    title: Title,
    track: AudioTrack,
    progress_callback=None,
) -> Optional[Path]:
    """Download, decrypt, and package a single audio track."""
    work_dir = directories.temp / service.service_tag / title.id
    work_dir.mkdir(parents=True, exist_ok=True)

    from ottdl.core.uploader import build_filename

    ext = track.get_extension()
    # Use mp4 -> m4a for audio files (VT convention)
    out_ext = "m4a" if ext == "mp4" else ext

    # Use the EXACT same filename builder as the uploader uses
    filename = build_filename(title, track)
    final_filename = f"{filename}.{out_ext}"

    # TV episodes go into audio folders
    if title.type == Title.Types.TV:
        # We can loosely build the folder name like VT: Title S01 (or just Title)
        folder_name = f"{title.name} S{title.season:02d}" if title.season else title.name
        # clean filename of illegal chars
        for ch in r'\/:*?"<>|':
            folder_name = folder_name.replace(ch, "")
        final_dir = directories.downloads / folder_name
    else:
        final_dir = directories.downloads

    final_dir.mkdir(parents=True, exist_ok=True)
    final_output = final_dir / final_filename

    if final_output.exists():
        if final_output.stat().st_size > 0:
            log.info(f"Already exists: {final_output.name}")
            return final_output
        else:
            log.warning(f"Found 0-byte file from failed previous run, re-downloading: {final_output.name}")
            final_output.unlink()

    try:
        import asyncio as _asyncio
        import functools as _functools

        # Step 1: Download encrypted segments (run in thread so event loop stays free)
        if progress_callback:
            await progress_callback("⬇️ **Downloading segments...**\n`[□□□□□□□□□□]`")

        encrypted_path = work_dir / f"encrypted_{track.language_code}.{ext}"

        if track.descriptor == AudioTrack.Descriptor.URL and track.url:
            encrypted_path = await _asyncio.to_thread(
                aria2c_download,
                track.url, work_dir, encrypted_path.name,
                dict(service.session.headers),
                config.get_proxy(service.service_tag),
                directories.binaries,
            )
        elif track.descriptor in (AudioTrack.Descriptor.MPD, AudioTrack.Descriptor.M3U):
            # For MPD/M3U, check if we have a direct segment URL (Amazon BaseURL)
            manifest_url = track.url
            
            # Amazon tracks have direct segment URLs in track.url when BaseURL is present
            # Check if it's a segment file (not a manifest)
            if manifest_url.startswith("http") and not manifest_url.endswith((".mpd", ".m3u8")):
                # Direct segment download with aria2c (avoids N_m3u8DL-RE OOM)
                log.info(f"Using aria2c for direct segment: {manifest_url[:80]}...")
                encrypted_path = await _asyncio.to_thread(
                    aria2c_download,
                    manifest_url, work_dir, encrypted_path.name,
                    dict(service.session.headers),
                    config.get_proxy(service.service_tag),
                    directories.binaries,
                )
            else:
                # Need manifest parsing - get MPD URL from extra
                if not manifest_url.startswith("http"):
                    manifest_url = track.extra.get("mpd_url") or track.extra.get("hls_master")
                if not manifest_url:
                    raise RuntimeError(f"No manifest URL found for track: {track.language_code}")
                
                session_cookies = {c.name: c.value for c in service.session.cookies}
                encrypted_path = await _download_segments(
                    manifest_url, track, encrypted_path,
                    dict(service.session.headers), session_cookies, progress_callback
                )

        if not encrypted_path.exists() or encrypted_path.stat().st_size == 0:
            raise RuntimeError(f"Download failed (file missing or empty): {encrypted_path}")

        if progress_callback:
            await progress_callback("⬇️ **Downloaded!**\n`[▓▓▓▓▓▓▓▓▓▓]`")

        # Step 2: Decrypt (also blocking — run in thread)
        if track.encrypted:
            if progress_callback:
                await progress_callback("🔐 **Getting decryption keys...**")

            keys = await _get_decryption_keys(service, title, track)
            if not keys:
                raise RuntimeError("Failed to get decryption keys")

            if progress_callback:
                await progress_callback("🔓 **Decrypting audio...**")

            decrypted_path = work_dir / f"decrypted_{track.language_code}.{ext}"

            if config.decrypter == "packager":
                await _asyncio.to_thread(shaka_decrypt, encrypted_path, decrypted_path, keys, directories.binaries)
            else:
                await _asyncio.to_thread(mp4decrypt, encrypted_path, decrypted_path, keys, directories.binaries)

            encrypted_path.unlink(missing_ok=True)
        else:
            decrypted_path = encrypted_path

        # Step 3: Package into .m4a (also blocking)
        if progress_callback:
            await progress_callback("📦 **Packaging into .m4a...**")

        from ottdl.core.muxer import package_audio
        final_output = await _asyncio.to_thread(
            package_audio, decrypted_path, final_output, title, track
        )

        try:
            decrypted_path.unlink(missing_ok=True)
        except PermissionError:
            log.debug(f"Temp file still locked, skipping cleanup: {decrypted_path.name}")

        if progress_callback:
            sz = final_output.stat().st_size / 1024 / 1024 if final_output.exists() else 0
            await progress_callback(f"✅ **Ready to upload** ({sz:.1f} MB)")

        log.info(f"✅ Complete: {final_output.name}")
        return final_output

    except Exception as e:
        log.error(f"Track download failed: {e}", exc_info=True)
        return None
    finally:
        # Clean up temp work dir if empty
        try:
            if work_dir.exists() and not any(work_dir.iterdir()):
                work_dir.rmdir()
        except Exception:
            pass


async def _download_segments(
    manifest_url: str,
    track: AudioTrack,
    output_path: Path,
    headers: dict,
    cookies: dict = None,
    progress_callback = None,
) -> Path:
    """Download segmented content (MPD/HLS) using N_m3u8DL-RE."""
    from ottdl.utils.subprocess import _find_binary
    import subprocess
    import asyncio

    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        binary = _find_binary("N_m3u8DL-RE", directories.binaries)
        
        # Check for Amazon CVBR .ism/ manifests
        import re
        is_amzn_ism = False
        if "AMZN" in str(output_path) and ".ism/" in manifest_url:
            is_amzn_ism = True
            match = re.search(r"(https?://.*?\.ism/)", manifest_url)
            if match:
                manifest_url = match.group(1) + "manifest"

        cmd = [
            binary,
            manifest_url,
            "--save-dir", str(output_path.parent),
            "--save-name", output_path.stem,
            "--tmp-dir", str(output_path.parent),
            "--thread-count", "1",
            "--download-retry-count", "3",
            "--no-date-info",
        ]

        if is_amzn_ism:
            # Amazon SmoothStreaming CVBR manifests contain tokens in the URL.
            # Vinetrimmer intentionally drops session cookies here and strictly passes `-sv best`.
            # N_m3u8DL-RE treats the primary component of an ISM as video even if it's audio.
            cmd.extend(["-sv", "best"])
        else:
            # Normal streaming MPD processing
            for k, v in headers.items():
                if k.lower() in ("cookie", "authorization", "user-agent", "origin", "referer"):
                    cmd.extend(["--header", f"{k}: {v}"])

            if cookies:
                cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
                cmd.extend(["--header", f"Cookie: {cookie_str}"])

            # Select by codec + language + bitrate (more reliable than rep ID)
            filters = []
            if track.codec:
                codec_map = {"EAC3": "ec-3", "DD": "ac-3", "AAC": "mp4a", "HE-AAC": "mp4a"}
                codec_filter = codec_map.get(track.codec, track.codec.lower())
                filters.append(f"codec={codec_filter}")
            if track.language_code and track.language_code != "und":
                filters.append(f"lang={track.language_code}")
            if track.bitrate:
                filters.append(f"bandwidth={track.bitrate}")
            
            if filters:
                cmd.extend(["--select-audio", ":".join(filters)])
            else:
                cmd.extend(["--select-audio", "for=best"])

        # We need this to run asynchronously so we can capture output and send it to progress_callback.
        # But wait, _download_segments is currently called via `await _asyncio.to_thread` from _download_single_track.
        # We should make _download_segments natively `async` and await it directly.

        log.info(f"N_m3u8DL-RE downloading: {manifest_url[:100]}...")
        log.debug(f"N_m3u8DL-RE cmd: {' '.join(cmd)}")

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

        import re
        ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
        PERCENT_RE = re.compile(r"(\d+\.\d+%)")
        SPEED_RE = re.compile(r"(\d+\.\d+(?:MB|KB|B)ps)")
        SIZE_RE = re.compile(r"(\d+\.\d+(?:MB|GB|KB)/\d+\.\d+(?:MB|GB|KB))")
        
        if process.stdout:
            stdout = process.stdout
            buffer = bytearray()
            while True:
                chunk = await stdout.read(1)
                if not chunk:
                    break
                
                if chunk in (b'\r', b'\n'):
                    if not buffer:
                        continue
                        
                    try:
                        text = buffer.decode('utf-8', errors='replace').strip()
                        clean_text = ansi_escape.sub('', text)
                    except Exception:
                        pass
                    else:
                        if clean_text:
                            pct_match = PERCENT_RE.search(clean_text)
                            spd_match = SPEED_RE.search(clean_text)
                            size_match = SIZE_RE.search(clean_text)
                            
                            if pct_match or spd_match:
                                pct = pct_match.group(1) if pct_match else ""
                                spd = spd_match.group(1) if spd_match else ""
                                size = size_match.group(1) if size_match else ""
                                
                                # Make a simple progress bar
                                try:
                                    val = float(pct.strip('%'))
                                    filled = int(val / 10)
                                    bar = "■" * filled + "□" * (10 - filled)
                                    if val >= 100.0 or "Merging" in clean_text:
                                        msg = (f"┣ `[■■■■■■■■■■]` **Merging...**\n"
                                               f"┗ **Preparing file...**")
                                    else:
                                        msg = (f"┣ `[{bar}]` **{pct}**\n"
                                               f"┣ **Speed : {spd}**\n"
                                               f"┗ **{size}**")
                                except:
                                    bar = "□□□□□□□□□□"
                                    msg = (f"┣ `[{bar}]` **{pct}**\n"
                                           f"┣ **Speed : {spd}**\n"
                                           f"┗ **{size}**")
                                    
                                if progress_callback:
                                    await progress_callback(f"⬇️ **Downloading...**\n\n{msg}")
                                    
                    buffer.clear()
                else:
                    buffer.extend(chunk)

        await process.wait()

        if process.returncode != 0:
            stderr_text = ""
            if process.stderr:
                stderr_out = await process.stderr.read()
                stderr_text = stderr_out.decode('utf-8', errors='replace')
            log.error(f"N_m3u8DL-RE failed (exit {process.returncode})")
            if stderr_text:
                log.error(f"STDERR: {stderr_text[:2000]}")
            # Log the full command for debugging
            log.error(f"Failed command: {' '.join(cmd)}")
        else:
            log.debug(f"N_m3u8DL-RE completed successfully.")

    except FileNotFoundError:
        log.error("N_m3u8DL-RE not found in binaries/ — cannot download MPD segments")
        return output_path
    except Exception as e:
        log.error(f"N_m3u8DL-RE error: {e}", exc_info=True)
        return output_path

    # Find the output file (N_m3u8DL-RE may append extension)
    possible_outputs = sorted(
        output_path.parent.glob(f"{output_path.stem}*"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if possible_outputs:
        best = possible_outputs[0]
        if best != output_path and best.stat().st_size > 0:
            best.rename(output_path)
        log.info(f"Downloaded: {output_path.name} ({output_path.stat().st_size if output_path.exists() else 0} bytes)")
    else:
        log.error(f"N_m3u8DL-RE produced no output for: {output_path.stem}")

    return output_path



async def _get_decryption_keys(
    service: BaseService,
    title: Title,
    track: AudioTrack,
) -> list[tuple[str, str]]:
    """
    Get decryption keys for a track.
    Tries remote CDM API first, then local CDM.
    """
    drm_system = service.drm_system

    if drm_system == "playready":
        return await _get_playready_keys(service, title, track)
    else:
        return await _get_widevine_keys(service, title, track)


async def _get_widevine_keys(
    service: BaseService,
    title: Title,
    track: AudioTrack,
) -> list[tuple[str, str]]:
    """Get Widevine decryption keys."""
    # Try remote CDM API first
    api_config = config.get_cdm_api("WIDEVINE")
    if api_config:
        keys = await _get_keys_from_remote_api(
            api_config=api_config,
            service=service,
            title=title,
            track=track,
        )
        if keys:
            return keys

    # Fallback to local CDM
    try:
        device_name = config.get_cdm_device_name(service.service_tag)
        device_path = directories.devices / f"{device_name}.wvd"

        if not device_path.exists():
            log.error(f"CDM device not found: {device_path}")
            return []

        from ottdl.utils.widevine.cdm import CDM
        from ottdl.utils.widevine.device import LocalDevice
        from ottdl.utils.widevine.pssh import PSSH

        # Load device
        device = LocalDevice.load(device_path)
        cdm = CDM(device)

        # Open session
        session_id = cdm.open()

        # Get service certificate
        cert = service.certificate()
        if cert:
            cdm.set_service_certificate(session_id, cert)

        # Parse PSSH
        pssh = PSSH(track.pssh)

        # Generate challenge
        challenge = cdm.get_license_challenge(session_id, pssh)

        # Request license
        license_response = service.license(challenge, title=title, track=track)
        if not license_response:
            cdm.close(session_id)
            return []

        # Parse keys
        cdm.parse_license(session_id, license_response)
        keys = cdm.get_keys(session_id)

        cdm.close(session_id)

        return [(k.kid.hex, k.key.hex()) for k in keys if k.type == "CONTENT"]

    except Exception as e:
        log.error(f"Local CDM key retrieval failed: {e}", exc_info=True)
        return []


async def _get_playready_keys(
    service: BaseService,
    title: Title,
    track: AudioTrack,
) -> list[tuple[str, str]]:
    """Get PlayReady decryption keys — remote API first, then local .prd device."""
    # Try remote API only if a key is actually set
    api_config = config.get_cdm_api("PLAYREADY")
    if api_config and api_config.get("key", "").strip():
        keys = await _get_keys_from_remote_api(
            api_config=api_config,
            service=service,
            title=title,
            track=track,
        )
        if keys:
            return keys

    # Fallback: local .prd device via pyplayready
    try:
        device_name = config.get_cdm_device_name(service.service_tag)
        device_path = directories.devices / f"{device_name}.prd"

        if not device_path.exists():
            log.error(f"PlayReady device not found: {device_path}")
            return []

        from pyplayready.device import Device as PRDevice
        from pyplayready.cdm import Cdm as PRCdm
        from pyplayready.system.pssh import PSSH as PSSH_PR

        log.info(f"Using local PlayReady device: {device_path.name}")
        device = PRDevice.load(device_path)
        cdm = PRCdm.from_device(device)
        session_id = cdm.open()

        # Get the PlayReady Object (base64 PRO from MPD pr_pssh field)
        pr_pssh_b64 = track.pr_pssh
        if not pr_pssh_b64:
            log.error("No PlayReady PSSH (pr_pssh) on track — cannot build license challenge")
            cdm.close(session_id)
            return []

        # Extract WRM Header XML from the PRO — exactly like VT does:
        # wrm_header = PSSH_PR(track.pr_pssh).wrm_headers[0]
        wrm_header = PSSH_PR(pr_pssh_b64).wrm_headers[0]

        # get_license_challenge returns an XML string; encode to bytes for HTTP send
        challenge = cdm.get_license_challenge(session_id, wrm_header).encode()

        # Send challenge to service license endpoint
        license_response = service.license(challenge, title=title, track=track)
        if not license_response:
            cdm.close(session_id)
            return []

        # AMZN.license() already base64-decodes the server response,
        # returning the raw XML license as bytes. Just decode to str.
        # Some services might return a str directly, also handle that.
        if isinstance(license_response, (bytes, bytearray)):
            try:
                license_str = license_response.decode("utf-8")
            except Exception:
                # Fallback: maybe it's still base64-encoded
                license_str = base64.b64decode(license_response).decode("utf-8")
        else:
            license_str = str(license_response)


        # Parse license and extract content keys
        cdm.parse_license(session_id, license_str)
        keys = cdm.get_keys(session_id)
        cdm.close(session_id)

        result = []
        for k in keys:
            # PlayReady key_id comes as bytes in GUID/little-endian order.
            # mp4decrypt expects standard big-endian UUID hex (as used in CENC boxes).
            # Python's uuid.UUID(bytes_le=...) handles the GUID → UUID conversion.
            raw_kid = k.key_id
            if isinstance(raw_kid, bytes):
                try:
                    # bytes_le = GUID bytes (little-endian first 3 groups)
                    kid_hex = str(uuid.UUID(bytes_le=raw_kid)).replace("-", "")
                except Exception:
                    kid_hex = raw_kid.hex()
            else:
                # Already a hex string or UUID-like object
                kid_hex = str(raw_kid).replace("-", "")

            raw_key = k.key
            key_hex = raw_key.hex() if isinstance(raw_key, (bytes, bytearray)) else str(raw_key)

            log.info(f"  PlayReady KID: {kid_hex}  KEY: {key_hex}")
            result.append((kid_hex, key_hex))

        if result:
            log.info(f"Got {len(result)} PlayReady key(s) from local device")
        return result


    except Exception as e:
        log.error(f"Local PlayReady CDM failed: {e}", exc_info=True)
        return []



async def _get_keys_from_remote_api(
    api_config: dict,
    service: BaseService,
    title: Title,
    track: AudioTrack,
) -> list[tuple[str, str]]:
    """Get decryption keys from a remote CDM API."""
    import httpx

    try:
        host = api_config["host"]
        api_key = api_config.get("key", "")

        # Get service certificate for Widevine
        cert = None
        if api_config.get("type", "").upper() == "WIDEVINE":
            cert = service.get_widevine_service_certificate()

        async with httpx.AsyncClient(timeout=30) as client:
            # Step 1: Open session
            open_res = await client.post(
                f"{host}/open",
                json={"key": api_key, "pssh": track.pssh},
                headers={"Content-Type": "application/json"},
            )

            if not open_res.is_success:
                log.warning(f"Remote CDM API open failed: {open_res.text}")
                return []

            session_data = open_res.json()
            session_id = session_data.get("session_id", "")
            challenge_b64 = session_data.get("challenge", "")

            if not challenge_b64:
                return []

            import base64
            challenge = base64.b64decode(challenge_b64)

            # Step 2: Get license from service
            if api_config.get("type", "").upper() == "PLAYREADY":
                license_response = service.get_playready_license(challenge)
            else:
                license_response = service.get_widevine_license(challenge)

            if not license_response:
                return []

            # Step 3: Parse license via API
            parse_res = await client.post(
                f"{host}/keys",
                json={
                    "key": api_key,
                    "session_id": session_id,
                    "license": base64.b64encode(license_response).decode("utf-8"),
                },
                headers={"Content-Type": "application/json"},
            )

            if not parse_res.is_success:
                log.warning(f"Remote CDM API parse failed: {parse_res.text}")
                return []

            keys_data = parse_res.json()
            keys = []
            for k in keys_data.get("keys", []):
                if k.get("type", "").upper() == "CONTENT":
                    keys.append((k["kid"], k["key"]))

            if keys:
                log.info(f"Got {len(keys)} key(s) from remote CDM API")

            return keys

    except Exception as e:
        log.error(f"Remote CDM API error: {e}", exc_info=True)
        return []
