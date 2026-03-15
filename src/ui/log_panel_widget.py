"""
LogPanelWidget — displays application logs in a scrollable text area.

Receives log records via Qt signal from LogManager's Qt bridge.
Can be toggled visible/hidden.
Color-codes log levels.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

LEVEL_COLORS = {
    logging.DEBUG:   "#666666",
    logging.INFO:    "#CCCCCC",
    logging.WARNING: "#FFAA00",
    logging.ERROR:   "#FF5555",
    logging.CRITICAL:"#FF0000",
}

MAX_LOG_LINES = 500


class LogPanelWidget(QWidget):
    """
    Log viewer panel.

    Connect log_bridge.log_emitted(level, message) to append_log().
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)

        # Header row
        header = QHBoxLayout()
        lbl = QLabel("Logs")
        lbl.setStyleSheet("color: #AAAAAA; font-weight: bold;")
        self._btn_clear = QPushButton("Clear")
        self._btn_clear.setStyleSheet("""
            QPushButton {
                background: #1A2A3A; color: #888888;
                border: 1px solid #2A3A5A; border-radius: 3px;
                padding: 2px 8px; font-size: 11px;
            }
            QPushButton:hover { color: #FFFFFF; }
        """)
        self._btn_clear.setFixedHeight(22)
        header.addWidget(lbl)
        header.addStretch()
        header.addWidget(self._btn_clear)
        layout.addLayout(header)

        self._text = QTextEdit()
        self._text.setReadOnly(True)
        self._text.setStyleSheet("""
            QTextEdit {
                background-color: #080E18;
                color: #CCCCCC;
                border: 1px solid #1A2A3A;
                border-radius: 3px;
                font-family: monospace;
                font-size: 11px;
            }
        """)
        layout.addWidget(self._text)

        self._btn_clear.clicked.connect(self._text.clear)

    @Slot(int, str)
    def append_log(self, level: int, message: str) -> None:
        """Append a log line with appropriate color. Thread-safe via Qt slot."""
        color = LEVEL_COLORS.get(level, "#CCCCCC")
        # Escape HTML
        escaped = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html = f'<span style="color:{color};">{escaped}</span>'

        cursor = self._text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._text.setTextCursor(cursor)
        self._text.insertHtml(html + "<br>")

        # Trim to MAX_LOG_LINES
        doc = self._text.document()
        while doc.blockCount() > MAX_LOG_LINES:
            cursor = QTextCursor(doc.begin())
            cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            cursor.removeSelectedText()
            cursor.deleteChar()

        # Auto-scroll
        self._text.ensureCursorVisible()

    @Slot(str)
    def append_ffmpeg_log(self, line: str) -> None:
        """Append a raw FFmpeg log line (DEBUG level)."""
        if line.strip():
            self.append_log(logging.DEBUG, f"[ffmpeg] {line}")
