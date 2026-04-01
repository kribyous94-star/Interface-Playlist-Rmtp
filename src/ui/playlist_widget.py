"""
PlaylistWidget — displays and manages the playlist.

Features:
  - QListView backed by PlaylistModel
  - Drag-and-drop reordering
  - Context menu: play, remove, clear
  - Double-click to play
  - Custom delegate showing status indicator and duration
  - Add files button (+ drag files from OS)
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QModelIndex, QMimeData, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QPainter, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QListView,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from src.models.media_item import MediaStatus
from src.models.playlist import MEDIA_ITEM_ROLE, PlaylistModel

logger = logging.getLogger(__name__)

# Status indicator colors
STATUS_COLORS = {
    MediaStatus.QUEUED:  QColor("#888888"),
    MediaStatus.CURRENT: QColor("#00C8FF"),
    MediaStatus.PLAYED:  QColor("#44AA44"),
    MediaStatus.SKIPPED: QColor("#FFAA00"),
    MediaStatus.ERROR:   QColor("#FF4444"),
}


class _PlaylistDelegate(QStyledItemDelegate):
    """Custom item delegate: shows colored status dot + name + duration."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        painter.save()
        item = index.data(MEDIA_ITEM_ROLE)

        # Always fill dark background first, then overlay selection/hover
        state = option.state
        if state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#2A3A5A"))
        elif state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(option.rect, QColor("#1E2A3A"))
        else:
            painter.fillRect(option.rect, QColor("#0E1621"))

        rect = option.rect
        dot_x = rect.x() + 8
        dot_y = rect.y() + rect.height() // 2

        if item:
            color = STATUS_COLORS.get(item.status, QColor("#888888"))
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(dot_x - 4, dot_y - 4, 8, 8)

            # Name
            text_x = rect.x() + 22
            name_rect = rect.adjusted(22, 0, -70, 0)
            font = QFont()
            if item.status == MediaStatus.CURRENT:
                font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#E0E0E0") if item.status != MediaStatus.PLAYED else QColor("#888888"))
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             item.display_name)

            # HLS badge or duration (right-aligned)
            is_hls = item.path.suffix.lower() in (".m3u8", ".m3u")
            small = QFont()
            small.setPointSize(8)
            painter.setFont(small)
            if is_hls:
                dur_rect = rect.adjusted(rect.width() - 65, 0, -5, 0)
                painter.setPen(QColor("#00AAFF"))
                painter.drawText(dur_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "HLS")
            else:
                dur_rect = rect.adjusted(rect.width() - 65, 0, -5, 0)
                painter.setPen(QColor("#666666"))
                painter.drawText(dur_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                                 item.duration_str)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex):
        hint = super().sizeHint(option, index)
        return hint.__class__(hint.width(), 32)


class PlaylistWidget(QWidget):
    """
    Full playlist panel with list view and action buttons.

    Signals:
      play_requested(index)   — user wants to play item at index
      remove_requested(index) — user wants to remove item at index
      add_files_requested()   — user clicked "Add Files"
    """

    play_requested = Signal(int)
    remove_requested = Signal(int)
    add_files_requested = Signal()

    def __init__(self, model: PlaylistModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = model
        self._setup_ui()
        self._setup_dnd()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Toolbar
        toolbar = QHBoxLayout()
        self._btn_add = QPushButton("+ Add Files")
        self._btn_add.setToolTip("Add media files to the playlist")
        self._btn_clear = QPushButton("Clear")
        self._btn_clear.setToolTip("Remove all items from the playlist")
        toolbar.addWidget(self._btn_add)
        toolbar.addWidget(self._btn_clear)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        # List view
        self._view = QListView()
        self._view.setModel(self._model)
        self._view.setItemDelegate(_PlaylistDelegate())
        self._view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._view.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._view.setStyleSheet("""
            QListView {
                background-color: #0E1621;
                border: 1px solid #2A3A5A;
                border-radius: 4px;
                color: #E0E0E0;
            }
        """)
        layout.addWidget(self._view)

        # Connect
        self._btn_add.clicked.connect(self.add_files_requested)
        self._btn_clear.clicked.connect(self._on_clear)
        self._view.doubleClicked.connect(self._on_double_click)
        self._view.customContextMenuRequested.connect(self._on_context_menu)

    def _setup_dnd(self) -> None:
        self.setAcceptDrops(True)

    # ------------------------------------------------------------------
    # Current item highlighting
    # ------------------------------------------------------------------

    def refresh_current(self, index: int) -> None:
        """Scroll to and highlight the current item."""
        if index >= 0:
            qi = self._model.index(index, 0)
            self._view.scrollTo(qi, QAbstractItemView.ScrollHint.EnsureVisible)

    # ------------------------------------------------------------------
    # Drag-and-drop for files from OS
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
            from src.utils.helpers import filter_media_files
            valid = filter_media_files(paths)
            if valid:
                # Emit a custom signal or handle directly
                self.files_dropped(valid)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def files_dropped(self, paths: list[Path]) -> None:
        """Override or connect externally to handle dropped files."""
        pass  # Connected externally via app_controller

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_double_click(self, index: QModelIndex) -> None:
        self.play_requested.emit(index.row())

    def _on_clear(self) -> None:
        self._model.clear()

    def _on_context_menu(self, pos) -> None:
        index = self._view.indexAt(pos)
        menu = QMenu(self)
        if index.isValid():
            act_play = menu.addAction("▶  Play")
            act_remove = menu.addAction("✕  Remove")
            menu.addSeparator()
        act_clear = menu.addAction("Clear All")

        action = menu.exec(self._view.mapToGlobal(pos))
        if not action:
            return
        if index.isValid():
            if action == act_play:
                self.play_requested.emit(index.row())
            elif action == act_remove:
                selected = [i.row() for i in self._view.selectedIndexes()]
                if selected:
                    for row in sorted(set(selected), reverse=True):
                        self.remove_requested.emit(row)
                else:
                    self.remove_requested.emit(index.row())
        if action == act_clear:
            self._model.clear()

    def get_selected_indices(self) -> list[int]:
        return [i.row() for i in self._view.selectedIndexes()]
