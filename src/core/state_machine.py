"""
State machine for playback and streaming.

States and transitions are explicit to prevent incoherent UI behavior.
"""
from __future__ import annotations

import logging
from enum import Enum, auto

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


class PlaybackState(Enum):
    IDLE = auto()       # No media loaded, nothing to play
    LOADING = auto()    # Media being prepared/probed
    PLAYING = auto()    # mpv actively playing
    PAUSED = auto()     # mpv paused (local pause, stream may send silence/black)
    STOPPED = auto()    # Explicitly stopped by user
    ENDED = auto()      # Media finished naturally → triggers auto-advance
    ERROR = auto()      # Media error → auto-advance to next


class StreamState(Enum):
    DISCONNECTED = auto()   # No stream, idle
    CONNECTING = auto()     # ffmpeg process starting, handshake in progress
    STREAMING = auto()      # Active stream confirmed
    STOPPING = auto()       # Stop requested, process terminating
    ERROR = auto()          # Stream lost or failed to start


class AppState(Enum):
    READY = auto()              # Normal operation
    BUSY = auto()               # Transient operation (loading, switching)
    ERROR_RECOVERABLE = auto()  # Non-fatal error, user can retry
    ERROR_FATAL = auto()        # Fatal error, restart required


# ---------------------------------------------------------------------------
# Allowed transitions
# ---------------------------------------------------------------------------

PLAYBACK_TRANSITIONS: dict[PlaybackState, set[PlaybackState]] = {
    PlaybackState.IDLE:     {PlaybackState.LOADING, PlaybackState.STOPPED},
    PlaybackState.LOADING:  {PlaybackState.PLAYING, PlaybackState.ERROR, PlaybackState.STOPPED},
    PlaybackState.PLAYING:  {PlaybackState.PAUSED, PlaybackState.STOPPED, PlaybackState.ENDED, PlaybackState.ERROR, PlaybackState.LOADING},
    PlaybackState.PAUSED:   {PlaybackState.PLAYING, PlaybackState.STOPPED, PlaybackState.LOADING},
    PlaybackState.STOPPED:  {PlaybackState.IDLE, PlaybackState.LOADING},
    PlaybackState.ENDED:    {PlaybackState.LOADING, PlaybackState.IDLE},
    PlaybackState.ERROR:    {PlaybackState.LOADING, PlaybackState.IDLE},
}

STREAM_TRANSITIONS: dict[StreamState, set[StreamState]] = {
    StreamState.DISCONNECTED: {StreamState.CONNECTING},
    StreamState.CONNECTING:   {StreamState.STREAMING, StreamState.ERROR, StreamState.DISCONNECTED, StreamState.STOPPING},
    StreamState.STREAMING:    {StreamState.STOPPING, StreamState.ERROR},
    StreamState.STOPPING:     {StreamState.DISCONNECTED, StreamState.ERROR},
    StreamState.ERROR:        {StreamState.DISCONNECTED, StreamState.CONNECTING},
}


class PlaybackStateMachine(QObject):
    """
    Manages playback state with guarded transitions.
    Emits state_changed signal on every valid transition.
    """
    state_changed = Signal(object)  # PlaybackState

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = PlaybackState.IDLE

    @property
    def state(self) -> PlaybackState:
        return self._state

    def transition(self, new_state: PlaybackState) -> bool:
        """
        Attempt a state transition. Returns True on success.
        Logs a warning and returns False if the transition is forbidden.
        """
        allowed = PLAYBACK_TRANSITIONS.get(self._state, set())
        if new_state not in allowed:
            logger.warning(
                "Forbidden playback transition: %s → %s",
                self._state.name, new_state.name,
            )
            return False
        logger.debug("Playback: %s → %s", self._state.name, new_state.name)
        self._state = new_state
        self.state_changed.emit(new_state)
        return True

    def is_active(self) -> bool:
        """True when media is playing or paused (i.e. an item is loaded)."""
        return self._state in (PlaybackState.PLAYING, PlaybackState.PAUSED, PlaybackState.LOADING)

    def force(self, state: PlaybackState) -> None:
        """Force a state without transition check. Use only for error recovery."""
        logger.warning("Forcing playback state to %s", state.name)
        self._state = state
        self.state_changed.emit(state)


class StreamStateMachine(QObject):
    """
    Manages streaming state with guarded transitions.
    """
    state_changed = Signal(object)  # StreamState

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = StreamState.DISCONNECTED

    @property
    def state(self) -> StreamState:
        return self._state

    def transition(self, new_state: StreamState) -> bool:
        allowed = STREAM_TRANSITIONS.get(self._state, set())
        if new_state not in allowed:
            logger.warning(
                "Forbidden stream transition: %s → %s",
                self._state.name, new_state.name,
            )
            return False
        logger.debug("Stream: %s → %s", self._state.name, new_state.name)
        self._state = new_state
        self.state_changed.emit(new_state)
        return True

    def is_streaming(self) -> bool:
        return self._state in (StreamState.STREAMING, StreamState.CONNECTING)

    def force(self, state: StreamState) -> None:
        logger.warning("Forcing stream state to %s", state.name)
        self._state = state
        self.state_changed.emit(state)
