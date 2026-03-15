"""
PreviewWidget — displays the local video preview using mpv's video output.

Strategy:
  - A QFrame provides a native OS window surface
  - We pass its winId() to PlaybackController so mpv renders into it
  - On lightweight_mode, preview is replaced by a static info label
  - The widget scales gracefully

Note: mpv takes over the entire frame area for rendering.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger(__name__)


class _VideoFrame(QFrame):
    """Native frame for mpv embedding. Must be shown before passing winId."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Black background
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor("black"))
        self.setAutoFillBackground(True)
        self.setPalette(pal)
        self.setFrameShape(QFrame.Shape.NoFrame)

    def sizeHint(self) -> QSize:
        return QSize(640, 360)


class _InfoLabel(QLabel):
    """Shown in lightweight mode instead of video preview."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("""
            QLabel {
                background-color: #0A0F1A;
                color: #666666;
                font-size: 14px;
                border: 1px solid #1A2A3A;
                border-radius: 4px;
            }
        """)
        self.setText("Preview disabled\n(lightweight mode)")


class PreviewWidget(QWidget):
    """
    Stacked widget: shows video frame or info label depending on mode.

    Usage:
        preview = PreviewWidget()
        playback_controller.set_window_id(preview.window_id())
    """

    def __init__(self, lightweight: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lightweight = lightweight
        self._current_name: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._stack = QStackedWidget()
        self._video_frame = _VideoFrame()
        self._info_label = _InfoLabel()
        self._stack.addWidget(self._video_frame)   # index 0
        self._stack.addWidget(self._info_label)    # index 1

        # Overlay label for current media name
        self._name_label = QLabel(self)
        self._name_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        self._name_label.setStyleSheet("""
            QLabel {
                color: #E0E0E0;
                background-color: rgba(0,0,0,160);
                padding: 4px 8px;
                font-size: 11px;
            }
        """)
        self._name_label.hide()

        layout.addWidget(self._stack)

        if lightweight:
            self._stack.setCurrentIndex(1)
        else:
            self._stack.setCurrentIndex(0)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def window_id(self) -> int:
        """Return the native window ID for mpv embedding."""
        return int(self._video_frame.winId())

    def set_lightweight(self, enabled: bool) -> None:
        self._lightweight = enabled
        self._stack.setCurrentIndex(1 if enabled else 0)

    def set_current_name(self, name: str) -> None:
        self._current_name = name
        if name:
            self._name_label.setText(f"▶  {name}")
            self._name_label.show()
            self._name_label.adjustSize()
            self._position_overlay()
        else:
            self._name_label.hide()

    def set_idle(self) -> None:
        self._name_label.hide()
        if not self._lightweight:
            # mpv will show black when stopped
            pass

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_overlay()

    def _position_overlay(self) -> None:
        w = self.width()
        h = self.height()
        lh = self._name_label.height() or 20
        self._name_label.setGeometry(0, h - lh - 4, w, lh)
