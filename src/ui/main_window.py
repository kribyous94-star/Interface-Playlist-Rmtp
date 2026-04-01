"""
MainWindow — top-level application window.

Layout:
  ┌─────────────────────────────────────────────────┐
  │  [Playlist]  │  [Preview]          │  [Stream]  │
  │  Left panel  │  Center             │  Right      │
  │              │  ┌───────────────┐  │  Settings   │
  │              │  │  Preview/Info │  │             │
  │              │  └───────────────┘  │             │
  │              │  [Transport bar  ]  │             │
  ├──────────────┴─────────────────────┴────────────┤
  │  [Log panel — collapsible]                       │
  ├─────────────────────────────────────────────────┤
  │  Status bar                                      │
  └─────────────────────────────────────────────────┘

MainWindow connects AppController signals to widget update methods.
Widget signals connect to AppController slots.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QSize, Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from src.core.app_controller import AppController
from src.core.state_machine import PlaybackState, StreamState
from src.infrastructure.log_manager import get_qt_bridge
from src.models.media_item import MediaItem
from src.ui.log_panel_widget import LogPanelWidget
from src.ui.playlist_widget import PlaylistWidget
from src.ui.preview_widget import PreviewWidget
from src.ui.stream_settings_widget import StreamSettingsWidget
from src.ui.transport_controls import TransportControlsWidget
from src.utils.helpers import filter_media_files

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self._ctrl = controller
        self._setup_window()
        self._setup_ui()
        self._connect_signals()
        self._restore_settings()

    # ------------------------------------------------------------------
    # Window setup
    # ------------------------------------------------------------------

    def _setup_window(self) -> None:
        self.setWindowTitle("Playlist RTMP")
        self.setMinimumSize(900, 600)
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #0E1621;
                color: #E0E0E0;
            }
            QSplitter::handle {
                background-color: #1A2A3A;
            }
            QGroupBox {
                color: #AAAAAA;
            }
        """)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Main splitter (horizontal: playlist | center | stream)
        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.setHandleWidth(4)

        # --- Left: Playlist ---
        self._playlist_widget = PlaylistWidget(self._ctrl.playlist)
        self._playlist_widget.setMinimumWidth(220)
        main_splitter.addWidget(self._playlist_widget)

        # --- Center: Preview + Transport ---
        center_widget = QWidget()
        center_layout = QVBoxLayout(center_widget)
        center_layout.setContentsMargins(4, 4, 4, 4)
        center_layout.setSpacing(4)

        lightweight = self._ctrl.settings.get("lightweight_mode", False)
        preview_enabled = self._ctrl.settings.get("preview_enabled", True)

        self._preview = PreviewWidget(
            lightweight=(lightweight or not preview_enabled)
        )
        self._preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        center_layout.addWidget(self._preview)

        self._transport = TransportControlsWidget()
        self._transport.set_volume(self._ctrl.settings.get("volume", 80))
        self._transport.set_muted(self._ctrl.settings.get("muted", False))
        center_layout.addWidget(self._transport)

        main_splitter.addWidget(center_widget)

        # --- Right: Stream settings ---
        self._stream_settings = StreamSettingsWidget(self._ctrl.settings)
        self._stream_settings.setMinimumWidth(260)
        self._stream_settings.setMaximumWidth(340)
        main_splitter.addWidget(self._stream_settings)

        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 3)
        main_splitter.setStretchFactor(2, 1)

        outer.addWidget(main_splitter, stretch=3)

        # --- Bottom: Log panel (collapsible) ---
        log_container = QWidget()
        log_v = QVBoxLayout(log_container)
        log_v.setContentsMargins(4, 0, 4, 4)
        log_v.setSpacing(2)

        self._log_panel = LogPanelWidget()
        self._log_panel.setMaximumHeight(150)
        log_v.addWidget(self._log_panel)

        outer.addWidget(log_container, stretch=1)

        # --- Status bar ---
        self._status_bar = QStatusBar()
        self._status_bar.setStyleSheet("QStatusBar { background: #080E18; color: #888888; font-size: 11px; }")
        self.setStatusBar(self._status_bar)
        self._lbl_playback_state = QLabel("● IDLE")
        self._lbl_playback_state.setStyleSheet("color: #888888;")
        self._lbl_stream_state = QLabel("Stream: Offline")
        self._lbl_stream_state.setStyleSheet("color: #888888;")
        self._status_bar.addPermanentWidget(self._lbl_playback_state)
        self._status_bar.addPermanentWidget(self._lbl_stream_state)

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        ctrl = self._ctrl

        # AppController → UI
        ctrl.playback_state_changed.connect(self._on_playback_state)
        ctrl.stream_state_changed.connect(self._on_stream_state)
        ctrl.current_item_changed.connect(self._on_current_item)
        ctrl.position_changed.connect(self._transport.update_position)
        ctrl.duration_changed.connect(self._transport.update_duration)
        ctrl.stream_progress.connect(self._stream_settings.update_stream_progress)
        ctrl.stream_log.connect(self._log_panel.append_ffmpeg_log)
        ctrl.error_message.connect(self._on_error_message)

        # Playlist widget → controller
        self._playlist_widget.play_requested.connect(ctrl.play_item_at)
        self._playlist_widget.remove_requested.connect(ctrl.remove_item)
        self._playlist_widget.add_files_requested.connect(self._on_add_files)
        self._playlist_widget.files_dropped = self._on_files_dropped

        # Transport → controller
        self._transport.play_pause_clicked.connect(ctrl.play_or_pause)
        self._transport.stop_clicked.connect(ctrl.stop)
        self._transport.next_clicked.connect(ctrl.next_item)
        self._transport.previous_clicked.connect(ctrl.previous_item)
        self._transport.seek_requested.connect(ctrl.seek_to)
        self._transport.volume_changed.connect(self._on_volume_changed)
        self._transport.mute_toggled.connect(self._on_mute_toggled)
        self._transport.stream_from_here_clicked.connect(ctrl.sync_stream_to_current_position)

        # Stream settings → controller
        self._stream_settings.start_stream_clicked.connect(ctrl.start_stream)
        self._stream_settings.stop_stream_clicked.connect(ctrl.stop_stream)
        self._stream_settings.settings_changed.connect(self._on_stream_settings_changed)

        # Log bridge → log panel
        bridge = get_qt_bridge()
        bridge.log_emitted.connect(self._log_panel.append_log)

        # Playlist current index → scroll
        ctrl.playlist.current_index_changed.connect(self._playlist_widget.refresh_current)

        # Pass window id to playback controller (must be shown first)
        # Done in showEvent

    # ------------------------------------------------------------------
    # Slot handlers
    # ------------------------------------------------------------------

    @Slot(object)
    def _on_playback_state(self, state: PlaybackState) -> None:
        self._transport.update_playback_state(state)
        labels = {
            PlaybackState.IDLE:    ("● IDLE",    "#888888"),
            PlaybackState.LOADING: ("● LOADING", "#FFAA00"),
            PlaybackState.PLAYING: ("▶ PLAYING", "#44FF44"),
            PlaybackState.PAUSED:  ("⏸ PAUSED",  "#FFAA00"),
            PlaybackState.STOPPED: ("⏹ STOPPED", "#888888"),
            PlaybackState.ENDED:   ("⏹ ENDED",   "#888888"),
            PlaybackState.ERROR:   ("✕ ERROR",   "#FF4444"),
        }
        text, color = labels.get(state, ("?", "#888888"))
        self._lbl_playback_state.setText(text)
        self._lbl_playback_state.setStyleSheet(f"color: {color};")

    @Slot(object)
    def _on_stream_state(self, state: StreamState) -> None:
        self._stream_settings.update_stream_state(state)
        stream_labels = {
            StreamState.DISCONNECTED: ("Stream: Offline",     "#888888"),
            StreamState.CONNECTING:   ("Stream: Connecting…", "#FFAA00"),
            StreamState.STREAMING:    ("Stream: ● LIVE",      "#44FF44"),
            StreamState.STOPPING:     ("Stream: Stopping…",   "#FFAA00"),
            StreamState.ERROR:        ("Stream: ✕ ERROR",     "#FF4444"),
        }
        text, color = stream_labels.get(state, ("Stream: ?", "#888888"))
        self._lbl_stream_state.setText(text)
        self._lbl_stream_state.setStyleSheet(f"color: {color};")
        # "Stream from here" is usable whenever a stream is active (connecting or live)
        self._transport.set_stream_active(
            state in (StreamState.CONNECTING, StreamState.STREAMING)
        )

    @Slot(object)
    def _on_current_item(self, item: Optional[MediaItem]) -> None:
        if item:
            self._preview.set_current_name(item.display_name)
            self.setWindowTitle(f"Playlist RTMP — {item.display_name}")
        else:
            self._preview.set_idle()
            self.setWindowTitle("Playlist RTMP")

    @Slot(str)
    def _on_error_message(self, message: str) -> None:
        self._status_bar.showMessage(message, 5000)
        logger.warning("UI: %s", message)

    def _on_add_files(self) -> None:
        last_dir = self._ctrl.settings.get("last_open_dir", str(Path.home()))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add Media Files", last_dir,
            "Media Files (*.mp4 *.mkv *.avi *.mov *.webm *.flv *.wmv "
            "*.mp3 *.flac *.wav *.ogg *.aac *.m4a *.opus "
            "*.m3u8 *.m3u);;"
            "HLS Playlists (*.m3u8 *.m3u);;"
            "All Files (*)"
        )
        if paths:
            file_paths = [Path(p) for p in paths]
            self._ctrl.settings.set("last_open_dir", str(file_paths[0].parent))
            self._ctrl.add_files(file_paths)

    def _on_files_dropped(self, paths: list[Path]) -> None:
        self._ctrl.add_files(filter_media_files(paths))

    def _on_volume_changed(self, value: int) -> None:
        self._ctrl.settings.set("volume", value)
        self._ctrl.playback.set_volume(value)

    def _on_mute_toggled(self, muted: bool) -> None:
        self._ctrl.settings.set("muted", muted)
        self._ctrl.playback.set_muted(muted)

    def _on_stream_settings_changed(self) -> None:
        lightweight = self._ctrl.settings.get("lightweight_mode", False)
        self._preview.set_lightweight(lightweight)
        self._ctrl.playback.set_lightweight_mode(lightweight)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Pass native window ID to playback controller after window is shown
        wid = self._preview.window_id()
        self._ctrl.playback.set_window_id(wid)
        logger.debug("MainWindow: passed wid=%d to playback controller", wid)

    def closeEvent(self, event) -> None:
        logger.info("MainWindow: closing")
        self._save_window_state()
        self._ctrl.shutdown()
        event.accept()

    def _restore_settings(self) -> None:
        s = self._ctrl.settings
        x = s.get("window_x", 100)
        y = s.get("window_y", 100)
        w = s.get("window_width", 1280)
        h = s.get("window_height", 780)
        self.setGeometry(x, y, w, h)

    def _save_window_state(self) -> None:
        geo = self.geometry()
        s = self._ctrl.settings
        s.set("window_x", geo.x())
        s.set("window_y", geo.y())
        s.set("window_width", geo.width())
        s.set("window_height", geo.height())
        s.save()
