# OTT-DL

Telegram bot for downloading audio tracks from OTT streaming services.

## Features

- **Multi-service support**: Amazon Prime Video, Netflix, Hotstar, Apple TV+
- **Interactive UI**: Inline button selection for language and bitrate
- **Dual DRM**: Widevine (local + remote API) and PlayReady (remote API)
- **Smart caching**: SQLite database caches downloads — instant re-delivery via `file_id`
- **Upload options**: Telegram (via PyroTGFork) or Google Drive (via rclone)
- **Service auto-detection**: Paste any supported URL, bot detects the service

## Quick Start

```bash
# Install dependencies
pip install poetry
poetry install

# Configure
# Edit config.yml with your bot token, API credentials, CDM settings

# Run
poetry run python -m ottdl
```

## Configuration

Edit `config.yml`:

1. **Bot**: Set `token`, `api_id`, `api_hash`, `owner_ids`
2. **CDM**: Add Widevine `.wvd` devices to `devices/` folder
3. **CDM API**: Configure remote CDM API endpoints (supports Widevine + PlayReady)
4. **Credentials**: Add service credentials or cookies
5. **Upload**: Choose Telegram or Google Drive

## Project Structure

```
ottdl/
├── config/         # Configuration loader
├── bot/            # Telegram bot (handlers, callbacks)
├── core/           # Download pipeline (dl, muxer, uploader)
├── services/       # Streaming services (folder-per-service)
│   ├── AMZN/       # Amazon (+ config.yaml)
│   ├── NF/         # Netflix (+ config.yaml)
│   ├── HS/         # Hotstar (+ config.yaml)
│   └── ATVP/       # Apple TV+ (+ config.yaml)
├── objects/        # Data models (Title, AudioTrack, Tracks)
├── database/       # SQLite caching
└── utils/          # Helpers (subprocess, widevine, collections)
```

## Bot Commands

| Command | Description |
|---------|-------------|
| `/start` | Welcome message |
| `/dl <url>` | Download audio from URL |
| `/settings` | Configure upload destination |
| `/help` | Show help |

## Dependencies

- Python 3.10+
- PyroTGFork (Telegram client)
- FFmpeg, mp4decrypt (binaries)
- Optional: aria2c, N_m3u8DL-RE, rclone
