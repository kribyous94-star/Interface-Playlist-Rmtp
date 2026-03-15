"""
StreamSettingsWidget — RTMP configuration and stream control panel.

Displays:
  - URL + key inputs
  - Encoding profile selector (Desktop / RPi)
  - Advanced encoding parameters (collapsible)
  - Start / Stop stream buttons
  - Stream status indicator
  - Audio background image picker
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.core.state_machine import StreamState
from src.services.settings_manager import SettingsManager

logger = logging.getLogger(__name__)

_STATUS_STYLES = {
    StreamState.DISCONNECTED: "color: #888888;",
    StreamState.CONNECTING:   "color: #FFAA00;",
    StreamState.STREAMING:    "color: #44FF44;",
    StreamState.STOPPING:     "color: #FFAA00;",
    StreamState.ERROR:        "color: #FF4444;",
}

_STATUS_LABELS = {
    StreamState.DISCONNECTED: "● Offline",
    StreamState.CONNECTING:   "● Connecting…",
    StreamState.STREAMING:    "● Live",
    StreamState.STOPPING:     "● Stopping…",
    StreamState.ERROR:        "● Error",
}


class StreamSettingsWidget(QWidget):
    """
    RTMP settings and stream control.

    Signals:
      start_stream_clicked()
      stop_stream_clicked()
      settings_changed()
    """

    start_stream_clicked = Signal()
    stop_stream_clicked = Signal()
    settings_changed = Signal()

    def __init__(self, settings: SettingsManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._setup_ui()
        self._load_settings()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        # Connection group
        conn_group = QGroupBox("RTMP Connection")
        conn_group.setStyleSheet("QGroupBox { color: #AAAAAA; border: 1px solid #2A3A5A; border-radius: 4px; margin-top: 6px; } QGroupBox::title { subcontrol-origin: margin; left: 8px; }")
        conn_layout = QFormLayout(conn_group)

        self._url_edit = QLineEdit()
        self._url_edit.setPlaceholderText("rtmp://live.example.com/live")
        self._url_edit.setStyleSheet(self._input_style())
        conn_layout.addRow("Server URL:", self._url_edit)

        self._key_edit = QLineEdit()
        self._key_edit.setPlaceholderText("stream-key")
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.setStyleSheet(self._input_style())
        conn_layout.addRow("Stream Key:", self._key_edit)

        layout.addWidget(conn_group)

        # Profile selection
        profile_group = QGroupBox("Encoding Profile")
        profile_group.setStyleSheet(conn_group.styleSheet())
        profile_layout = QFormLayout(profile_group)

        self._profile_combo = QComboBox()
        self._profile_combo.addItems(["Desktop (1280×720 @ 30fps)", "Raspberry Pi (1280×720 @ 25fps)"])
        self._profile_combo.setStyleSheet("QComboBox { background: #1A2A3A; color: #E0E0E0; border: 1px solid #2A3A5A; border-radius: 3px; padding: 4px; }")
        profile_layout.addRow("Profile:", self._profile_combo)

        # Advanced: video bitrate
        self._vbitrate_edit = QLineEdit()
        self._vbitrate_edit.setStyleSheet(self._input_style())
        profile_layout.addRow("Video Bitrate:", self._vbitrate_edit)

        self._abitrate_edit = QLineEdit()
        self._abitrate_edit.setStyleSheet(self._input_style())
        profile_layout.addRow("Audio Bitrate:", self._abitrate_edit)

        self._fps_spin = QSpinBox()
        self._fps_spin.setRange(10, 60)
        self._fps_spin.setStyleSheet("QSpinBox { background: #1A2A3A; color: #E0E0E0; border: 1px solid #2A3A5A; border-radius: 3px; padding: 4px; }")
        profile_layout.addRow("FPS:", self._fps_spin)

        layout.addWidget(profile_group)

        # Audio-only background
        bg_group = QGroupBox("Audio-Only Background")
        bg_group.setStyleSheet(conn_group.styleSheet())
        bg_layout = QHBoxLayout(bg_group)
        self._bg_label = QLabel("None (black screen)")
        self._bg_label.setStyleSheet("color: #888888; font-size: 11px;")
        self._bg_btn = QPushButton("Browse…")
        self._bg_btn.setStyleSheet(self._btn_style())
        bg_layout.addWidget(self._bg_label, 1)
        bg_layout.addWidget(self._bg_btn)
        layout.addWidget(bg_group)

        # Lightweight mode
        self._lightweight_check = QCheckBox("Lightweight mode (RPi / low CPU)")
        self._lightweight_check.setStyleSheet("color: #AAAAAA;")
        layout.addWidget(self._lightweight_check)

        layout.addStretch()

        # Status + buttons
        status_row = QHBoxLayout()
        self._status_label = QLabel("● Offline")
        self._status_label.setStyleSheet(_STATUS_STYLES[StreamState.DISCONNECTED])
        self._status_label.setMinimumWidth(100)
        status_row.addWidget(self._status_label)
        status_row.addStretch()

        self._btn_start = QPushButton("▶  Start Stream")
        self._btn_stop = QPushButton("⏹  Stop Stream")
        self._btn_start.setStyleSheet(self._btn_style("#1A4A2A", "#2A6A3A"))
        self._btn_stop.setStyleSheet(self._btn_style("#4A1A1A", "#6A2A2A"))
        self._btn_stop.setEnabled(False)

        status_row.addWidget(self._btn_start)
        status_row.addWidget(self._btn_stop)
        layout.addLayout(status_row)

        # Connections
        self._btn_start.clicked.connect(self._on_start)
        self._btn_stop.clicked.connect(self._on_stop)
        self._bg_btn.clicked.connect(self._on_browse_bg)
        self._profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        self._url_edit.editingFinished.connect(self._save_settings)
        self._key_edit.editingFinished.connect(self._save_settings)
        self._vbitrate_edit.editingFinished.connect(self._save_settings)
        self._abitrate_edit.editingFinished.connect(self._save_settings)
        self._fps_spin.valueChanged.connect(self._save_settings)
        self._lightweight_check.toggled.connect(self._on_lightweight_toggled)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def update_stream_state(self, state: StreamState) -> None:
        self._status_label.setText(_STATUS_LABELS.get(state, "● Unknown"))
        self._status_label.setStyleSheet(_STATUS_STYLES.get(state, ""))
        is_live = state == StreamState.STREAMING
        is_connecting = state == StreamState.CONNECTING
        self._btn_start.setEnabled(not is_live and not is_connecting and state != StreamState.STOPPING)
        self._btn_stop.setEnabled(is_live or is_connecting)

    def update_stream_progress(self, fps: float, bitrate: str) -> None:
        if fps > 0:
            self._status_label.setText(f"● Live  {fps:.0f}fps  {bitrate}")

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _load_settings(self) -> None:
        self._url_edit.setText(self._settings.get("rtmp_url", "rtmp://"))
        self._key_edit.setText(self._settings.get("rtmp_stream_key", ""))
        is_rpi = self._settings.get("lightweight_mode", False)
        self._profile_combo.setCurrentIndex(1 if is_rpi else 0)
        self._lightweight_check.setChecked(is_rpi)
        self._update_profile_fields()
        bg = self._settings.get("audio_background_image", "")
        self._bg_label.setText(Path(bg).name if bg else "None (black screen)")

    def _update_profile_fields(self) -> None:
        p = self._settings.encoding_params()
        self._vbitrate_edit.setText(p["video_bitrate"])
        self._abitrate_edit.setText(p["audio_bitrate"])
        self._fps_spin.setValue(p["fps"])

    def _on_profile_changed(self, index: int) -> None:
        is_rpi = index == 1
        self._settings.set("lightweight_mode", is_rpi)
        self._lightweight_check.blockSignals(True)
        self._lightweight_check.setChecked(is_rpi)
        self._lightweight_check.blockSignals(False)
        self._update_profile_fields()
        self._save_settings()
        self.settings_changed.emit()

    def _on_lightweight_toggled(self, checked: bool) -> None:
        self._settings.set("lightweight_mode", checked)
        idx = 1 if checked else 0
        self._profile_combo.blockSignals(True)
        self._profile_combo.setCurrentIndex(idx)
        self._profile_combo.blockSignals(False)
        self._save_settings()
        self.settings_changed.emit()

    def _on_browse_bg(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Background Image",
            self._settings.get("last_open_dir", str(Path.home())),
            "Images (*.png *.jpg *.jpeg *.bmp *.gif)"
        )
        if path:
            self._settings.set("audio_background_image", path)
            self._bg_label.setText(Path(path).name)
            self._save_settings()

    def _save_settings(self) -> None:
        self._settings.set("rtmp_url", self._url_edit.text().strip())
        self._settings.set("rtmp_stream_key", self._key_edit.text().strip())
        p = "rpi_" if self._settings.get("lightweight_mode") else ""
        self._settings.set(f"{p}video_bitrate", self._vbitrate_edit.text().strip() or "2500k")
        self._settings.set(f"{p}audio_bitrate", self._abitrate_edit.text().strip() or "128k")
        self._settings.set(f"{p}video_fps", self._fps_spin.value())
        self._settings.save()

    def _on_start(self) -> None:
        self._save_settings()
        self.start_stream_clicked.emit()

    def _on_stop(self) -> None:
        self.stop_stream_clicked.emit()

    @staticmethod
    def _input_style() -> str:
        return "QLineEdit { background: #1A2A3A; color: #E0E0E0; border: 1px solid #2A3A5A; border-radius: 3px; padding: 4px; }"

    @staticmethod
    def _btn_style(bg: str = "#1A2A3A", hover: str = "#2A3A5A") -> str:
        return f"""
        QPushButton {{
            background-color: {bg};
            color: #E0E0E0;
            border: 1px solid #2A3A5A;
            border-radius: 4px;
            padding: 6px 14px;
        }}
        QPushButton:hover {{ background-color: {hover}; }}
        QPushButton:disabled {{ color: #444444; border-color: #111111; }}
        """
