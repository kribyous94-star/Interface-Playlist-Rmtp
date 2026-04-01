"""
HLS playlist parser for local VOD streams.

Handles:
  - Master playlists (#EXT-X-STREAM-INF) → selects highest-bandwidth variant
  - Media playlists (#EXTINF) → returns ordered segment list

Only local file paths are supported (not HTTP URLs).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class HLSSegment:
    __slots__ = ("path", "duration", "start_time")

    def __init__(self, path: Path, duration: float, start_time: float) -> None:
        self.path = path
        self.duration = duration
        self.start_time = start_time  # cumulative start within the playlist

    def __repr__(self) -> str:
        return f"HLSSegment(start={self.start_time:.2f}s, dur={self.duration:.2f}s, {self.path.name})"


def resolve_media_playlist(path: Path) -> Path:
    """
    If *path* is a master playlist, return the path of the highest-bandwidth
    variant media playlist.  If it is already a media playlist, return it as-is.
    """
    try:
        text = path.read_text(errors="replace")
    except OSError as exc:
        logger.warning("HLSParser: cannot read %s: %s", path, exc)
        return path

    if "#EXT-X-STREAM-INF" not in text:
        return path  # already a media playlist

    best_bw = -1
    best_uri: Optional[str] = None
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            bw = 0
            for attr in line[len("#EXT-X-STREAM-INF:"):].split(","):
                if attr.strip().startswith("BANDWIDTH="):
                    try:
                        bw = int(attr.strip()[len("BANDWIDTH="):])
                    except ValueError:
                        pass
            if i + 1 < len(lines):
                uri = lines[i + 1].strip()
                if uri and not uri.startswith("#"):
                    if bw > best_bw:
                        best_bw = bw
                        best_uri = uri
                    i += 2
                    continue
        i += 1

    if not best_uri:
        logger.warning("HLSParser: no valid variant found in %s", path.name)
        return path

    if best_uri.startswith("/"):
        resolved = Path(best_uri)
    else:
        resolved = path.parent / best_uri

    logger.debug("HLSParser: resolved %s → %s", path.name, resolved)
    return resolved


def parse_segments(media_playlist_path: Path) -> list[HLSSegment]:
    """
    Parse a media playlist and return an ordered list of HLSSegment objects
    with absolute paths and cumulative start times.
    """
    try:
        text = media_playlist_path.read_text(errors="replace")
    except OSError as exc:
        logger.warning("HLSParser: cannot read playlist %s: %s", media_playlist_path, exc)
        return []

    base = media_playlist_path.parent
    segments: list[HLSSegment] = []
    pending_duration = 0.0
    cumulative = 0.0

    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            try:
                pending_duration = float(line[len("#EXTINF:"):].split(",")[0])
            except ValueError:
                pending_duration = 0.0
        elif line and not line.startswith("#"):
            if line.startswith("http://") or line.startswith("https://"):
                logger.warning("HLSParser: skipping remote segment (not supported): %s", line)
                cumulative += pending_duration
                pending_duration = 0.0
                continue
            seg_path = Path(line) if line.startswith("/") else base / line
            if not seg_path.exists():
                logger.warning("HLSParser: segment not found: %s", seg_path)
            segments.append(HLSSegment(seg_path, pending_duration, cumulative))
            cumulative += pending_duration
            pending_duration = 0.0

    logger.debug("HLSParser: parsed %d segments from %s (total %.1fs)",
                 len(segments), media_playlist_path.name, cumulative)
    return segments


def find_segment_index(segments: list[HLSSegment], timestamp: float) -> int:
    """
    Return the index of the segment that contains *timestamp* seconds.
    Returns 0 if timestamp is before the first segment, len-1 if past the last.
    """
    if not segments:
        return 0
    for i, seg in enumerate(segments):
        if seg.start_time + seg.duration > timestamp:
            return i
    return len(segments) - 1


def write_concat_file(segments: list[HLSSegment], start_index: int, dest: Path) -> Path:
    """
    Write an FFmpeg concat demuxer file listing segments[start_index:].
    *dest* is the output file path.  Returns *dest*.
    """
    lines = ["ffconcat version 1.0"]
    for seg in segments[start_index:]:
        # Escape single quotes in paths
        safe = str(seg.path).replace("'", "'\\''")
        lines.append(f"file '{safe}'")
        if seg.duration > 0:
            lines.append(f"duration {seg.duration:.6f}")
    dest.write_text("\n".join(lines) + "\n")
    logger.debug("HLSParser: wrote concat file with %d segments → %s",
                 len(segments) - start_index, dest.name)
    return dest
