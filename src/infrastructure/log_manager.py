"""
LogManager — sets up Python logging and bridges it to Qt signals.

Architecture:
  - One QObject singleton acting as a Qt signal emitter
  - A custom logging.Handler pushes records to the Qt signal
  - UI components connect to log_emitted to display logs
  - File logging is optional and configurable
"""
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal

LOG_DIR = Path(__file__).parent.parent.parent / "logs"
LOG_FILE = LOG_DIR / "app.log"
LOG_FORMAT = "%(asctime)s [%(levelname)-8s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class _QtLogBridge(QObject):
    """Singleton QObject that emits log records as Qt signals."""
    log_emitted = Signal(int, str)   # (logging.level, formatted_message)

    _instance: "_QtLogBridge | None" = None

    @classmethod
    def instance(cls) -> "_QtLogBridge":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance


class _QtHandler(logging.Handler):
    """Logging handler that forwards records to the Qt bridge."""

    def __init__(self) -> None:
        super().__init__()
        self._bridge = _QtLogBridge.instance()
        fmt = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
        self.setFormatter(fmt)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._bridge.log_emitted.emit(record.levelno, msg)
        except Exception:
            self.handleError(record)


def setup_logging(
    level: int = logging.DEBUG,
    file_logging: bool = True,
    file_level: int = logging.INFO,
) -> None:
    """
    Configure root logger with console, Qt bridge, and optional file handlers.
    Call once at startup.
    """
    root = logging.getLogger()
    root.setLevel(level)

    # Avoid adding duplicate handlers on hot-reload
    if root.handlers:
        return

    fmt = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    # Console handler
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(fmt)
    root.addHandler(console)

    # Qt bridge handler (for UI log panel)
    qt_handler = _QtHandler()
    qt_handler.setLevel(logging.INFO)  # Only INFO+ to UI to avoid noise
    root.addHandler(qt_handler)

    # Rotating file handler (optional)
    if file_logging:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            LOG_FILE,
            maxBytes=5 * 1024 * 1024,  # 5 MB
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setLevel(file_level)
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)

    logging.getLogger(__name__).info("Logging initialized (level=%s)", logging.getLevelName(level))


def get_qt_bridge() -> _QtLogBridge:
    """Return the Qt bridge for connecting UI components."""
    return _QtLogBridge.instance()
