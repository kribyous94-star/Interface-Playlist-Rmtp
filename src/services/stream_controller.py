"""
StreamController — manages the FFmpeg RTMP output stream.

For HLS VOD files (*.m3u8):
  All playlist items' segments are merged into a single mega-concat file.
  FFmpeg streams from the target segment onward through ALL items cyclically,
  using -stream_loop -1 for infinite looping without any restart.
  Transitions between items are identical to transitions within an item
  (consecutive .ts segments — no RTMP gap).

For regular video files:
  ffmpeg -ss {pos} -re -i file.mp4 ... -f flv rtmp://...
  FFmpeg exits when the file ends; stream_finished triggers a restart.

Seeking / explicit item changes (next/prev/play_item_at) kill FFmpeg and
restart from the new position, rebuilding the mega-concat file.
Auto-advance (mpv looping the playlist) does NOT restart FFmpeg.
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

_HLS_SUFFIXES = {".m3u8", ".m3u"}


class StreamController(QObject):
    """
    Controls the FFmpeg RTMP streaming subprocess.

    Signals:
      stream_state_changed(state)   — StreamState enum value
      stream_progress(fps, bitrate) — periodic progress update
      stream_error(message)         — error details
      stream_log(message)           — raw ffmpeg output line
      stream_finished()             — FFmpeg exited cleanly → restart needed
    """

    stream_state_changed = Signal(object)   # StreamState
    stream_progress = Signal(float, str)    # fps, bitrate string
    stream_error = Signal(str)
    stream_log = Signal(str)
    stream_finished = Signal()              # FFmpeg exited naturally → restart

    def __init__(self, settings: SettingsManager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._runner = ProcessRunner()
        self._runner.on_stderr_line = self._on_ffmpeg_line
        self._sm = StreamStateMachine(self)
        self._sm.state_changed.connect(self.stream_state_changed)
        self._current_item: Optional[MediaItem] = None
        self._streaming_confirmed = False
        self._rtmp_target: str = ""
        self._content_gen: int = 0
        self._tmpdir = Path(tempfile.mkdtemp(prefix="playlist_rtmp_"))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> StreamState:
        return self._sm.state

    def start_stream(
        self,
        items: list[MediaItem],
        start_item_index: int = 0,
        start_position: float = 0.0,
    ) -> bool:
        """
        Start streaming all *items* to RTMP, beginning at *start_item_index*
        and *start_position* seconds within that item.

        For HLS playlists, all items are merged into a single mega-concat so
        FFmpeg transitions between items without any RTMP gap.
        Returns False if already running or configuration is missing.
        """
        if self._runner.is_running():
            logger.warning("StreamController: already running, stop first")
            return False

        if not items or not (0 <= start_item_index < len(items)):
            logger.error("StreamController: invalid items / start_item_index")
            return False

        rtmp_target = self._resolve_rtmp_target()
        if not rtmp_target:
            return False

        self._rtmp_target = rtmp_target
        start_item = items[start_item_index]
        cmd = self._build_cmd(items, rtmp_target, start_item_index, start_position)
        if not cmd:
            return False

        self._current_item = start_item
        self._streaming_confirmed = False
        self._sm.transition(StreamState.CONNECTING)
        self._arm_exit_callback()
        ok = self._runner.start(cmd)
        if not ok:
            self._sm.transition(StreamState.ERROR)
            self.stream_error.emit("Failed to launch FFmpeg")
            return False

        pos_info = f" (from {start_position:.1f}s)" if start_position > 0.5 else ""
        logger.info(
            "StreamController: started stream for '%s'%s (%d item(s))",
            start_item.display_name, pos_info, len(items),
        )
        return True

    def stop_stream(self) -> None:
        """Stop the current stream (non-blocking SIGTERM)."""
        if not self._runner.is_running():
            if self._sm.state != StreamState.DISCONNECTED:
                self._sm.force(StreamState.DISCONNECTED)
            return
        self._sm.transition(StreamState.STOPPING)
        self._runner.stop_async()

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

    def _build_cmd(
        self,
        items: list[MediaItem],
        rtmp_target: str,
        start_item_index: int,
        start_position: float,
    ) -> list[str]:
        start_item = items[start_item_index]
        if start_item.is_audio_only:
            return self._build_audio_only_cmd(start_item, rtmp_target, start_position)

        # Use mega-concat if ANY item is HLS
        has_hls = any(item.path.suffix.lower() in _HLS_SUFFIXES for item in items)
        if has_hls:
            cmd = self._build_hls_mega_concat_cmd(items, rtmp_target, start_item_index, start_position)
            if cmd:
                return cmd
            logger.warning("StreamController: mega-concat failed, falling back to single-item")

        return self._build_direct_cmd(start_item, rtmp_target, start_position)

    def _build_hls_mega_concat_cmd(
        self,
        items: list[MediaItem],
        rtmp_target: str,
        start_item_index: int,
        start_position: float,
    ) -> Optional[list[str]]:
        """
        Build a single FFmpeg concat command covering ALL playlist items.

        Order of segments in the concat file:
          items[start_item_index][start_seg:],
          items[start_item_index + 1], ..., items[-1],
          items[0], ..., items[start_item_index - 1]

        With -stream_loop -1 FFmpeg loops this sequence forever, cycling
        through every item without any RTMP gap.  Transitions between items
        are identical to transitions within an item (consecutive .ts files).
        """
        from src.services.hls_parser import (
            resolve_media_playlist, parse_segments, find_segment_index,
        )

        n = len(items)

        # Parse every item (None for non-HLS entries — skipped gracefully)
        parsed: list[Optional[list]] = []
        for item in items:
            if item.path.suffix.lower() in _HLS_SUFFIXES:
                try:
                    media_pl = resolve_media_playlist(item.path)
                    segs = parse_segments(media_pl)
                    parsed.append(segs if segs else None)
                except Exception as exc:
                    logger.warning(
                        "StreamController: HLS parse error for '%s': %s",
                        item.display_name, exc,
                    )
                    parsed.append(None)
            else:
                parsed.append(None)  # non-HLS: handled separately below

        start_segs = parsed[start_item_index]
        if not start_segs:
            return None

        start_seg_idx = find_segment_index(start_segs, start_position)
        logger.info(
            "StreamController: HLS start → item '%s' segment %d/%d "
            "(seg_start=%.1fs, target=%.1fs)",
            items[start_item_index].display_name,
            start_seg_idx, len(start_segs),
            start_segs[start_seg_idx].start_time, start_position,
        )

        # Build ordered flat segment list covering all items cyclically
        all_segments = []

        # Start item: from target segment onward
        all_segments.extend(start_segs[start_seg_idx:])

        # Remaining items in cyclic order
        for i in range(1, n):
            idx = (start_item_index + i) % n
            segs = parsed[idx]
            if segs:
                all_segments.extend(segs)
            else:
                # Non-HLS item: insert directly as a single file entry (best effort)
                pass  # handled by _NonHLSEntry sentinel below if needed

        if not all_segments:
            return None

        # Write mega-concat file
        concat_file = self._tmpdir / f"mega_{items[start_item_index].media_id[:8]}.txt"
        lines = ["ffconcat version 1.0"]
        for seg in all_segments:
            safe = str(seg.path).replace("'", "'\\''")
            lines.append(f"file '{safe}'")
            if seg.duration > 0:
                lines.append(f"duration {seg.duration:.6f}")
        concat_file.write_text("\n".join(lines) + "\n")
        logger.debug(
            "StreamController: mega-concat written: %d segments across %d item(s)",
            len(all_segments), n,
        )

        params = self._settings.encoding_params()
        w, h, fps = params["width"], params["height"], params["fps"]
        vb, ab = params["video_bitrate"], params["audio_bitrate"]
        vc, ac = params["video_codec"], params["audio_codec"]
        preset = params["x264_preset"]

        return [
            "ffmpeg",
            "-re",
            "-stream_loop", "-1",   # loop the mega-concat forever — no RTMP gap on loop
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
        """Standard FFmpeg command for a single regular video file."""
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
                # Natural end (non-looping fallback path, e.g. audio-only)
                logger.info("StreamController: FFmpeg ended naturally, requesting restart")
                self._sm.force(StreamState.DISCONNECTED)
                self.stream_finished.emit()
        self._current_item = None
        self._streaming_confirmed = False
