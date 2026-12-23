# -*- coding: utf-8 -*-
"""Khung xem trước tài liệu (pypdfium2) và biểu mẫu ghi đè thông số riêng cho file đang chọn."""
from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from fastprint.models import (
    ColorMode,
    DuplexMode,
    FileOverride,
    OrientationMode,
    PageRangeMode,
    PaperSize,
    QueueItem,
    ScaleMode,
)


class PreviewPanel(QFrame):
    """Vùng giữa: Preview PDF + thanh chuyển trang/zoom + panel ghi đè riêng từng file."""

    override_changed = Signal(str)  # item_id

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._current_item: QueueItem | None = None
        self._pdf_doc = None
        self._pdf_path: Path | None = None
        self._page_idx = 0
        self._page_count = 0
        self._zoom = 1.0
        self._fit_mode = True
        self._loading_override = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel("Xem trước tài liệu")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        self.filename_label = QLabel("Chọn 1 file trong hàng đợi để xem trước.")
        self.filename_label.setObjectName("mutedLabel")
        self.filename_label.setWordWrap(True)
        layout.addWidget(self.filename_label)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("previewScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.image_label = QLabel("Chưa có tài liệu nào được chọn")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setWordWrap(True)
        self.image_label.setStyleSheet("color: #475569; padding: 20px;")
        self.scroll.setWidget(self.image_label)
        layout.addWidget(self.scroll, stretch=1)

        # Page & Zoom controls
        nav = QHBoxLayout()
        nav.setSpacing(5)
        self.prev_btn = QPushButton("◀")
        self.prev_btn.setFixedWidth(34)
        self.prev_btn.clicked.connect(lambda: self._goto_page(self._page_idx - 1))
        self.page_label = QLabel("Trang 0 / 0")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(86)
        self.next_btn = QPushButton("▶")
        self.next_btn.setFixedWidth(34)
        self.next_btn.clicked.connect(lambda: self._goto_page(self._page_idx + 1))

        self.zoom_out_btn = QPushButton("−")
        self.zoom_out_btn.setFixedWidth(32)
        self.zoom_out_btn.clicked.connect(lambda: self._change_zoom(0.8))
        self.zoom_fit_btn = QPushButton("Vừa khung")
        self.zoom_fit_btn.clicked.connect(self._reset_fit)
        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setFixedWidth(32)
        self.zoom_in_btn.clicked.connect(lambda: self._change_zoom(1.25))

        for w in (self.prev_btn, self.page_label, self.next_btn):
            nav.addWidget(w)
        nav.addStretch()
        for w in (self.zoom_out_btn, self.zoom_fit_btn, self.zoom_in_btn):
            nav.addWidget(w)
        layout.addLayout(nav)

        # Per-file override box
        self.override_box = QGroupBox("Ghi đè riêng cho file đang chọn")
        form = QFormLayout(self.override_box)
        form.setSpacing(6)
        form.setContentsMargins(10, 14, 10, 10)

        self.ov_copies_spin = QSpinBox()
        self.ov_copies_spin.setRange(0, 99)
        self.ov_copies_spin.setSpecialValueText("Theo cấu hình chung")
        self.ov_copies_spin.valueChanged.connect(self._on_override_edited)
        form.addRow("Số bản:", self.ov_copies_spin)

        self.ov_paper_combo = QComboBox()
        self.ov_paper_combo.addItem("Theo chung", None)
        self.ov_paper_combo.addItem("A4", PaperSize.A4.value)
        self.ov_paper_combo.addItem("A5", PaperSize.A5.value)
        self.ov_paper_combo.currentIndexChanged.connect(self._on_override_edited)
        form.addRow("Khổ giấy:", self.ov_paper_combo)

        self.ov_duplex_combo = QComboBox()
        self.ov_duplex_combo.addItem("Theo chung", None)
        self.ov_duplex_combo.addItem("1 mặt", DuplexMode.SIMPLEX.value)
        self.ov_duplex_combo.addItem("2 mặt (cạnh dài)", DuplexMode.DUPLEX_LONG.value)
        self.ov_duplex_combo.addItem("2 mặt (cạnh ngắn)", DuplexMode.DUPLEX_SHORT.value)
        self.ov_duplex_combo.currentIndexChanged.connect(self._on_override_edited)
        form.addRow("Mặt in:", self.ov_duplex_combo)

        self.ov_orient_combo = QComboBox()
        self.ov_orient_combo.addItem("Theo chung", None)
        self.ov_orient_combo.addItem("Tự động", OrientationMode.AUTO.value)
        self.ov_orient_combo.addItem("Dọc", OrientationMode.PORTRAIT.value)
        self.ov_orient_combo.addItem("Ngang", OrientationMode.LANDSCAPE.value)
        self.ov_orient_combo.currentIndexChanged.connect(self._on_override_edited)
        form.addRow("Hướng giấy:", self.ov_orient_combo)

        self.ov_scale_combo = QComboBox()
        self.ov_scale_combo.addItem("Theo chung", None)
        self.ov_scale_combo.addItem("Vừa trang", ScaleMode.FIT.value)
        self.ov_scale_combo.addItem("Kích thước gốc", ScaleMode.ACTUAL.value)
        self.ov_scale_combo.currentIndexChanged.connect(self._on_override_edited)
        form.addRow("Tỷ lệ:", self.ov_scale_combo)

        self.ov_color_combo = QComboBox()
        self.ov_color_combo.addItem("Theo chung", None)
        self.ov_color_combo.addItem("Đen trắng", ColorMode.MONOCHROME.value)
        self.ov_color_combo.addItem("Màu", ColorMode.COLOR.value)
        self.ov_color_combo.currentIndexChanged.connect(self._on_override_edited)
        form.addRow("Chế độ màu:", self.ov_color_combo)

        range_row = QHBoxLayout()
        self.ov_range_combo = QComboBox()
        self.ov_range_combo.addItem("Theo chung", None)
        self.ov_range_combo.addItem("Tất cả", PageRangeMode.ALL.value)
        self.ov_range_combo.addItem("Trang đầu", PageRangeMode.FIRST.value)
        self.ov_range_combo.addItem("Tùy chỉnh", PageRangeMode.CUSTOM.value)
        self.ov_range_combo.currentIndexChanged.connect(self._on_override_edited)
        self.ov_range_edit = QLineEdit()
        self.ov_range_edit.setPlaceholderText("vd: 1-3, 5")
        self.ov_range_edit.setEnabled(False)
        self.ov_range_edit.textChanged.connect(self._on_override_edited)
        range_row.addWidget(self.ov_range_combo)
        range_row.addWidget(self.ov_range_edit, stretch=1)
        form.addRow("Trang in:", range_row)

        self.reset_override_btn = QPushButton("↺ Xóa ghi đè (về mặc định)")
        self.reset_override_btn.clicked.connect(self._reset_override)
        form.addRow(self.reset_override_btn)

        self.override_box.setEnabled(False)
        layout.addWidget(self.override_box)
        self._update_nav_buttons()

    def _close_pdf(self) -> None:
        if self._pdf_doc is not None:
            try:
                self._pdf_doc.close()
            except Exception:
                pass
            self._pdf_doc = None
        self._pdf_path = None
        self._page_count = 0
        self._page_idx = 0

    def bind_item(self, item: QueueItem | None) -> None:
        self._current_item = item
        if item is None:
            self._close_pdf()
            self.filename_label.setText("Chọn 1 file trong hàng đợi để xem trước.")
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("Chưa có tài liệu nào được chọn")
            self.page_label.setText("Trang 0 / 0")
            self.override_box.setEnabled(False)
            self._update_nav_buttons()
            return

        self.filename_label.setText(item.path.name)
        self.override_box.setEnabled(True)
        self._load_override_to_ui(item.override)

    def _load_override_to_ui(self, ov: FileOverride) -> None:
        self._loading_override = True
        try:
            self.ov_copies_spin.setValue(ov.copies if ov.copies is not None else 0)
            self._set_combo(self.ov_paper_combo, ov.paper_size)
            self._set_combo(self.ov_duplex_combo, ov.duplex)
            self._set_combo(self.ov_orient_combo, ov.orientation)
            self._set_combo(self.ov_scale_combo, ov.scale)
            self._set_combo(self.ov_color_combo, ov.color)
            self._set_combo(self.ov_range_combo, ov.page_range_mode)
            self.ov_range_edit.setText(ov.page_range_custom or "")
            self.ov_range_edit.setEnabled(ov.page_range_mode == PageRangeMode.CUSTOM)
        finally:
            self._loading_override = False

    @staticmethod
    def _set_combo(combo: QComboBox, value) -> None:
        target = value.value if hasattr(value, "value") else value
        idx = combo.findData(target)
        combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _on_override_edited(self) -> None:
        if self._loading_override or self._current_item is None:
            return

        def _opt_enum(enum_cls, raw):
            if raw is None:
                return None
            try:
                return enum_cls(raw)
            except Exception:
                return None

        ov = self._current_item.override
        cval = self.ov_copies_spin.value()
        ov.copies = cval if cval > 0 else None
        ov.paper_size = _opt_enum(PaperSize, self.ov_paper_combo.currentData())
        ov.duplex = _opt_enum(DuplexMode, self.ov_duplex_combo.currentData())
        ov.orientation = _opt_enum(OrientationMode, self.ov_orient_combo.currentData())
        ov.scale = _opt_enum(ScaleMode, self.ov_scale_combo.currentData())
        ov.color = _opt_enum(ColorMode, self.ov_color_combo.currentData())
        pr_mode = _opt_enum(PageRangeMode, self.ov_range_combo.currentData())
        ov.page_range_mode = pr_mode
        self.ov_range_edit.setEnabled(pr_mode == PageRangeMode.CUSTOM)
        ov.page_range_custom = self.ov_range_edit.text().strip() if pr_mode == PageRangeMode.CUSTOM else None
        self.override_changed.emit(self._current_item.id)

    def _reset_override(self) -> None:
        if self._current_item is None:
            return
        self._current_item.override.reset()
        self._load_override_to_ui(self._current_item.override)
        self.override_changed.emit(self._current_item.id)

    def show_loading(self, text: str = "Đang chuyển đổi bản xem trước…") -> None:
        self._close_pdf()
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText(text)
        self.page_label.setText("Trang 0 / 0")
        self._update_nav_buttons()

    def show_message(self, text: str) -> None:
        self._close_pdf()
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText(text)
        self.page_label.setText("Trang 0 / 0")
        self._update_nav_buttons()

    def load_pdf(self, pdf_path: Path) -> None:
        path = Path(pdf_path)
        if not path.is_file():
            self.show_message("Không tìm thấy file xem trước.")
            return
        self._close_pdf()
        try:
            self._pdf_doc = pdfium.PdfDocument(str(path))
            self._pdf_path = path
            self._page_count = len(self._pdf_doc)
            self._page_idx = 0
            self._fit_mode = True
            self._render_current_page()
        except Exception as exc:
            self.show_message(f"Không thể hiển thị xem trước:\n{exc}")

    def _render_current_page(self) -> None:
        if self._pdf_doc is None or self._page_count <= 0:
            self._update_nav_buttons()
            return
        page = self._pdf_doc[self._page_idx]
        pw, ph = page.get_size()

        if self._fit_mode:
            vp = self.scroll.viewport().size()
            avail_w = max(240, vp.width() - 28)
            avail_h = max(240, vp.height() - 28)
            scale = min(avail_w / max(1.0, pw), avail_h / max(1.0, ph))
            scale = max(0.35, min(2.5, scale))
            self._zoom = scale
        else:
            scale = self._zoom

        bitmap = page.render(scale=scale)
        pil_img = bitmap.to_pil().convert("RGB")
        data = pil_img.tobytes("raw", "RGB")
        qimg = QImage(data, pil_img.width, pil_img.height, pil_img.width * 3, QImage.Format.Format_RGB888)
        pix = QPixmap.fromImage(qimg.copy())
        self.image_label.setPixmap(pix)
        self.image_label.setText("")
        self.image_label.adjustSize()
        self.page_label.setText(f"Trang {self._page_idx + 1} / {self._page_count}")
        self._update_nav_buttons()

    def _goto_page(self, idx: int) -> None:
        if 0 <= idx < self._page_count:
            self._page_idx = idx
            self._render_current_page()

    def _change_zoom(self, factor: float) -> None:
        if self._pdf_doc is None:
            return
        self._fit_mode = False
        self._zoom = max(0.35, min(3.5, self._zoom * factor))
        self._render_current_page()

    def _reset_fit(self) -> None:
        if self._pdf_doc is None:
            return
        self._fit_mode = True
        self._render_current_page()

    def _update_nav_buttons(self) -> None:
        has_doc = self._pdf_doc is not None and self._page_count > 0
        self.prev_btn.setEnabled(has_doc and self._page_idx > 0)
        self.next_btn.setEnabled(has_doc and self._page_idx < self._page_count - 1)
        self.zoom_in_btn.setEnabled(has_doc)
        self.zoom_out_btn.setEnabled(has_doc)
        self.zoom_fit_btn.setEnabled(has_doc)

    def cleanup(self) -> None:
        self._close_pdf()
