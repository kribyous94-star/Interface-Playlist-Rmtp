"""Miscellaneous utilities."""
from __future__ import annotations

import re
from pathlib import Path

SUPPORTED_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv",   # video
    ".mp3", ".flac", ".wav", ".ogg", ".aac", ".m4a", ".opus",   # audio
    ".m3u8", ".m3u",                                             # HLS playlists
}


def is_supported_media(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_EXTENSIONS


def format_seconds(seconds: float) -> str:
    """Format seconds to HH:MM:SS or MM:SS."""
    s = int(seconds)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def filter_media_files(paths: list[Path]) -> list[Path]:
    return [p for p in paths if is_supported_media(p) and p.is_file()]
