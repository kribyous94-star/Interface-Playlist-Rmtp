"""
AppController — main orchestrator.

Connects PlaylistModel, PlaybackController, StreamController, and MediaProbeService.
Responds to UI actions and service events, coordinates state transitions.

This is the "brain" of the application.
It holds no UI logic — only business rules and coordination.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from src.core.state_machine import (
    PlaybackState,
    PlaybackStateMachine,
    StreamState,
    StreamStateMachine,
)
from src.models.media_item import MediaItem, MediaStatus, MediaType
from src.models.playlist import PlaylistModel
from src.services.media_probe import MediaProbeService, ProbeResult
from src.services.playback_controller import PlaybackController
from src.services.settings_manager import SettingsManager
from src.services.stream_controller import StreamController

logger = logging.getLogger(__name__)


class AppController(QObject):
    """
    Central coordinator.

    Emits signals consumed by MainWindow and its children.
    All state changes flow through here.
    """

    # Signals forwarded to UI
    playback_state_changed = Signal(object)         # PlaybackState
    stream_state_changed = Signal(object)           # StreamState
    current_item_changed = Signal(object)           # Optional[MediaItem]
    position_changed = Signal(float)
    duration_changed = Signal(float)
    stream_progress = Signal(float, str)            # fps, bitrate
    stream_log = Signal(str)
    error_message = Signal(str)                     # Generic error for status bar

    def __init__(
        self,
        playlist: PlaylistModel,
        playback: PlaybackController,
        stream: StreamController,
        probe: MediaProbeService,
        settings: SettingsManager,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.playlist = playlist
        self.playback = playback
        self.stream = stream
        self.probe = probe
        self.settings = settings

        self._playback_sm = PlaybackStateMachine(self)
        self._auto_advance_pending = False

        self._wire_signals()

    # ------------------------------------------------------------------
    # Wiring
    # ------------------------------------------------------------------

    def _wire_signals(self) -> None:
        # Playback events
        self.playback.media_started.connect(self._on_media_started)
        self.playback.media_finished.connect(self._on_media_finished)
        self.playback.media_error.connect(self._on_media_error)
        self.playback.position_changed.connect(self.position_changed)
        self.playback.duration_changed.connect(self.duration_changed)

        # Stream events
        self.stream.stream_state_changed.connect(self._on_stream_state_changed)
        self.stream.stream_error.connect(self._on_stream_error)
        self.stream.stream_finished.connect(self._on_stream_finished)
        self.stream.stream_progress.connect(self.stream_progress)
        self.stream.stream_log.connect(self.stream_log)

        # Probe events
        self.probe.probe_done.connect(self._on_probe_done)

        # State machine
        self._playback_sm.state_changed.connect(self.playback_state_changed)

        # Playlist
        self.playlist.current_index_changed.connect(self._on_current_index_changed)

    # ------------------------------------------------------------------
    # Playback commands (called by UI)
    # ------------------------------------------------------------------

    @Slot()
    def play_or_pause(self) -> None:
        """Toggle play/pause. If nothing is loaded, start from beginning."""
        state = self._playback_sm.state
        if state == PlaybackState.PLAYING:
            self.playback.pause()
            self._playback_sm.transition(PlaybackState.PAUSED)
        elif state == PlaybackState.PAUSED:
            self.playback.resume()
            self._playback_sm.transition(PlaybackState.PLAYING)
        elif state in (PlaybackState.IDLE, PlaybackState.STOPPED, PlaybackState.ENDED, PlaybackState.ERROR):
            # Start from first item if no current
            if self.playlist.current_index < 0 and not self.playlist.is_empty():
                self.playlist.set_current_index(0)
            elif self.playlist.current_item:
                self._load_and_play(self.playlist.current_item)

    @Slot()
    def stop(self) -> None:
        if self._playback_sm.state in (PlaybackState.PLAYING, PlaybackState.PAUSED, PlaybackState.LOADING):
            self.playback.stop()
            if not self._playback_sm.transition(PlaybackState.STOPPED):
                self._playback_sm.force(PlaybackState.STOPPED)
            logger.info("AppController: stopped")

    @Slot()
    def next_item(self) -> None:
        """Skip to next playlist item (local preview only — stream is unaffected)."""
        state = self._playback_sm.state
        if state == PlaybackState.LOADING:
            self._auto_advance_pending = True
            return
        if self._playback_sm.is_active():
            self.playback.stop()
            self._playback_sm.transition(PlaybackState.STOPPED)
        self._advance_to_next(skip=True)

    @Slot()
    def previous_item(self) -> None:
        """Go to previous item in history (local preview only — stream is unaffected)."""
        prev_idx = self.playlist.previous_index()
        if prev_idx >= 0:
            self.playback.stop()
            if not self._playback_sm.transition(PlaybackState.STOPPED):
                self._playback_sm.force(PlaybackState.STOPPED)
            self.playlist.set_current_index(prev_idx)
            logger.info("AppController: going to previous item (index %d)", prev_idx)
        else:
            self.seek_to(0.0)
            logger.info("AppController: no previous, restarted current")

    @Slot(int)
    def play_item_at(self, index: int) -> None:
        """Directly play item at given playlist index (local preview only — stream is unaffected)."""
        if not (0 <= index < len(self.playlist)):
            return
        self.playback.stop()
        self._playback_sm.transition(PlaybackState.STOPPED)
        self.playlist.set_current_index(index)

    # ------------------------------------------------------------------
    # Playlist commands (called by UI)
    # ------------------------------------------------------------------

    def add_files(self, paths: list[Path]) -> None:
        items = []
        for p in paths:
            if not p.exists():
                logger.warning("File not found: %s", p)
                continue
            item = MediaItem(path=p)
            items.append(item)
            self.probe.probe_async(item.media_id, p)
        self.playlist.add_items(items)

    def remove_item(self, index: int) -> None:
        item = self.playlist.item_at(index)
        if item is None:
            return
        is_current = (index == self.playlist.current_index)
        if is_current:
            logger.info("AppController: removing current item")
            self.playback.stop()
            removed = self.playlist.remove_item(index)
            # Try to play next (index is now the next item after removal)
            if not self.playlist.is_empty():
                next_idx = min(index, len(self.playlist) - 1)
                self.playlist.set_current_index(next_idx)
            else:
                self._playback_sm.transition(PlaybackState.IDLE)
                self.current_item_changed.emit(None)
        else:
            self.playlist.remove_item(index)

    def remove_selected_items(self, indices: list[int]) -> None:
        is_current_removed = self.playlist.current_index in indices
        if is_current_removed:
            self.playback.stop()
        self.playlist.remove_items(indices)
        if is_current_removed:
            if not self.playlist.is_empty():
                self.playlist.set_current_index(0)
            else:
                self._playback_sm.transition(PlaybackState.IDLE)
                self.current_item_changed.emit(None)

    # ------------------------------------------------------------------
    # Stream commands (called by UI)
    # ------------------------------------------------------------------

    @Slot()
    def start_stream(self) -> None:
        items = self.playlist.items()
        current_index = self.playlist.current_index
        if not items or current_index < 0:
            self.error_message.emit("No media loaded — cannot start stream")
            return
        # Start from the current player position so stream is in sync
        position = self.playback.position
        self.stream.start_stream(items, current_index, start_position=position)

    @Slot(float)
    def seek_to(self, seconds: float) -> None:
        """Seek local preview only. Stream is unaffected — use sync_stream_to_current_position() to sync."""
        self.playback.seek(seconds)

    @Slot()
    def stop_stream(self) -> None:
        self.stream.stop_stream()

    @Slot()
    def sync_stream_to_current_position(self) -> None:
        """
        'Stream from here' — restart the RTMP stream from the current preview position.

        Decouples stream from local playback: the user can freely scrub/switch
        items in the preview, then click this to commit that position to the stream.
        The stream's mega-concat is rebuilt from that item/position onward.
        """
        items = self.playlist.items()
        current_index = self.playlist.current_index
        if not items or current_index < 0:
            self.error_message.emit("No media loaded — cannot sync stream")
            return
        position = self.playback.position
        logger.info(
            "AppController: sync stream → item %d '%s' at %.1fs",
            current_index, items[current_index].display_name, position,
        )
        if self.stream.is_streaming():
            self.stream.stop_stream()
            QTimer.singleShot(
                400,
                lambda i=items, idx=current_index, s=position:
                    self.stream.start_stream(i, idx, start_position=s),
            )
        else:
            self.stream.start_stream(items, current_index, start_position=position)

    # ------------------------------------------------------------------
    # Internal event handlers
    # ------------------------------------------------------------------

    @Slot(str)
    def _on_media_started(self, media_id: str) -> None:
        # Ignore stale events when already idle (e.g. after loop wrap or stop)
        if self._playback_sm.state == PlaybackState.IDLE:
            return
        self._playback_sm.transition(PlaybackState.PLAYING)
        logger.info("AppController: media started [%s]", media_id[:8])

    @Slot(str)
    def _on_media_finished(self, media_id: str) -> None:
        # Ignore stale events when idle or already advancing
        if self._playback_sm.state in (PlaybackState.IDLE, PlaybackState.STOPPED):
            return
        logger.info("AppController: media finished, auto-advancing")
        if not self._playback_sm.transition(PlaybackState.ENDED):
            return  # Forbidden transition = stale event, ignore
        self._advance_to_next(skip=False)

    @Slot(str, str)
    def _on_media_error(self, media_id: str, message: str) -> None:
        logger.error("AppController: media error [%s]: %s", media_id[:8], message)
        idx = self.playlist.index_of(media_id)
        if idx >= 0:
            self.playlist.set_status(idx, MediaStatus.ERROR)
        self._playback_sm.transition(PlaybackState.ERROR)
        self.error_message.emit(f"Media error: {message}")
        # Auto-advance past broken item
        self._advance_to_next(skip=True)

    @Slot(object)
    def _on_stream_state_changed(self, state: StreamState) -> None:
        self.stream_state_changed.emit(state)
        logger.info("AppController: stream state → %s", state.name)

    @Slot(str)
    def _on_stream_error(self, message: str) -> None:
        self.error_message.emit(f"Stream error: {message}")

    @Slot()
    def _on_stream_finished(self) -> None:
        """FFmpeg exited naturally (content exhausted) — restart from beginning.
        With -stream_loop -1 this should only happen for audio-only files or on crash."""
        items = self.playlist.items()
        current_index = self.playlist.current_index
        if not items or current_index < 0:
            return
        logger.info("AppController: stream ended naturally, restarting from 0")
        self.stream.start_stream(items, current_index, start_position=0.0)

    @Slot(object)
    def _on_probe_done(self, result: ProbeResult) -> None:
        if result.error:
            logger.warning("Probe error for %s: %s", result.path.name, result.error)
            return
        self.playlist.update_item_metadata(
            result.media_id, result.duration or 0.0,
            result.media_type, result.metadata
        )
        logger.debug("Probe done: '%s' (%.1fs, %s)", result.path.name,
                     result.duration or 0, result.media_type.value)

    @Slot(int)
    def _on_current_index_changed(self, index: int) -> None:
        item = self.playlist.item_at(index)
        self.current_item_changed.emit(item)
        if item is not None:
            self._load_and_play(item)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load_and_play(self, item: MediaItem) -> None:
        """Load item in local preview. Stream is completely independent — not touched here."""
        if not self._playback_sm.transition(PlaybackState.LOADING):
            self._playback_sm.force(PlaybackState.LOADING)
        vol = self.settings.get("volume", 80)
        muted = self.settings.get("muted", False)
        self.playback.play(item.media_id, item.path, volume=vol, muted=muted)
        logger.info("AppController: loading '%s'", item.display_name)

    def _advance_to_next(self, skip: bool) -> None:
        """
        Move to next item. Loops back to index 0 when the playlist is exhausted.
        This ensures continuous playback and predictable next/previous navigation.
        """
        if self.playlist.is_empty():
            self._go_idle()
            return
        if self.playlist.has_next():
            self.playlist.advance()
        else:
            # End of playlist → loop to first item
            logger.info("AppController: end of playlist, looping to start")
            self.playback.stop()
            if not self._playback_sm.transition(PlaybackState.STOPPED):
                self._playback_sm.force(PlaybackState.STOPPED)
            self.playlist.set_current_index(0)

    def _go_idle(self) -> None:
        """Stop playback and go to IDLE (empty playlist or explicit stop)."""
        self.playback.stop()
        if not self._playback_sm.transition(PlaybackState.IDLE):
            self._playback_sm.force(PlaybackState.IDLE)
        self.current_item_changed.emit(None)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        """Clean shutdown on application exit."""
        logger.info("AppController: shutting down")
        self.playback.stop()
        self.stream.stop_stream()
        self.stream.shutdown()
        self.settings.save()
        self.playback.shutdown()
