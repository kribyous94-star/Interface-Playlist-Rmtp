"""
MediaProbeService — uses ffprobe to extract media metadata.

Runs synchronously in a background thread (via QRunnable) to avoid blocking UI.
Emits a Qt signal when probe completes.
"""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from src.models.media_item import MediaType

logger = logging.getLogger(__name__)

FFPROBE_TIMEOUT = 20  # seconds (HLS playlists need more time to parse segments)


class ProbeResult:
    __slots__ = ("media_id", "path", "duration", "media_type", "metadata", "error")

    def __init__(
        self,
        media_id: str,
        path: Path,
        duration: Optional[float],
        media_type: MediaType,
        metadata: dict,
        error: Optional[str] = None,
    ) -> None:
        self.media_id = media_id
        self.path = path
        self.duration = duration
        self.media_type = media_type
        self.metadata = metadata
        self.error = error


class _ProbeSignals(QObject):
    probe_done = Signal(object)   # ProbeResult


class _ProbeTask(QRunnable):
    def __init__(self, media_id: str, path: Path, signals: _ProbeSignals) -> None:
        super().__init__()
        self._media_id = media_id
        self._path = path
        self._signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        result = _run_ffprobe(self._media_id, self._path)
        self._signals.probe_done.emit(result)


def _run_ffprobe(media_id: str, path: Path) -> ProbeResult:
    is_hls = path.suffix.lower() in (".m3u8", ".m3u")
    cmd = [
        "ffprobe",
        "-v", "quiet",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
    ]
    if is_hls:
        # Allow reading local .ts segment files referenced by the playlist
        cmd += ["-allowed_extensions", "ALL"]
    cmd.append(str(path))
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=FFPROBE_TIMEOUT,
            text=True,
        )
        if proc.returncode != 0:
            return ProbeResult(
                media_id, path, None, MediaType.UNKNOWN, {},
                error=f"ffprobe returned {proc.returncode}"
            )
        data = json.loads(proc.stdout)
        return _parse_ffprobe(media_id, path, data)
    except subprocess.TimeoutExpired:
        return ProbeResult(media_id, path, None, MediaType.UNKNOWN, {}, error="ffprobe timeout")
    except FileNotFoundError:
        return ProbeResult(media_id, path, None, MediaType.UNKNOWN, {}, error="ffprobe not found")
    except Exception as exc:
        return ProbeResult(media_id, path, None, MediaType.UNKNOWN, {}, error=str(exc))


def _parse_ffprobe(media_id: str, path: Path, data: dict) -> ProbeResult:
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    if has_video:
        media_type = MediaType.VIDEO
    elif has_audio:
        media_type = MediaType.AUDIO
    else:
        media_type = MediaType.UNKNOWN

    duration: Optional[float] = None
    raw_dur = fmt.get("duration")
    if raw_dur:
        try:
            duration = float(raw_dur)
        except ValueError:
            pass

    # Extract useful metadata
    tags = fmt.get("tags", {})
    metadata: dict = {
        "title": tags.get("title", ""),
        "artist": tags.get("artist", ""),
        "album": tags.get("album", ""),
        "format_name": fmt.get("format_name", ""),
    }
    # First video stream details
    for s in streams:
        if s.get("codec_type") == "video":
            metadata["video_codec"] = s.get("codec_name", "")
            metadata["width"] = s.get("width", 0)
            metadata["height"] = s.get("height", 0)
            r_fps = s.get("r_frame_rate", "")
            metadata["fps"] = r_fps
            break

    return ProbeResult(media_id, path, duration, media_type, metadata)


class MediaProbeService(QObject):
    """
    Async media prober using QThreadPool.

    Connect probe_done to receive ProbeResult objects.
    """
    probe_done = Signal(object)  # ProbeResult

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._signals = _ProbeSignals()
        self._signals.probe_done.connect(self.probe_done)
        self._pool = QThreadPool.globalInstance()

    def probe_async(self, media_id: str, path: Path) -> None:
        """Submit a probe task. Result delivered via probe_done signal."""
        task = _ProbeTask(media_id, path, self._signals)
        self._pool.start(task)

    @staticmethod
    def probe_sync(media_id: str, path: Path) -> ProbeResult:
        """Synchronous probe — use only from background threads."""
        return _run_ffprobe(media_id, path)
