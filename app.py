#!/usr/bin/env python3
"""
Entry point for Playlist RTMP application.

Boot sequence:
  1. Initialize logging
  2. Create Qt application
  3. Instantiate all services and models
  4. Wire dependencies
  5. Show main window
  6. Enter Qt event loop
"""
import sys
import logging
from pathlib import Path

# Ensure project root is in sys.path
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from src.infrastructure.log_manager import setup_logging
from src.services.settings_manager import SettingsManager
from src.models.playlist import PlaylistModel
from src.services.media_probe import MediaProbeService
from src.services.playback_controller import PlaybackController
from src.services.stream_controller import StreamController
from src.core.app_controller import AppController
from src.ui.main_window import MainWindow

logger = logging.getLogger(__name__)


def _apply_env_overrides(settings: "SettingsManager") -> None:
    """
    Apply environment variable overrides injected by run.sh.
    Env vars take priority over saved settings for this session only.
    """
    import os
    if os.environ.get("PLAYLIST_RTMP_LIGHTWEIGHT"):
        settings.set("lightweight_mode", True)
        logger.info("Lightweight mode enabled via environment")
    if os.environ.get("PLAYLIST_RTMP_NO_PREVIEW"):
        settings.set("preview_enabled", False)
        logger.info("Preview disabled via environment")
    if os.environ.get("PLAYLIST_RTMP_DEBUG"):
        # Already handled by setup_logging, but log it
        logger.debug("Debug mode active")


def main() -> int:
    import os

    # 1. Logging (before Qt so early errors are captured)
    debug = bool(os.environ.get("PLAYLIST_RTMP_DEBUG"))
    log_level = logging.DEBUG if debug else logging.INFO
    setup_logging(level=log_level, file_logging=True)
    logger.info("=" * 60)
    logger.info("Playlist RTMP starting")
    logger.info("=" * 60)

    # 2. Qt Application
    # High-DPI is enabled by default in PySide6 6.x — no setAttribute needed
    app = QApplication(sys.argv)
    app.setApplicationName("Playlist RTMP")
    app.setOrganizationName("PlaylistRTMP")

    # 3. Services (order matters: settings first)
    settings = SettingsManager()
    _apply_env_overrides(settings)

    playlist = PlaylistModel()
    probe = MediaProbeService()
    playback = PlaybackController()
    stream = StreamController(settings=settings)

    # Apply settings to services
    lightweight = settings.get("lightweight_mode", False)
    playback.set_lightweight_mode(lightweight)

    # 4. Controller
    controller = AppController(
        playlist=playlist,
        playback=playback,
        stream=stream,
        probe=probe,
        settings=settings,
    )

    # 5. Main window
    window = MainWindow(controller=controller)
    window.show()

    logger.info("Application ready")

    # 6. Event loop
    exit_code = app.exec()

    logger.info("Application exited with code %d", exit_code)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
