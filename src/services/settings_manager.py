"""
SettingsManager — JSON-based persistent configuration.

Manages a flat dict of settings with defaults.
All access is synchronous (settings are small).
Settings are written on change and on app shutdown.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).parent.parent.parent / "config" / "settings.json"

DEFAULTS: dict[str, Any] = {
    # RTMP
    "rtmp_url": "rtmp://",
    "rtmp_stream_key": "",
    # Encoding — Desktop profile
    "video_width": 1280,
    "video_height": 720,
    "video_fps": 30,
    "video_bitrate": "2500k",
    "audio_bitrate": "128k",
    "video_codec": "libx264",
    "audio_codec": "aac",
    "x264_preset": "veryfast",
    # Encoding — Raspberry Pi profile
    "rpi_video_width": 1280,
    "rpi_video_height": 720,
    "rpi_video_fps": 25,
    "rpi_video_bitrate": "1500k",
    "rpi_audio_bitrate": "96k",
    "rpi_video_codec": "libx264",
    "rpi_audio_codec": "aac",
    "rpi_x264_preset": "ultrafast",
    # UI / behavior
    "lightweight_mode": False,
    "preview_enabled": True,
    "last_open_dir": str(Path.home()),
    "volume": 80,
    "muted": False,
    "audio_background_image": "",    # Path to image shown during audio-only
    # Window state
    "window_x": 100,
    "window_y": 100,
    "window_width": 1280,
    "window_height": 780,
    # Logging
    "file_logging": True,
}


class SettingsManager:
    """
    Reads/writes settings.json.

    Usage:
        sm = SettingsManager()
        sm.get("rtmp_url")
        sm.set("rtmp_url", "rtmp://live.example.com/app")
        sm.save()
    """

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._load()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def save(self) -> None:
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2)
            logger.debug("Settings saved to %s", CONFIG_PATH)
        except Exception as exc:
            logger.error("Failed to save settings: %s", exc)

    def reset_to_defaults(self) -> None:
        self._data = dict(DEFAULTS)
        self.save()

    def active_profile(self) -> str:
        """Return 'rpi' if lightweight_mode is set, else 'desktop'."""
        return "rpi" if self.get("lightweight_mode") else "desktop"

    def encoding_params(self) -> dict[str, Any]:
        """Return the active encoding profile as a dict."""
        p = self.active_profile()
        prefix = "rpi_" if p == "rpi" else ""
        return {
            "width": self.get(f"{prefix}video_width"),
            "height": self.get(f"{prefix}video_height"),
            "fps": self.get(f"{prefix}video_fps"),
            "video_bitrate": self.get(f"{prefix}video_bitrate"),
            "audio_bitrate": self.get(f"{prefix}audio_bitrate"),
            "video_codec": self.get(f"{prefix}video_codec"),
            "audio_codec": self.get(f"{prefix}audio_codec"),
            "x264_preset": self.get(f"{prefix}x264_preset"),
        }

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _load(self) -> None:
        self._data = dict(DEFAULTS)
        if CONFIG_PATH.exists():
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                self._data.update(saved)
                logger.debug("Settings loaded from %s", CONFIG_PATH)
            except Exception as exc:
                logger.warning("Failed to load settings, using defaults: %s", exc)
