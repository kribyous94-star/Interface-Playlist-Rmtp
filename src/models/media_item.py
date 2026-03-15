"""
MediaItem — immutable(-ish) domain model for a single playlist entry.

Status transitions:
  queued → current → played
  queued → skipped   (on explicit next without playing)
  any    → error     (on playback failure)
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Optional


class MediaType(Enum):
    VIDEO = "video"
    AUDIO = "audio"
    UNKNOWN = "unknown"


class MediaStatus(Enum):
    QUEUED = "queued"
    CURRENT = "current"
    PLAYED = "played"
    SKIPPED = "skipped"
    ERROR = "error"


@dataclass
class MediaItem:
    path: Path
    name: str = ""
    media_type: MediaType = MediaType.UNKNOWN
    duration: Optional[float] = None          # seconds, None if unknown
    status: MediaStatus = MediaStatus.QUEUED
    media_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    metadata: dict = field(default_factory=dict)  # title, artist, codec, etc.

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if not self.name:
            self.name = self.path.name

    @property
    def display_name(self) -> str:
        # Only use metadata title if it's non-empty (many files have empty title tags)
        title = self.metadata.get("title", "").strip()
        return title if title else self.name

    @property
    def duration_str(self) -> str:
        if self.duration is None:
            return "--:--"
        m, s = divmod(int(self.duration), 60)
        h, m = divmod(m, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"

    @property
    def is_audio_only(self) -> bool:
        return self.media_type == MediaType.AUDIO

    def __eq__(self, other: object) -> bool:
        if isinstance(other, MediaItem):
            return self.media_id == other.media_id
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.media_id)
