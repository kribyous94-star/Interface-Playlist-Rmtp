"""
StreamController — manages the FFmpeg RTMP output stream.

Responsibilities:
  - Build FFmpeg command from settings and media type
  - Launch / stop FFmpeg subprocess via ProcessRunner
  - Parse FFmpeg stderr for status and errors
  - Emit Qt signals on stream state changes
  - Handle audio-only fallback (black screen or background image)

Design note:
  For V1, each media item causes a new FFmpeg process.
  This creates a ~1-2s gap in the stream on item transitions.
  True gapless streaming (V2) would use a concat filter or named pipe.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from src.core.state_machine import StreamState, StreamStateMachine
from src.infrastructure.process_runner import ProcessRunner
from src.models.media_item import MediaItem, MediaType
from src.services.settings_manager import SettingsManager

logger = logging.getLogger(__name__)

# Regex to parse ffmpeg progress lines like "frame= 100 fps= 25 ..."
_PROGRESS_RE = re.compile(r"frame=\s*(\d+).*fps=\s*([\d.]+).*bitrate=\s*([\d.]+\S+)")
_TIME_RE = re.compile(r"time=(\d+:\d+:\d+\.\d+)")


class StreamController(QObject):
    """
    Controls the FFmpeg RTMP streaming subprocess.

    Signals:
      stream_state_changed(state)       — StreamState enum value
      stream_progress(fps, bitrate)     — periodic progress update
      stream_error(message)             — error details
      stream_log(message)               — raw ffmpeg output line
    """

    stream_state_changed = Signal(object)   # StreamState
    stream_progress = Signal(float, str)    # fps, bitrate string
    stream_error = Signal(str)
    stream_log = Signal(str)

    def __init__(self, settings: SettingsManager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._runner = ProcessRunner()
        self._runner.on_stderr_line = self._on_ffmpeg_line
        self._runner.on_exit = self._on_process_exit
        self._sm = StreamStateMachine(self)
        self._sm.state_changed.connect(self.stream_state_changed)
        self._current_item: Optional[MediaItem] = None
        self._streaming_confirmed = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> StreamState:
        return self._sm.state

    def start_stream(self, item: MediaItem, start_position: float = 0.0) -> bool:
        """
        Start streaming a media item to RTMP.
        start_position: seek to this position (seconds) before streaming.
        Returns False if already streaming (call stop_stream first).
        """
        if self._runner.is_running():
            logger.warning("StreamController: already streaming, stop first")
            return False
        url = self._settings.get("rtmp_url", "")
        key = self._settings.get("rtmp_stream_key", "")
        if not url or url == "rtmp://":
            logger.error("StreamController: RTMP URL not configured")
            self.stream_error.emit("RTMP URL not configured")
            return False

        rtmp_target = f"{url.rstrip('/')}/{key}" if key else url
        cmd = self._build_ffmpeg_cmd(item, rtmp_target, start_position)
        if not cmd:
            return False

        self._current_item = item
        self._streaming_confirmed = False
        self._sm.transition(StreamState.CONNECTING)

        ok = self._runner.start(cmd)
        if not ok:
            self._sm.transition(StreamState.ERROR)
            self.stream_error.emit("Failed to launch FFmpeg")
            return False

        pos_info = f" (from {start_position:.1f}s)" if start_position > 0.5 else ""
        logger.info("StreamController: started stream for '%s'%s", item.display_name, pos_info)
        return True

    def stop_stream(self) -> None:
        """Gracefully stop the stream."""
        if not self._runner.is_running():
            if self._sm.state != StreamState.DISCONNECTED:
                self._sm.force(StreamState.DISCONNECTED)
            return
        self._sm.transition(StreamState.STOPPING)
        self._runner.stop()
        # _on_process_exit will finalize state

    def is_streaming(self) -> bool:
        return self._sm.is_streaming()

    # ------------------------------------------------------------------
    # FFmpeg command construction
    # ------------------------------------------------------------------

    def _build_ffmpeg_cmd(self, item: MediaItem, rtmp_target: str, start_position: float = 0.0) -> list[str]:
        params = self._settings.encoding_params()
        w = params["width"]
        h = params["height"]
        fps = params["fps"]
        vb = params["video_bitrate"]
        ab = params["audio_bitrate"]
        vc = params["video_codec"]
        ac = params["audio_codec"]
        preset = params["x264_preset"]
        path = str(item.path)

        if item.is_audio_only:
            return self._build_audio_only_cmd(path, rtmp_target, w, h, fps, vb, ab, ac, preset, start_position)

        is_hls = item.path.suffix.lower() in (".m3u8", ".m3u")
        # -ss before -i: fast input seek (keyframe-accurate, ~0.5s drift max)
        seek_args = ["-ss", f"{start_position:.3f}"] if (start_position > 0.5 and not is_hls) else []
        hls_args = ["-allowed_extensions", "ALL"] if is_hls else []

        cmd = [
            "ffmpeg",
            *seek_args,
            *hls_args,
            "-re",                          # Read at native frame rate
            "-i", path,
            # Video
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
            "-r", str(fps),
            "-c:v", vc,
            "-preset", preset,
            "-b:v", vb,
            "-maxrate", vb,
            "-bufsize", self._double_bitrate(vb),
            "-pix_fmt", "yuv420p",
            # Audio
            "-c:a", ac,
            "-b:a", ab,
            "-ar", "44100",
            "-ac", "2",
            # Output
            "-f", "flv",
            "-flvflags", "no_duration_filesize",
            rtmp_target,
        ]
        return cmd

    def _build_audio_only_cmd(
        self, audio_path: str, rtmp_target: str,
        w: int, h: int, fps: int, vb: str, ab: str, ac: str, preset: str,
        start_position: float = 0.0,
    ) -> list[str]:
        """Build FFmpeg command for audio-only input, adding a background video."""
        bg_image = self._settings.get("audio_background_image", "")
        assets_dir = Path(__file__).parent.parent.parent / "assets"

        seek_args = ["-ss", f"{start_position:.3f}"] if start_position > 0.5 else []

        if bg_image and Path(bg_image).exists():
            # Use user-configured background image
            cmd = [
                "ffmpeg",
                "-re",
                "-loop", "1",
                "-i", bg_image,
                *seek_args,
                "-i", audio_path,
                "-vf", f"scale={w}:{h}",
                "-r", str(fps),
                "-c:v", "libx264",
                "-preset", preset,
                "-b:v", vb,
                "-maxrate", vb,
                "-bufsize", self._double_bitrate(vb),
                "-pix_fmt", "yuv420p",
                "-c:a", ac,
                "-b:a", ab,
                "-ar", "44100",
                "-ac", "2",
                "-shortest",
                "-f", "flv",
                rtmp_target,
            ]
        else:
            # Fallback: generate black background via lavfi
            cmd = [
                "ffmpeg",
                "-re",
                "-f", "lavfi",
                "-i", f"color=c=black:s={w}x{h}:r={fps}",
                *seek_args,
                "-i", audio_path,
                "-c:v", "libx264",
                "-preset", preset,
                "-b:v", vb,
                "-maxrate", vb,
                "-bufsize", self._double_bitrate(vb),
                "-pix_fmt", "yuv420p",
                "-c:a", ac,
                "-b:a", ab,
                "-ar", "44100",
                "-ac", "2",
                "-shortest",
                "-f", "flv",
                rtmp_target,
            ]
        return cmd

    @staticmethod
    def _double_bitrate(bitrate_str: str) -> str:
        """Double a bitrate string like '2500k' → '5000k'."""
        try:
            val = int(bitrate_str.rstrip("kKmM"))
            unit = bitrate_str[-1]
            return f"{val * 2}{unit}"
        except Exception:
            return bitrate_str

    # ------------------------------------------------------------------
    # Process callbacks (called from background thread — use signals only)
    # ------------------------------------------------------------------

    def _on_ffmpeg_line(self, line: str) -> None:
        """Parse FFmpeg stderr output."""
        if not line:
            return
        self.stream_log.emit(line)

        # Detect successful connection
        if not self._streaming_confirmed and (
            "muxing overhead" in line.lower()
            or "frame=" in line
            or "Output #0" in line
        ):
            self._streaming_confirmed = True
            self._sm.transition(StreamState.STREAMING)

        # Detect errors
        if "error" in line.lower() or "failed" in line.lower():
            if "Connection refused" in line or "rtmp" in line.lower():
                logger.error("StreamController: RTMP error: %s", line)
                self.stream_error.emit(line)

        # Parse progress
        m = _PROGRESS_RE.search(line)
        if m:
            fps = float(m.group(2))
            bitrate = m.group(3)
            self.stream_progress.emit(fps, bitrate)

    def _on_process_exit(self, code: int) -> None:
        """Called from background thread when FFmpeg exits."""
        logger.info("StreamController: FFmpeg exited with code %d", code)
        current_state = self._sm.state

        if current_state == StreamState.STOPPING:
            self._sm.transition(StreamState.DISCONNECTED)
        elif current_state in (StreamState.STREAMING, StreamState.CONNECTING):
            if code != 0:
                msg = f"FFmpeg exited unexpectedly (code {code})"
                logger.error("StreamController: %s", msg)
                self._sm.transition(StreamState.ERROR)
                self.stream_error.emit(msg)
            else:
                # Normal end-of-file
                self._sm.force(StreamState.DISCONNECTED)
        self._current_item = None
        self._streaming_confirmed = False
