# -*- coding: utf-8 -*-
"""Bảng hàng đợi in hỗ trợ kéo-thả file từ Explorer, kéo đổi thứ tự dòng, lọc & sắp xếp."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fastprint.models import FileStatus, FileType, PrintSettings, QueueItem, SortMode, resolve_effective_config
from fastprint.ui.theme import STATUS_COLORS, STATUS_LABELS, TYPE_LABELS


class _DropQueueTable(QTableWidget):
    """QTableWidget phân biệt rõ kéo-thả file ngoài (URLs) và kéo đổi thứ tự dòng nội bộ."""

    files_dropped = Signal(list)  # list[Path]
    row_moved = Signal(int, int)  # from_row, to_row

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(0, 8, parent)
        self._drag_source_row: int | None = None
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

    def startDrag(self, supportedActions) -> None:
        row = self.currentRow()
        if row >= 0:
            self._drag_source_row = row
        super().startDrag(supportedActions)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        if event.source() is self and self._drag_source_row is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        if event.source() is self and self._drag_source_row is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
            self._drag_source_row = None
            return

        if event.source() is self and self._drag_source_row is not None:
            target_row = self.indexAt(event.position().toPoint()).row()
            if target_row < 0:
                target_row = self.rowCount() - 1
            src_row = self._drag_source_row
            self._drag_source_row = None
            if target_row != src_row and 0 <= src_row < self.rowCount():
                self.row_moved.emit(src_row, target_row)
            event.acceptProposedAction()
            return

        self._drag_source_row = None
        super().dropEvent(event)


class QueuePanel(QFrame):
    """Vùng trái: Bộ lọc + Sắp xếp + Bảng hàng đợi + Nút thao tác nhanh."""

    files_dropped = Signal(list)
    filter_changed = Signal()
    sort_changed = Signal(str)  # SortMode.value
    selection_item_changed = Signal(str)  # item_id or ""
    check_toggled = Signal(str, bool)  # item_id, checked
    move_requested = Signal(str, int)  # item_id, delta (-1 / +1)
    row_drag_reordered = Signal(str, str)  # src_item_id, target_item_id
    select_all_requested = Signal()
    unselect_all_requested = Signal()
    remove_selected_requested = Signal()
    clear_all_requested = Signal()
    retry_failed_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._updating_table = False
        self._visible_ids: list[str] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title_row = QHBoxLayout()
        title = QLabel("Hàng đợi in (kéo-thả file hoặc thư mục vào bảng)")
        title.setObjectName("sectionTitle")
        title_row.addWidget(title)
        title_row.addStretch()
        self.count_label = QLabel("0 file")
        self.count_label.setObjectName("mutedLabel")
        title_row.addWidget(self.count_label)
        layout.addLayout(title_row)

        # Filter & Sort bar
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Tìm tên file…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda *_: self.filter_changed.emit())
        bar.addWidget(self.search_edit, stretch=2)

        self.type_filter = QComboBox()
        self.type_filter.addItem("Tất cả loại", None)
        self.type_filter.addItem("PDF", FileType.PDF.value)
        self.type_filter.addItem("Excel", FileType.EXCEL.value)
        self.type_filter.addItem("Word", FileType.WORD.value)
        self.type_filter.addItem("Ảnh", FileType.IMAGE.value)
        self.type_filter.currentIndexChanged.connect(lambda *_: self.filter_changed.emit())
        bar.addWidget(self.type_filter)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Tên tự nhiên (1, 2, 10)", SortMode.NATURAL_NAME.value)
        self.sort_combo.addItem("Ngày sửa mới nhất", SortMode.MODIFIED_DESC.value)
        self.sort_combo.addItem("Theo thư mục", SortMode.FOLDER.value)
        self.sort_combo.addItem("Thứ tự thủ công", SortMode.MANUAL.value)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_combo)
        bar.addWidget(self.sort_combo)

        self.up_btn = QPushButton("↑")
        self.up_btn.setToolTip("Đẩy file đang chọn lên trên")
        self.up_btn.setFixedWidth(34)
        self.up_btn.clicked.connect(lambda: self._emit_move(-1))
        bar.addWidget(self.up_btn)

        self.down_btn = QPushButton("↓")
        self.down_btn.setToolTip("Đẩy file đang chọn xuống dưới")
        self.down_btn.setFixedWidth(34)
        self.down_btn.clicked.connect(lambda: self._emit_move(1))
        bar.addWidget(self.down_btn)
        layout.addLayout(bar)

        # Table
        self.table = _DropQueueTable(self)
        self.table.setHorizontalHeaderLabels(
            ["Chọn", "#", "Tên file", "Loại", "Trang", "Bản", "Ghi đè", "Trạng thái"]
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 36)
        self.table.setColumnWidth(3, 56)
        self.table.setColumnWidth(4, 52)
        self.table.setColumnWidth(5, 48)
        self.table.setColumnWidth(6, 120)
        self.table.setColumnWidth(7, 108)

        self.table.files_dropped.connect(self.files_dropped.emit)
        self.table.row_moved.connect(self._on_row_moved)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.table, stretch=1)

        # Bottom action buttons
        actions = QHBoxLayout()
        actions.setSpacing(6)
        b_all = QPushButton("Chọn hết")
        b_all.clicked.connect(lambda *_: self.select_all_requested.emit())
        b_none = QPushButton("Bỏ chọn")
        b_none.clicked.connect(lambda *_: self.unselect_all_requested.emit())
        b_del = QPushButton("Xóa dòng chọn")
        b_del.clicked.connect(lambda *_: self.remove_selected_requested.emit())
        b_clr = QPushButton("Xóa tất cả")
        b_clr.setObjectName("dangerBtn")
        b_clr.clicked.connect(lambda *_: self.clear_all_requested.emit())
        self.retry_btn = QPushButton("↻ In lại file lỗi")
        self.retry_btn.setEnabled(False)
        self.retry_btn.clicked.connect(lambda *_: self.retry_failed_requested.emit())

        for btn in (b_all, b_none, b_del, b_clr):
            actions.addWidget(btn)
        actions.addStretch()
        actions.addWidget(self.retry_btn)
        layout.addLayout(actions)

    def _on_sort_combo(self) -> None:
        val = self.sort_combo.currentData()
        if val:
            self.sort_changed.emit(str(val))

    def set_sort_mode_ui(self, mode: SortMode) -> None:
        idx = self.sort_combo.findData(mode.value)
        if idx >= 0 and idx != self.sort_combo.currentIndex():
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(idx)
            self.sort_combo.blockSignals(False)

    def _on_row_moved(self, from_row: int, to_row: int) -> None:
        if 0 <= from_row < len(self._visible_ids) and 0 <= to_row < len(self._visible_ids):
            self.row_drag_reordered.emit(self._visible_ids[from_row], self._visible_ids[to_row])

    def _emit_move(self, delta: int) -> None:
        item_id = self.current_item_id()
        if item_id:
            self.move_requested.emit(item_id, delta)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table or item.column() != 0:
            return
        item_id = item.data(Qt.ItemDataRole.UserRole)
        if item_id:
            checked = item.checkState() == Qt.CheckState.Checked
            self.check_toggled.emit(str(item_id), checked)

    def _on_selection_changed(self) -> None:
        if self._updating_table:
            return
        self.selection_item_changed.emit(self.current_item_id())

    def current_item_id(self) -> str:
        row = self.table.currentRow()
        if 0 <= row < len(self._visible_ids):
            return self._visible_ids[row]
        return ""

    def selected_item_ids(self) -> list[str]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        return [self._visible_ids[r] for r in rows if 0 <= r < len(self._visible_ids)]

    def select_item_id(self, item_id: str) -> None:
        if item_id in self._visible_ids:
            row = self._visible_ids.index(item_id)
            self.table.selectRow(row)

    def get_filter(self) -> tuple[str, FileType | None]:
        raw = self.type_filter.currentData()
        ftype: FileType | None = None
        if raw is not None:
            try:
                ftype = FileType(raw)
            except Exception:
                ftype = None
        return self.search_edit.text(), ftype

    def populate(
        self,
        visible_items: list[QueueItem],
        total_count: int,
        global_settings: PrintSettings,
        keep_selected_id: str = "",
    ) -> None:
        """Render lại toàn bộ bảng theo danh sách đã lọc & giữ nguyên dòng đang chọn."""
        selected_id = keep_selected_id or self.current_item_id()
        self._updating_table = True
        try:
            self._visible_ids = [it.id for it in visible_items]
            self.table.setRowCount(len(visible_items))
            has_error = False

            for row, it in enumerate(visible_items):
                if it.status == FileStatus.ERROR:
                    has_error = True
                eff = resolve_effective_config(global_settings, it.override)

                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled)
                chk.setCheckState(Qt.CheckState.Checked if it.checked else Qt.CheckState.Unchecked)
                chk.setData(Qt.ItemDataRole.UserRole, it.id)
                self.table.setItem(row, 0, chk)

                num_item = QTableWidgetItem(str(row + 1))
                num_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 1, num_item)

                name_item = QTableWidgetItem(it.path.name)
                tip = str(it.path)
                if it.error_message:
                    tip += f"\n\nLỖI: {it.error_message}"
                name_item.setToolTip(tip)
                self.table.setItem(row, 2, name_item)

                type_item = QTableWidgetItem(TYPE_LABELS.get(it.file_type.value, it.file_type.value))
                type_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 3, type_item)

                pages_txt = str(it.source_page_count) if it.source_page_count else "—"
                pages_item = QTableWidgetItem(pages_txt)
                pages_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 4, pages_item)

                copies_txt = f"{eff.copies}*" if it.override.copies is not None else str(eff.copies)
                copies_item = QTableWidgetItem(copies_txt)
                copies_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 5, copies_item)

                ov_txt = it.override.summary_text() or "—"
                ov_item = QTableWidgetItem(ov_txt)
                if it.override.has_overrides():
                    ov_item.setForeground(QColor("#1D4ED8"))
                self.table.setItem(row, 6, ov_item)

                st_label = STATUS_LABELS.get(it.status.value, it.status.value)
                st_item = QTableWidgetItem(st_label)
                st_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                st_item.setForeground(QColor(STATUS_COLORS.get(it.status.value, "#0F172A")))
                if it.error_message:
                    st_item.setToolTip(it.error_message)
                self.table.setItem(row, 7, st_item)

            if selected_id in self._visible_ids:
                self.table.selectRow(self._visible_ids.index(selected_id))

            self.count_label.setText(
                f"{len(visible_items)}/{total_count} file" if len(visible_items) != total_count else f"{total_count} file"
            )
            self.retry_btn.setEnabled(has_error)
        finally:
            self._updating_table = False
