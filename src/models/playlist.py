"""
PlaylistModel — Qt model-view compatible list of MediaItems.

Backed by QAbstractListModel so PlaylistWidget can use a standard QListView.
Supports add, remove, reorder, current-item tracking, and status updates.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QMimeData,
    QModelIndex,
    Qt,
    Signal,
)

from src.models.media_item import MediaItem, MediaStatus, MediaType

logger = logging.getLogger(__name__)

# Custom roles
MEDIA_ITEM_ROLE = Qt.ItemDataRole.UserRole + 1


class PlaylistModel(QAbstractListModel):
    """
    Thread-safe-ish Qt model for the playlist.

    All mutations go through model methods so views refresh automatically.
    Signals are Qt signals, safe to connect to UI slots.
    """

    playlist_changed = Signal()          # Any structural change
    current_index_changed = Signal(int)  # -1 means nothing current

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[MediaItem] = []
        self._current_index: int = -1
        self._history: list[int] = []   # indices of previously played items (for 'previous')

    # ------------------------------------------------------------------
    # QAbstractListModel interface
    # ------------------------------------------------------------------

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return item.display_name
        if role == MEDIA_ITEM_ROLE:
            return item
        if role == Qt.ItemDataRole.ToolTipRole:
            return str(item.path)
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        default = super().flags(index)
        if index.isValid():
            return default | Qt.ItemFlag.ItemIsDragEnabled
        return default | Qt.ItemFlag.ItemIsDropEnabled

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    # ------------------------------------------------------------------
    # Playlist mutations
    # ------------------------------------------------------------------

    def add_item(self, item: MediaItem) -> None:
        row = len(self._items)
        self.beginInsertRows(QModelIndex(), row, row)
        self._items.append(item)
        self.endInsertRows()
        logger.info("Playlist: added '%s'", item.display_name)
        self.playlist_changed.emit()

    def add_items(self, items: list[MediaItem]) -> None:
        if not items:
            return
        first = len(self._items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(items)
        self.endInsertRows()
        logger.info("Playlist: added %d item(s)", len(items))
        self.playlist_changed.emit()

    def remove_item(self, index: int) -> Optional[MediaItem]:
        if not (0 <= index < len(self._items)):
            return None
        self.beginRemoveRows(QModelIndex(), index, index)
        item = self._items.pop(index)
        self.endRemoveRows()
        # Adjust current index
        if index < self._current_index:
            self._current_index -= 1
        elif index == self._current_index:
            # Current item removed: caller must handle this
            self._current_index = -1
            self.current_index_changed.emit(-1)
        logger.info("Playlist: removed '%s'", item.display_name)
        self.playlist_changed.emit()
        return item

    def remove_items(self, indices: list[int]) -> None:
        # Remove in reverse order to keep indices valid
        for idx in sorted(set(indices), reverse=True):
            self.remove_item(idx)

    def clear(self) -> None:
        if not self._items:
            return
        self.beginResetModel()
        self._items.clear()
        self._current_index = -1
        self._history.clear()
        self.endResetModel()
        self.current_index_changed.emit(-1)
        logger.info("Playlist: cleared")
        self.playlist_changed.emit()

    def move_item(self, from_index: int, to_index: int) -> bool:
        n = len(self._items)
        if not (0 <= from_index < n and 0 <= to_index < n):
            return False
        if from_index == to_index:
            return False
        # Qt beginMoveRows is awkward; simpler to reset
        self.beginResetModel()
        item = self._items.pop(from_index)
        self._items.insert(to_index, item)
        # Adjust current index
        if self._current_index == from_index:
            self._current_index = to_index
        elif from_index < self._current_index <= to_index:
            self._current_index -= 1
        elif to_index <= self._current_index < from_index:
            self._current_index += 1
        self.endResetModel()
        self.playlist_changed.emit()
        return True

    # ------------------------------------------------------------------
    # Current item management
    # ------------------------------------------------------------------

    @property
    def current_index(self) -> int:
        return self._current_index

    @property
    def current_item(self) -> Optional[MediaItem]:
        if 0 <= self._current_index < len(self._items):
            return self._items[self._current_index]
        return None

    def set_current_index(self, index: int) -> bool:
        if not (0 <= index < len(self._items)):
            return False
        # Update statuses
        if 0 <= self._current_index < len(self._items):
            old = self._items[self._current_index]
            if old.status == MediaStatus.CURRENT:
                old.status = MediaStatus.PLAYED
            self._notify_row(self._current_index)
        # Push to history before changing
        if self._current_index >= 0:
            self._history.append(self._current_index)
        self._current_index = index
        self._items[index].status = MediaStatus.CURRENT
        self._notify_row(index)
        self.current_index_changed.emit(index)
        logger.debug("Playlist: current → index %d ('%s')", index, self._items[index].display_name)
        return True

    def advance(self) -> bool:
        """Move to next item. Returns False if at end."""
        next_idx = self._current_index + 1
        if next_idx >= len(self._items):
            self._current_index = -1
            self.current_index_changed.emit(-1)
            return False
        return self.set_current_index(next_idx)

    def go_previous(self) -> Optional[MediaItem]:
        """Return the previous item (from history), without changing current."""
        if self._history:
            prev_idx = self._history.pop()
            if 0 <= prev_idx < len(self._items):
                return self._items[prev_idx]
        return None

    def previous_index(self) -> int:
        """Peek at the previous index without popping history."""
        if self._history:
            return self._history[-1]
        return -1

    def set_status(self, index: int, status: MediaStatus) -> None:
        if 0 <= index < len(self._items):
            self._items[index].status = status
            self._notify_row(index)

    def update_item_metadata(self, media_id: str, duration: float, media_type: MediaType, metadata: dict) -> None:
        for i, item in enumerate(self._items):
            if item.media_id == media_id:
                item.duration = duration
                item.media_type = media_type
                item.metadata.update(metadata)
                self._notify_row(i)
                return

    def _notify_row(self, row: int) -> None:
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx)

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    def __len__(self) -> int:
        return len(self._items)

    def is_empty(self) -> bool:
        return len(self._items) == 0

    def has_next(self) -> bool:
        return self._current_index + 1 < len(self._items)

    def items(self) -> list[MediaItem]:
        return list(self._items)

    def item_at(self, index: int) -> Optional[MediaItem]:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def index_of(self, media_id: str) -> int:
        for i, item in enumerate(self._items):
            if item.media_id == media_id:
                return i
        return -1
