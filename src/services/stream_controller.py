"""
StreamController — manages the FFmpeg RTMP output stream.

For regular video files:
  ffmpeg -ss {pos} -re -i file.mp4 ... -f flv rtmp://...

For HLS VOD files (*.m3u8):
  The playlist is parsed into individual .ts segments.
  FFmpeg uses the concat demuxer starting at the segment that contains
  the desired timestamp, remuxing without re-encoding when possible.
  This gives segment-accurate seeking and fast startup.

Seeking / item transitions restart FFmpeg with the correct start point.
A brief RTMP gap (< 1s) occurs during transitions; this is simpler and
more reliable than the filler approach, which suffered from race
conditions caused by FFmpeg writing progress before RTMP connects.
"""
from __future__ import annotations

import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from src.core.state_machine import StreamState, StreamStateMachine
from src.infrastructure.process_runner import ProcessRunner
from src.models.media_item import MediaItem, MediaType
from src.services.settings_manager import SettingsManager

logger = logging.getLogger(__name__)

_PROGRESS_RE = re.compile(r"frame=\s*(\d+).*fps=\s*([\d.]+).*bitrate=\s*([\d.]+\S+)")


class StreamController(QObject):
    """
    Controls the FFmpeg RTMP streaming subprocess.

    Signals:
      stream_state_changed(state)   — StreamState enum value
      stream_progress(fps, bitrate) — periodic progress update
      stream_error(message)         — error details
      stream_log(message)           — raw ffmpeg output line
    """

    stream_state_changed = Signal(object)   # StreamState
    stream_progress = Signal(float, str)    # fps, bitrate string
    stream_error = Signal(str)
    stream_log = Signal(str)
    stream_finished = Signal()              # FFmpeg exited cleanly (content ended) → restart needed

    def __init__(self, settings: SettingsManager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._runner = ProcessRunner()
        self._runner.on_stderr_line = self._on_ffmpeg_line
        # on_exit is set per-start via _arm_exit_callback() to avoid stale callbacks
        self._sm = StreamStateMachine(self)
        self._sm.state_changed.connect(self.stream_state_changed)
        self._current_item: Optional[MediaItem] = None
        self._streaming_confirmed = False
        self._rtmp_target: str = ""
        self._content_gen: int = 0  # incremented each start; old waiters self-discard
        # Temp dir for HLS concat files; cleaned up on shutdown
        self._tmpdir = Path(tempfile.mkdtemp(prefix="playlist_rtmp_"))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> StreamState:
        return self._sm.state

    def start_stream(self, item: MediaItem, start_position: float = 0.0) -> bool:
        """
        Start streaming *item* to RTMP from *start_position* seconds.
        Returns False if already running or configuration is missing.
        """
        if self._runner.is_running():
            logger.warning("StreamController: already running, stop first")
            return False

        rtmp_target = self._resolve_rtmp_target()
        if not rtmp_target:
            return False

        self._rtmp_target = rtmp_target
        cmd = self._build_cmd(item, rtmp_target, start_position)
        if not cmd:
            return False

        self._current_item = item
        self._streaming_confirmed = False
        self._sm.transition(StreamState.CONNECTING)
        self._arm_exit_callback()
        ok = self._runner.start(cmd)
        if not ok:
            self._sm.transition(StreamState.ERROR)
            self.stream_error.emit("Failed to launch FFmpeg")
            return False

        pos_info = f" (from {start_position:.1f}s)" if start_position > 0.5 else ""
        logger.info("StreamController: started stream for '%s'%s", item.display_name, pos_info)
        return True

    def stop_stream(self) -> None:
        """Stop the current stream (non-blocking SIGTERM)."""
        if not self._runner.is_running():
            if self._sm.state != StreamState.DISCONNECTED:
                self._sm.force(StreamState.DISCONNECTED)
            return
        self._sm.transition(StreamState.STOPPING)
        self._runner.stop_async()
        # SM transitions to DISCONNECTED when the process exits via _on_process_exit

    def is_streaming(self) -> bool:
        return self._sm.is_streaming()

    def shutdown(self) -> None:
        """Clean up temp files."""
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    # ------------------------------------------------------------------
    # FFmpeg command construction
    # ------------------------------------------------------------------

    def _resolve_rtmp_target(self) -> str:
        url = self._settings.get("rtmp_url", "")
        key = self._settings.get("rtmp_stream_key", "")
        if not url or url == "rtmp://":
            logger.error("StreamController: RTMP URL not configured")
            self.stream_error.emit("RTMP URL not configured")
            return ""
        return f"{url.rstrip('/')}/{key}" if key else url

    def _build_cmd(self, item: MediaItem, rtmp_target: str, start_position: float) -> list[str]:
        if item.is_audio_only:
            return self._build_audio_only_cmd(item, rtmp_target, start_position)

        is_hls = item.path.suffix.lower() in (".m3u8", ".m3u")
        if is_hls:
            cmd = self._build_hls_cmd(item, rtmp_target, start_position)
            if cmd:
                return cmd
            logger.warning("StreamController: HLS concat failed, falling back to direct input")

        return self._build_direct_cmd(item, rtmp_target, start_position)

    def _build_hls_cmd(self, item: MediaItem, rtmp_target: str, start_position: float) -> Optional[list[str]]:
        """
        Build an FFmpeg concat-demuxer command for HLS VOD.
        Resolves master → media playlist, finds the right segment, writes a
        concat list, and streams from that segment forward.
        """
        from src.services.hls_parser import (
            resolve_media_playlist, parse_segments,
            find_segment_index, write_concat_file,
        )
        try:
            media_pl = resolve_media_playlist(item.path)
            segments = parse_segments(media_pl)
            if not segments:
                return None
            start_idx = find_segment_index(segments, start_position)
            seg = segments[start_idx]
            logger.info(
                "StreamController: HLS seek → segment %d/%d (starts at %.1fs, target %.1fs)",
                start_idx, len(segments), seg.start_time, start_position,
            )
            concat_file = write_concat_file(
                segments, start_idx,
                self._tmpdir / f"concat_{item.media_id[:8]}.txt",
            )
        except Exception as exc:
            logger.error("StreamController: HLS parse error: %s", exc)
            return None

        params = self._settings.encoding_params()
        w, h, fps = params["width"], params["height"], params["fps"]
        vb, ab = params["video_bitrate"], params["audio_bitrate"]
        vc, ac = params["video_codec"], params["audio_codec"]
        preset = params["x264_preset"]

        return [
            "ffmpeg",
            "-re",            # read at native frame rate — required for RTMP
            "-stream_loop", "-1",   # loop concat forever → stream never exits naturally
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_file),
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
            "-r", str(fps),
            "-c:v", vc, "-preset", preset,
            "-b:v", vb, "-maxrate", vb, "-bufsize", self._double_bitrate(vb),
            "-pix_fmt", "yuv420p",
            "-c:a", ac, "-b:a", ab, "-ar", "44100", "-ac", "2",
            "-f", "flv", "-flvflags", "no_duration_filesize",
            rtmp_target,
        ]

    def _build_direct_cmd(self, item: MediaItem, rtmp_target: str, start_position: float) -> list[str]:
        """Standard FFmpeg command for regular video files."""
        params = self._settings.encoding_params()
        w, h, fps = params["width"], params["height"], params["fps"]
        vb, ab = params["video_bitrate"], params["audio_bitrate"]
        vc, ac = params["video_codec"], params["audio_codec"]
        preset = params["x264_preset"]
        seek_args = ["-ss", f"{start_position:.3f}"] if start_position > 0.5 else []

        return [
            "ffmpeg",
            *seek_args,
            "-re",
            "-stream_loop", "-1",   # loop forever → stream never exits naturally
            "-i", str(item.path),
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
            "-r", str(fps),
            "-c:v", vc, "-preset", preset,
            "-b:v", vb, "-maxrate", vb, "-bufsize", self._double_bitrate(vb),
            "-pix_fmt", "yuv420p",
            "-c:a", ac, "-b:a", ab, "-ar", "44100", "-ac", "2",
            "-f", "flv", "-flvflags", "no_duration_filesize",
            rtmp_target,
        ]

    def _build_audio_only_cmd(self, item: MediaItem, rtmp_target: str, start_position: float) -> list[str]:
        params = self._settings.encoding_params()
        w, h, fps = params["width"], params["height"], params["fps"]
        vb, ab = params["video_bitrate"], params["audio_bitrate"]
        ac = params["audio_codec"]
        preset = params["x264_preset"]
        path = str(item.path)
        seek_args = ["-ss", f"{start_position:.3f}"] if start_position > 0.5 else []
        bg = self._settings.get("audio_background_image", "")

        if bg and Path(bg).exists():
            return [
                "ffmpeg",
                "-re", "-loop", "1", "-i", bg,
                *seek_args, "-i", path,
                "-vf", f"scale={w}:{h}", "-r", str(fps),
                "-c:v", "libx264", "-preset", preset,
                "-b:v", vb, "-maxrate", vb, "-bufsize", self._double_bitrate(vb),
                "-pix_fmt", "yuv420p",
                "-c:a", ac, "-b:a", ab, "-ar", "44100", "-ac", "2",
                "-shortest", "-f", "flv", rtmp_target,
            ]
        return [
            "ffmpeg",
            "-re", "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={fps}",
            *seek_args, "-i", path,
            "-c:v", "libx264", "-preset", preset,
            "-b:v", vb, "-maxrate", vb, "-bufsize", self._double_bitrate(vb),
            "-pix_fmt", "yuv420p",
            "-c:a", ac, "-b:a", ab, "-ar", "44100", "-ac", "2",
            "-shortest", "-f", "flv", rtmp_target,
        ]

    @staticmethod
    def _double_bitrate(s: str) -> str:
        try:
            val = int(s.rstrip("kKmM"))
            return f"{val * 2}{s[-1]}"
        except Exception:
            return s

    # ------------------------------------------------------------------
    # Generation-stamped exit callback
    # ------------------------------------------------------------------

    def _arm_exit_callback(self) -> None:
        """
        Install a generation-stamped on_exit closure on the runner.

        ProcessRunner._waiter captures on_exit at thread-start, so each
        process permanently uses the callback set before its start() call.
        Incrementing _content_gen makes any stale closures self-discard.
        """
        self._content_gen += 1
        gen = self._content_gen
        ctrl = self

        def _on_exit(code: int) -> None:
            if ctrl._content_gen == gen:
                ctrl._on_process_exit(code)
            else:
                logger.debug(
                    "StreamController: discarding stale exit (gen %d vs %d, code %d)",
                    gen, ctrl._content_gen, code,
                )

        self._runner.on_exit = _on_exit

    # ------------------------------------------------------------------
    # Process callbacks (background threads)
    # ------------------------------------------------------------------

    def _on_ffmpeg_line(self, line: str) -> None:
        if not line:
            return
        self.stream_log.emit(line)

        if not self._streaming_confirmed and "frame=" in line:
            self._streaming_confirmed = True
            self._sm.transition(StreamState.STREAMING)

        if "error" in line.lower() or "failed" in line.lower():
            if "Connection refused" in line or "rtmp" in line.lower():
                logger.error("StreamController: RTMP error: %s", line)
                self.stream_error.emit(line)

        m = _PROGRESS_RE.search(line)
        if m:
            self.stream_progress.emit(float(m.group(2)), m.group(3))

    def _on_process_exit(self, code: int) -> None:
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
                # Natural end (content exhausted) — signal AppController to restart
                logger.info("StreamController: FFmpeg ended naturally, requesting restart")
                self._sm.force(StreamState.DISCONNECTED)
                self.stream_finished.emit()
        self._current_item = None
        self._streaming_confirmed = False
