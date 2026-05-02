"""Subprocess wrappers for external binaries."""

import logging
import os
import platform
import subprocess
import shutil
from pathlib import Path
from typing import Optional

log = logging.getLogger("Subprocess")

IS_WINDOWS = platform.system() == "Windows"


def _find_binary(name: str, binaries_dir: Optional[Path] = None) -> str:
    """Find a binary, checking binaries/ dir first, then system PATH."""
    if binaries_dir:
        ext = ".exe" if IS_WINDOWS else ""
        local = binaries_dir / f"{name}{ext}"
        if local.exists():
            return str(local)
    # Fallback to system PATH
    found = shutil.which(name)
    if found:
        return found
    return name  # Let it fail with a clear error if not found


def run_subprocess(
    cmd: list[str],
    cwd: Optional[Path] = None,
    capture: bool = True,
    check: bool = True,
    timeout: Optional[int] = None,
) -> subprocess.CompletedProcess:
    """Run a subprocess command with proper error handling."""
    log.debug(f"Running: {' '.join(cmd)}")
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=capture,
            text=True,
            check=check,
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,
        )
        return result
    except subprocess.CalledProcessError as e:
        log.error(f"Command failed: {' '.join(cmd)}")
        if e.stdout:
            log.error(f"stdout: {e.stdout[:500]}")
        if e.stderr:
            log.error(f"stderr: {e.stderr[:500]}")
        raise
    except subprocess.TimeoutExpired:
        log.error(f"Command timed out after {timeout}s: {' '.join(cmd)}")
        raise
    except FileNotFoundError:
        log.error(f"Binary not found: {cmd[0]}")
        raise


def ffprobe(file_path: Path, binaries_dir: Optional[Path] = None) -> dict:
    """Run ffprobe and return JSON output."""
    import json

    binary = _find_binary("ffprobe", binaries_dir)
    result = run_subprocess([
        binary, "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(file_path),
    ])
    return json.loads(result.stdout)


def ffmpeg_convert(
    input_path: Path,
    output_path: Path,
    codec: str = "copy",
    binaries_dir: Optional[Path] = None,
    extra_args: Optional[list] = None,
) -> Path:
    """Convert audio file using FFmpeg."""
    binary = _find_binary("ffmpeg", binaries_dir)
    cmd = [binary, "-y", "-i", str(input_path)]
    if extra_args:
        cmd.extend(extra_args)
    cmd.extend(["-c:a", codec, str(output_path)])
    run_subprocess(cmd)
    return output_path


def mp4decrypt(
    input_path: Path,
    output_path: Path,
    keys: list[tuple[str, str]],
    binaries_dir: Optional[Path] = None,
) -> Path:
    """Decrypt a file using mp4decrypt."""
    binary = _find_binary("mp4decrypt", binaries_dir)
    cmd = [binary]
    for kid, key in keys:
        cmd.extend(["--key", f"{kid}:{key}"])
    cmd.extend([str(input_path), str(output_path)])
    run_subprocess(cmd)
    return output_path


def shaka_decrypt(
    input_path: Path,
    output_path: Path,
    keys: list[tuple[str, str]],
    binaries_dir: Optional[Path] = None,
) -> Path:
    """Decrypt a file using Shaka Packager."""
    binary = _find_binary("packager", binaries_dir)
    key_args = []
    for kid, key in keys:
        key_args.append(f"key_id={kid}:key={key}")

    cmd = [
        binary,
        f"input={input_path},stream=0,output={output_path}",
        "--enable_raw_key_decryption",
    ]
    cmd.extend([f"--keys", ",".join(key_args)])
    run_subprocess(cmd)
    return output_path


def aria2c_download(
    url: str,
    output_dir: Path,
    filename: str,
    headers: Optional[dict] = None,
    proxy: Optional[str] = None,
    binaries_dir: Optional[Path] = None,
    connections: int = 16,
) -> Path:
    """Download a file using aria2c."""
    binary = _find_binary("aria2c", binaries_dir)
    cmd = [
        binary,
        url,
        "-d", str(output_dir),
        "-o", filename,
        "-x", str(connections),
        "-s", str(connections),
        "--file-allocation=prealloc",
        "--console-log-level=error",
        "--download-result=hide",
        "--summary-interval=0",
    ]
    if headers:
        for k, v in headers.items():
            cmd.extend(["--header", f"{k}: {v}"])
    if proxy:
        cmd.extend(["--all-proxy", proxy])

    run_subprocess(cmd)
    return output_dir / filename


def rclone_upload(
    file_path: Path,
    remote: str,
    remote_path: str,
    binaries_dir: Optional[Path] = None,
) -> str:
    """Upload a file to cloud storage using rclone."""
    binary = _find_binary("rclone", binaries_dir)
    dest = f"{remote}:{remote_path}"
    run_subprocess([binary, "copy", str(file_path), dest, "--progress"])
    return f"{dest}/{file_path.name}"
