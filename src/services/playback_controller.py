"""
PlaybackController — wraps python-mpv for local playback.

Responsibilities:
  - Load and play media items
  - Pause / resume / stop
  - Track position and duration
  - Emit Qt signals on state changes and events
  - Embed video in a Qt widget via wid property

mpv events are delivered on mpv's event thread.
We re-emit them as Qt signals (thread-safe) so UI updates happen on Qt thread.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal, QTimer

logger = logging.getLogger(__name__)

try:
    import mpv as _mpv
    MPV_AVAILABLE = True
except ImportError:
    MPV_AVAILABLE = False
    logger.warning("python-mpv not available — playback preview disabled")


class PlaybackController(QObject):
    """
    Controls local playback via libmpv.

    Signals (all emitted on Qt main thread via queued connections):
      media_started(media_id)          — playback confirmed started
      media_finished(media_id)         — playback ended naturally
      media_error(media_id, message)   — playback failed
      position_changed(seconds)        — current position update
      duration_changed(seconds)        — duration resolved
      playback_paused()
      playback_resumed()
    """

    media_started = Signal(str)          # media_id
    media_finished = Signal(str)         # media_id
    media_error = Signal(str, str)       # media_id, message
    position_changed = Signal(float)
    duration_changed = Signal(float)
    playback_paused = Signal()
    playback_resumed = Signal()
    # Internal signal: lets mpv thread safely stop the Qt timer on the main thread
    _request_timer_stop = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._player: Optional[object] = None   # mpv.MPV instance
        self._current_media_id: str = ""
        self._wid: Optional[int] = None
        self._lightweight: bool = False

        # Timer to poll position (mpv observe_property has threading edge cases)
        self._position_timer = QTimer(self)
        self._position_timer.setInterval(500)  # 500ms
        self._position_timer.timeout.connect(self._poll_position)
        # Cross-thread timer stop: mpv thread → Qt main thread
        self._request_timer_stop.connect(self._position_timer.stop)

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def set_window_id(self, wid: int) -> None:
        """Set the native window ID for video embedding. Must be called before play()."""
        self._wid = wid
        if self._player is not None:
            try:
                self._player.wid = str(wid)
            except Exception as exc:
                logger.warning("Failed to set mpv wid: %s", exc)

    def set_lightweight_mode(self, enabled: bool) -> None:
        self._lightweight = enabled

    def set_volume(self, volume: int) -> None:
        """Set volume 0-100."""
        if self._player:
            try:
                self._player.volume = max(0, min(100, volume))
            except Exception:
                pass

    def set_muted(self, muted: bool) -> None:
        if self._player:
            try:
                self._player.mute = muted
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Playback commands
    # ------------------------------------------------------------------

    def play(self, media_id: str, path: Path, volume: int = 80, muted: bool = False) -> None:
        """Load and start playing a media file."""
        if not MPV_AVAILABLE:
            logger.warning("mpv not available, cannot play")
            self.media_error.emit(media_id, "mpv not available")
            return

        self._current_media_id = media_id
        self._ensure_player(volume, muted)

        try:
            self._player.play(str(path))
            self._position_timer.start()
            logger.info("PlaybackController: playing '%s'", path.name)
        except Exception as exc:
            logger.error("PlaybackController: play error: %s", exc)
            self.media_error.emit(media_id, str(exc))

    def pause(self) -> None:
        if self._player:
            try:
                self._player.pause = True
                self.playback_paused.emit()
            except Exception as exc:
                logger.warning("PlaybackController: pause error: %s", exc)

    def resume(self) -> None:
        if self._player:
            try:
                self._player.pause = False
                self.playback_resumed.emit()
            except Exception as exc:
                logger.warning("PlaybackController: resume error: %s", exc)

    def stop(self) -> None:
        self._position_timer.stop()
        if self._player:
            try:
                self._player.stop()
            except Exception as exc:
                logger.warning("PlaybackController: stop error: %s", exc)

    def seek(self, seconds: float) -> None:
        if self._player:
            try:
                self._player.seek(seconds, reference="absolute")
            except Exception:
                pass

    @property
    def position(self) -> float:
        if self._player:
            try:
                pos = self._player.time_pos
                return float(pos) if pos is not None else 0.0
            except Exception:
                pass
        return 0.0

    @property
    def duration(self) -> float:
        if self._player:
            try:
                dur = self._player.duration
                return float(dur) if dur is not None else 0.0
            except Exception:
                pass
        return 0.0

    @property
    def is_paused(self) -> bool:
        if self._player:
            try:
                return bool(self._player.pause)
            except Exception:
                pass
        return False

    def shutdown(self) -> None:
        """Release mpv resources on application exit."""
        self._position_timer.stop()
        if self._player:
            try:
                self._player.quit(0)
            except Exception:
                pass
            self._player = None

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _ensure_player(self, volume: int, muted: bool) -> None:
        """Create mpv instance if not existing."""
        if self._player is not None:
            return
        if not MPV_AVAILABLE:
            return

        # libmpv requires LC_NUMERIC=C — crashes with a segfault on non-C locales
        import locale
        locale.setlocale(locale.LC_NUMERIC, "C")

        opts: dict = {
            "volume": volume,
            "mute": muted,
            "log_handler": self._mpv_log,
            "loglevel": "warn",
        }
        if self._wid is not None:
            opts["wid"] = str(self._wid)

        if self._lightweight:
            opts["vo"] = "x11"
            opts["hwdec"] = "no"
        else:
            opts["vo"] = "gpu"
            opts["hwdec"] = "auto-safe"

        try:
            self._player = _mpv.MPV(**opts)
            self._player.observe_property("duration", self._on_duration)

            # Use string-based event callbacks — more reliable than numeric IDs
            # across mpv versions (libmpv: START_FILE=6, END_FILE=7)
            @self._player.event_callback("start-file")
            def _on_start(event):
                logger.debug("PlaybackController: start-file event")
                self.media_started.emit(self._current_media_id)

            @self._player.event_callback("end-file")
            def _on_end(event):
                # Reason codes: 0=eof, 1=stop, 2=quit, 3=error, 4=redirect
                try:
                    ev = event.get("event", {}) if isinstance(event, dict) else {}
                    reason = ev.get("reason", 0) if isinstance(ev, dict) else getattr(ev, "reason", 0)
                except Exception:
                    reason = 0

                if reason == 0:   # EOF — natural end
                    logger.info("PlaybackController: media ended naturally")
                    self._request_timer_stop.emit()   # thread-safe stop
                    self.media_finished.emit(self._current_media_id)
                elif reason == 3:  # Error
                    err_code = ev.get("error", "") if isinstance(ev, dict) else ""
                    logger.error("PlaybackController: media error (code %s)", err_code)
                    self._request_timer_stop.emit()
                    self.media_error.emit(self._current_media_id, f"playback error (code {err_code})")
                # reason 1=stop, 2=quit, 4=redirect: user-initiated or internal — ignore

        except Exception as exc:
            logger.error("PlaybackController: failed to create mpv instance: %s", exc)
            self._player = None

    def _on_duration(self, name: str, value) -> None:
        if value is not None:
            self.duration_changed.emit(float(value))

    def _mpv_log(self, level: str, component: str, message: str) -> None:
        lvl = logging.WARNING if level in ("warn", "error", "fatal") else logging.DEBUG
        logger.log(lvl, "mpv [%s] %s: %s", level, component, message.rstrip())

    def _poll_position(self) -> None:
        """Called by QTimer on main thread to emit position updates."""
        if self._player:
            try:
                pos = self._player.time_pos
                if pos is not None:
                    self.position_changed.emit(float(pos))
            except Exception:
                pass
