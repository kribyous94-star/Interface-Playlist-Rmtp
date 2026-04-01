"""
TransportControlsWidget — play/pause, stop, prev, next, seek bar, volume.

All actions are emitted as signals. No business logic here.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from src.core.state_machine import PlaybackState
from src.utils.helpers import format_seconds

logger = logging.getLogger(__name__)


class _SeekSlider(QSlider):
    """
    Seek slider that jumps directly to the clicked position.

    Default QSlider moves by page steps on trough click.
    This override calculates the ratio from click X and sets value directly,
    which is the expected behavior for a media seek bar.
    """

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            ratio = event.position().x() / max(self.width(), 1)
            ratio = max(0.0, min(1.0, ratio))
            self.setValue(int(ratio * self.maximum()))
        super().mousePressEvent(event)


_BTN_STYLE = """
QPushButton {
    background-color: #1A2A3A;
    color: #E0E0E0;
    border: 1px solid #2A3A5A;
    border-radius: 4px;
    padding: 6px 14px;
    font-size: 14px;
    min-width: 40px;
}
QPushButton:hover { background-color: #2A3A5A; }
QPushButton:pressed { background-color: #0A1A2A; }
QPushButton:disabled { color: #444444; border-color: #1A2A3A; }
"""


class TransportControlsWidget(QWidget):
    """
    Bottom transport bar.

    Signals:
      play_pause_clicked()
      stop_clicked()
      next_clicked()
      previous_clicked()
      seek_requested(seconds: float)
      volume_changed(value: int)       0-100
      mute_toggled(muted: bool)
    """

    play_pause_clicked = Signal()
    stop_clicked = Signal()
    next_clicked = Signal()
    previous_clicked = Signal()
    seek_requested = Signal(float)
    volume_changed = Signal(int)
    mute_toggled = Signal(bool)
    stream_from_here_clicked = Signal()  # "Stream from here" — sync RTMP to current position

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._duration: float = 0.0
        self._seeking: bool = False  # True while user drags slider
        self._setup_ui()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 8)
        layout.setSpacing(4)

        # Seek bar row
        seek_row = QHBoxLayout()
        self._lbl_pos = QLabel("0:00")
        self._lbl_pos.setMinimumWidth(45)
        self._lbl_pos.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._lbl_pos.setStyleSheet("color: #AAAAAA; font-size: 11px;")

        self._seek_slider = _SeekSlider(Qt.Orientation.Horizontal)
        self._seek_slider.setRange(0, 1000)
        self._seek_slider.setValue(0)
        self._seek_slider.setEnabled(False)
        self._seek_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                height: 4px; background: #1A2A3A; border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #00C8FF; border-radius: 2px;
            }
            QSlider::handle:horizontal {
                width: 12px; height: 12px; margin: -4px 0;
                background: #FFFFFF; border-radius: 6px;
            }
        """)

        self._lbl_dur = QLabel("0:00")
        self._lbl_dur.setMinimumWidth(45)
        self._lbl_dur.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._lbl_dur.setStyleSheet("color: #AAAAAA; font-size: 11px;")

        self._btn_stream_here = QPushButton("▲ Flux ici")
        self._btn_stream_here.setToolTip(
            "Redémarre le flux RTMP depuis cette position\n"
            "(la lecture locale et le flux sont indépendants)"
        )
        self._btn_stream_here.setEnabled(False)
        self._btn_stream_here.setFixedHeight(22)
        self._btn_stream_here.setStyleSheet("""
            QPushButton {
                background-color: #0A1A2A;
                color: #00C8FF;
                border: 1px solid #00608A;
                border-radius: 3px;
                padding: 0px 8px;
                font-size: 11px;
            }
            QPushButton:hover:enabled { background-color: #0D2A40; border-color: #00C8FF; }
            QPushButton:pressed:enabled { background-color: #051018; }
            QPushButton:disabled { color: #2A4A5A; border-color: #1A2A3A; }
        """)

        seek_row.addWidget(self._lbl_pos)
        seek_row.addWidget(self._seek_slider)
        seek_row.addWidget(self._lbl_dur)
        seek_row.addSpacing(6)
        seek_row.addWidget(self._btn_stream_here)
        layout.addLayout(seek_row)

        # Buttons row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self._btn_prev = QPushButton("⏮")
        self._btn_play = QPushButton("▶")
        self._btn_stop = QPushButton("⏹")
        self._btn_next = QPushButton("⏭")

        for btn in (self._btn_prev, self._btn_play, self._btn_stop, self._btn_next):
            btn.setStyleSheet(_BTN_STYLE)
            btn.setFixedHeight(36)

        self._btn_play.setFixedWidth(60)

        # Volume
        self._btn_mute = QPushButton("🔊")
        self._btn_mute.setStyleSheet(_BTN_STYLE)
        self._btn_mute.setFixedHeight(36)
        self._btn_mute.setFixedWidth(36)
        self._btn_mute.setCheckable(True)

        self._vol_slider = QSlider(Qt.Orientation.Horizontal)
        self._vol_slider.setRange(0, 100)
        self._vol_slider.setValue(80)
        self._vol_slider.setFixedWidth(90)
        self._vol_slider.setStyleSheet("""
            QSlider::groove:horizontal { height: 4px; background: #1A2A3A; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: #44AAFF; border-radius: 2px; }
            QSlider::handle:horizontal {
                width: 10px; height: 10px; margin: -3px 0;
                background: #AAAAAA; border-radius: 5px;
            }
        """)

        btn_row.addStretch()
        btn_row.addWidget(self._btn_prev)
        btn_row.addWidget(self._btn_play)
        btn_row.addWidget(self._btn_stop)
        btn_row.addWidget(self._btn_next)
        btn_row.addStretch()
        btn_row.addWidget(self._btn_mute)
        btn_row.addWidget(self._vol_slider)

        layout.addLayout(btn_row)

        # Connect
        self._btn_play.clicked.connect(self.play_pause_clicked)
        self._btn_stop.clicked.connect(self.stop_clicked)
        self._btn_prev.clicked.connect(self.previous_clicked)
        self._btn_next.clicked.connect(self.next_clicked)
        self._btn_mute.toggled.connect(self._on_mute_toggled)
        self._vol_slider.valueChanged.connect(self.volume_changed)
        self._seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self._seek_slider.sliderReleased.connect(self._on_seek_released)
        self._btn_stream_here.clicked.connect(self.stream_from_here_clicked)

    # ------------------------------------------------------------------
    # Public update API (called by MainWindow from AppController signals)
    # ------------------------------------------------------------------

    def update_playback_state(self, state: PlaybackState) -> None:
        if state == PlaybackState.PLAYING:
            self._btn_play.setText("⏸")
            self._btn_stop.setEnabled(True)
            self._seek_slider.setEnabled(True)
        elif state == PlaybackState.PAUSED:
            self._btn_play.setText("▶")
            self._seek_slider.setEnabled(True)
        elif state in (PlaybackState.IDLE, PlaybackState.STOPPED, PlaybackState.ENDED):
            self._btn_play.setText("▶")
            self._btn_stop.setEnabled(False)
            self._seek_slider.setEnabled(False)
            self._seek_slider.setValue(0)
            self._lbl_pos.setText("0:00")
        elif state == PlaybackState.LOADING:
            self._btn_play.setText("…")

    def update_position(self, seconds: float) -> None:
        if self._seeking:
            return
        self._lbl_pos.setText(format_seconds(seconds))
        if self._duration > 0:
            val = int((seconds / self._duration) * 1000)
            self._seek_slider.setValue(min(val, 1000))

    def update_duration(self, seconds: float) -> None:
        self._duration = seconds
        self._lbl_dur.setText(format_seconds(seconds))

    def set_stream_active(self, active: bool) -> None:
        """Enable/disable the 'Stream from here' button based on stream state."""
        self._btn_stream_here.setEnabled(active)

    def set_volume(self, value: int) -> None:
        self._vol_slider.blockSignals(True)
        self._vol_slider.setValue(value)
        self._vol_slider.blockSignals(False)

    def set_muted(self, muted: bool) -> None:
        self._btn_mute.blockSignals(True)
        self._btn_mute.setChecked(muted)
        self._btn_mute.setText("🔇" if muted else "🔊")
        self._btn_mute.blockSignals(False)

    # ------------------------------------------------------------------
    # Internal handlers
    # ------------------------------------------------------------------

    def _on_seek_pressed(self) -> None:
        self._seeking = True

    def _on_seek_released(self) -> None:
        self._seeking = False
        if self._duration > 0:
            target = (self._seek_slider.value() / 1000) * self._duration
            self.seek_requested.emit(target)

    def _on_mute_toggled(self, checked: bool) -> None:
        self._btn_mute.setText("🔇" if checked else "🔊")
        self.mute_toggled.emit(checked)
