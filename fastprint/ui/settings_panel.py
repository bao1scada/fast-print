# -*- coding: utf-8 -*-
"""Bảng cấu hình in chung, tùy chọn Excel và tùy chọn an toàn/in 2 mặt."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from fastprint.models import (
    ColorMode,
    DispatchMode,
    DuplexMode,
    ExcelSheetMode,
    OrientationMode,
    PageRangeMode,
    PaperSize,
    PrintSettings,
    ScaleMode,
)
from fastprint.printer_discovery import PrinterInfo


class SettingsPanel(QFrame):
    """Vùng phải: Chọn máy in, thông số in chung, tùy chọn Excel & ngưỡng cảnh báo."""

    settings_changed = Signal()
    refresh_printers_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._loading = False
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        title = QLabel("Cấu hình in chung")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        # Printer selector
        printer_group = QGroupBox("Máy in & Chế độ đẩy lệnh")
        pg_layout = QVBoxLayout(printer_group)
        pg_layout.setSpacing(8)
        p_row = QHBoxLayout()
        self.printer_combo = QComboBox()
        self.printer_combo.setMinimumWidth(160)
        self.printer_combo.currentIndexChanged.connect(self._emit_changed)
        self.refresh_btn = QPushButton("🔄")
        self.refresh_btn.setFixedWidth(36)
        self.refresh_btn.setToolTip("Làm mới danh sách máy in Windows")
        self.refresh_btn.clicked.connect(lambda *_: self.refresh_printers_requested.emit())
        p_row.addWidget(self.printer_combo, stretch=1)
        p_row.addWidget(self.refresh_btn)
        pg_layout.addLayout(p_row)

        self.mode_merged_radio = QRadioButton("Gộp 1 lệnh in siêu tốc (giữ thứ tự)")
        self.mode_perfile_radio = QRadioButton("In từng file riêng lẻ")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.mode_merged_radio)
        self.mode_group.addButton(self.mode_perfile_radio)
        self.mode_merged_radio.setChecked(True)
        self.mode_merged_radio.toggled.connect(self._emit_changed)
        pg_layout.addWidget(self.mode_merged_radio)
        pg_layout.addWidget(self.mode_perfile_radio)
        layout.addWidget(printer_group)

        # Core print settings
        core_group = QGroupBox("Thông số trang in")
        form = QFormLayout(core_group)
        form.setSpacing(8)

        self.paper_combo = QComboBox()
        self.paper_combo.addItem("A4 (210 × 297 mm)", PaperSize.A4.value)
        self.paper_combo.addItem("A5 (148 × 210 mm)", PaperSize.A5.value)
        self.paper_combo.currentIndexChanged.connect(self._emit_changed)
        form.addRow("Khổ giấy:", self.paper_combo)

        self.copies_spin = QSpinBox()
        self.copies_spin.setRange(1, 99)
        self.copies_spin.valueChanged.connect(self._emit_changed)
        form.addRow("Số bản in:", self.copies_spin)

        self.duplex_combo = QComboBox()
        self.duplex_combo.addItem("In 1 mặt", DuplexMode.SIMPLEX.value)
        self.duplex_combo.addItem("In 2 mặt (lật cạnh dài)", DuplexMode.DUPLEX_LONG.value)
        self.duplex_combo.addItem("In 2 mặt (lật cạnh ngắn)", DuplexMode.DUPLEX_SHORT.value)
        self.duplex_combo.currentIndexChanged.connect(self._emit_changed)
        form.addRow("Mặt in:", self.duplex_combo)

        self.orient_combo = QComboBox()
        self.orient_combo.addItem("Tự động theo nội dung", OrientationMode.AUTO.value)
        self.orient_combo.addItem("Khổ dọc (Portrait)", OrientationMode.PORTRAIT.value)
        self.orient_combo.addItem("Khổ ngang (Landscape)", OrientationMode.LANDSCAPE.value)
        self.orient_combo.currentIndexChanged.connect(self._emit_changed)
        form.addRow("Hướng giấy:", self.orient_combo)

        self.scale_combo = QComboBox()
        self.scale_combo.addItem("Vừa trang (Fit to Page)", ScaleMode.FIT.value)
        self.scale_combo.addItem("Giữ kích thước gốc", ScaleMode.ACTUAL.value)
        self.scale_combo.currentIndexChanged.connect(self._emit_changed)
        form.addRow("Tỷ lệ:", self.scale_combo)

        self.color_combo = QComboBox()
        self.color_combo.addItem("Đen trắng (nhanh & tiết kiệm)", ColorMode.MONOCHROME.value)
        self.color_combo.addItem("In màu", ColorMode.COLOR.value)
        self.color_combo.currentIndexChanged.connect(self._emit_changed)
        form.addRow("Màu sắc:", self.color_combo)

        self.range_combo = QComboBox()
        self.range_combo.addItem("Tất cả các trang", PageRangeMode.ALL.value)
        self.range_combo.addItem("Chỉ trang đầu", PageRangeMode.FIRST.value)
        self.range_combo.addItem("Tùy chỉnh (vd: 1-3, 5)", PageRangeMode.CUSTOM.value)
        self.range_combo.currentIndexChanged.connect(self._on_range_mode_changed)
        form.addRow("Khoảng trang:", self.range_combo)

        self.range_custom_edit = QLineEdit()
        self.range_custom_edit.setPlaceholderText("vd: 1-3, 5, 8-")
        self.range_custom_edit.setEnabled(False)
        self.range_custom_edit.textChanged.connect(self._emit_changed)
        form.addRow("Trang chọn:", self.range_custom_edit)
        layout.addWidget(core_group)

        # Excel options
        xl_group = QGroupBox("Tùy chọn file Excel (.xlsx, .xls)")
        xl_layout = QVBoxLayout(xl_group)
        xl_layout.setSpacing(6)
        self.excel_autofit_chk = QCheckBox("Tự căn vừa 1 trang ngang (mặc định giữ gốc)")
        self.excel_autofit_chk.setToolTip(
            "Khi tắt (mặc định): giữ nguyên căn lề & Page Setup gốc của file Excel.\n"
            "Khi bật: ép vừa toàn bộ cột vào 1 trang ngang, lề hẹp và tự xoay dọc/ngang."
        )
        self.excel_autofit_chk.toggled.connect(self._emit_changed)
        xl_layout.addWidget(self.excel_autofit_chk)

        xl_form = QFormLayout()
        self.excel_sheet_combo = QComboBox()
        self.excel_sheet_combo.addItem("Tất cả sheet hiển thị", ExcelSheetMode.ALL_VISIBLE.value)
        self.excel_sheet_combo.addItem("Chỉ sheet đầu / đang mở", ExcelSheetMode.FIRST_OR_ACTIVE.value)
        self.excel_sheet_combo.currentIndexChanged.connect(self._emit_changed)
        xl_form.addRow("Sheet in:", self.excel_sheet_combo)
        xl_layout.addLayout(xl_form)
        layout.addWidget(xl_group)

        # Safety options
        safe_group = QGroupBox("An toàn & In 2 mặt")
        safe_layout = QVBoxLayout(safe_group)
        safe_layout.setSpacing(6)
        self.blank_pad_chk = QCheckBox("Tự chèn trang trắng sau file lẻ (in 2 mặt gộp)")
        self.blank_pad_chk.setToolTip(
            "Tránh in trang 1 của file sau lên mặt sau của file trước khi in 2 mặt chế độ gộp."
        )
        self.blank_pad_chk.toggled.connect(self._emit_changed)
        safe_layout.addWidget(self.blank_pad_chk)

        warn_row = QHBoxLayout()
        warn_row.addWidget(QLabel("Hỏi xác nhận khi vượt:"))
        self.warn_spin = QSpinBox()
        self.warn_spin.setRange(10, 5000)
        self.warn_spin.setSuffix(" trang")
        self.warn_spin.valueChanged.connect(self._emit_changed)
        warn_row.addWidget(self.warn_spin)
        warn_row.addStretch()
        safe_layout.addLayout(warn_row)
        layout.addWidget(safe_group)

        layout.addStretch()
        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _on_range_mode_changed(self) -> None:
        is_custom = self.range_combo.currentData() == PageRangeMode.CUSTOM.value
        self.range_custom_edit.setEnabled(is_custom)
        self._emit_changed()

    def _emit_changed(self) -> None:
        if not self._loading:
            self.settings_changed.emit()

    def set_printers(self, printers: list[PrinterInfo], preferred_name: str = "") -> None:
        self._loading = True
        try:
            self.printer_combo.clear()
            if not printers:
                self.printer_combo.addItem("(Không tìm thấy máy in)", "")
                return
            for p in printers:
                label = f"{p.name} (Mặc định)" if p.is_default else p.name
                self.printer_combo.addItem(label, p.name)
            idx = self.printer_combo.findData(preferred_name) if preferred_name else -1
            if idx < 0:
                default_idx = next((i for i, p in enumerate(printers) if p.is_default), 0)
                idx = default_idx
            self.printer_combo.setCurrentIndex(idx)
        finally:
            self._loading = False

    def load_settings(self, s: PrintSettings) -> None:
        self._loading = True
        try:
            idx = self.printer_combo.findData(s.printer_name)
            if idx >= 0:
                self.printer_combo.setCurrentIndex(idx)
            if s.dispatch_mode == DispatchMode.PER_FILE:
                self.mode_perfile_radio.setChecked(True)
            else:
                self.mode_merged_radio.setChecked(True)
            self._set_combo(self.paper_combo, s.paper_size)
            self.copies_spin.setValue(s.copies)
            self._set_combo(self.duplex_combo, s.duplex)
            self._set_combo(self.orient_combo, s.orientation)
            self._set_combo(self.scale_combo, s.scale)
            self._set_combo(self.color_combo, s.color)
            self._set_combo(self.range_combo, s.page_range_mode)
            self.range_custom_edit.setText(s.page_range_custom)
            self.range_custom_edit.setEnabled(s.page_range_mode == PageRangeMode.CUSTOM)
            self.excel_autofit_chk.setChecked(s.excel_auto_fit)
            self._set_combo(self.excel_sheet_combo, s.excel_sheet_mode)
            self.blank_pad_chk.setChecked(s.duplex_blank_padding)
            self.warn_spin.setValue(s.page_warn_threshold)
        finally:
            self._loading = False

    def apply_to_settings(self, s: PrintSettings) -> None:
        def _enum(enum_cls, raw, default):
            if raw is None:
                return default
            try:
                return enum_cls(raw)
            except Exception:
                return default

        s.printer_name = str(self.printer_combo.currentData() or "")
        s.dispatch_mode = DispatchMode.PER_FILE if self.mode_perfile_radio.isChecked() else DispatchMode.MERGED
        s.paper_size = _enum(PaperSize, self.paper_combo.currentData(), PaperSize.A4)
        s.copies = self.copies_spin.value()
        s.duplex = _enum(DuplexMode, self.duplex_combo.currentData(), DuplexMode.SIMPLEX)
        s.orientation = _enum(OrientationMode, self.orient_combo.currentData(), OrientationMode.AUTO)
        s.scale = _enum(ScaleMode, self.scale_combo.currentData(), ScaleMode.FIT)
        s.color = _enum(ColorMode, self.color_combo.currentData(), ColorMode.MONOCHROME)
        s.page_range_mode = _enum(PageRangeMode, self.range_combo.currentData(), PageRangeMode.ALL)
        s.page_range_custom = self.range_custom_edit.text().strip()
        s.excel_auto_fit = self.excel_autofit_chk.isChecked()
        s.excel_sheet_mode = _enum(ExcelSheetMode, self.excel_sheet_combo.currentData(), ExcelSheetMode.ALL_VISIBLE)
        s.duplex_blank_padding = self.blank_pad_chk.isChecked()
        s.page_warn_threshold = self.warn_spin.value()

    @staticmethod
    def _set_combo(combo: QComboBox, value) -> None:
        target = value.value if hasattr(value, "value") else value
        idx = combo.findData(target)
        if idx >= 0:
            combo.setCurrentIndex(idx)
