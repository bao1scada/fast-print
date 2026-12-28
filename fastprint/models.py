# -*- coding: utf-8 -*-
"""Các mô hình dữ liệu nghiệp vụ cốt lõi của FastPrint."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class FileType(str, Enum):
    PDF = "pdf"
    EXCEL = "excel"
    WORD = "word"
    IMAGE = "image"


class FileStatus(str, Enum):
    PENDING = "pending"
    CONVERTING = "converting"
    READY = "ready"
    PRINTING = "printing"
    DONE = "done"
    ERROR = "error"


class PaperSize(str, Enum):
    A4 = "A4"
    A5 = "A5"
    A3 = "A3"
    LETTER = "Letter"


class DuplexMode(str, Enum):
    SIMPLEX = "simplex"
    DUPLEX_LONG = "duplex_long"
    DUPLEX_SHORT = "duplex_short"


class OrientationMode(str, Enum):
    AUTO = "auto"
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


class ScaleMode(str, Enum):
    FIT = "fit"
    SHRINK = "shrink"
    ACTUAL = "actual"


class ColorMode(str, Enum):
    MONOCHROME = "monochrome"
    COLOR = "color"


class DispatchMode(str, Enum):
    MERGED = "merged"
    PER_FILE = "per_file"


class ExcelSheetMode(str, Enum):
    ALL_VISIBLE = "all_visible"
    FIRST_OR_ACTIVE = "first_or_active"


class PageRangeMode(str, Enum):
    ALL = "all"
    FIRST = "first"
    ODD = "odd"
    EVEN = "even"
    CUSTOM = "custom"


class SortMode(str, Enum):
    NATURAL_NAME = "natural_name"
    MODIFIED_DESC = "modified_desc"
    FOLDER = "folder"
    MANUAL = "manual"


def _parse_enum(enum_cls: type[Enum], value: Any, default: Enum) -> Any:
    if isinstance(value, enum_cls):
        return value
    try:
        return enum_cls(value)
    except Exception:
        return default


def _parse_int(value: Any, default: int, min_val: int = 1, max_val: int = 9999) -> int:
    if isinstance(value, bool):
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, num))


def _parse_float(value: Any, default: float, min_val: float = 0.5, max_val: float = 60.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, num))


@dataclass
class PrintSettings:
    printer_name: str = ""
    paper_bin: str = ""
    dispatch_mode: DispatchMode = DispatchMode.MERGED
    paper_size: PaperSize = PaperSize.A4
    copies: int = 1
    duplex: DuplexMode = DuplexMode.DUPLEX_SHORT
    orientation: OrientationMode = OrientationMode.PORTRAIT
    scale: ScaleMode = ScaleMode.FIT
    color: ColorMode = ColorMode.MONOCHROME
    page_range_mode: PageRangeMode = PageRangeMode.ALL
    page_range_custom: str = ""
    reverse_order: bool = False
    collate: bool = True
    max_pages_per_job: int = 0
    gdi_dpi: int = 200
    skip_blank_pages: bool = False
    excel_auto_fit: bool = False
    excel_sheet_mode: ExcelSheetMode = ExcelSheetMode.ALL_VISIBLE
    excel_fast_export: bool = True
    excel_workers: int = 3
    cover_sheet: bool = True
    wait_printer_idle: bool = True
    duplex_blank_padding: bool = True
    manual_duplex: bool = False
    pipeline_print: bool = False
    settings_schema_version: int = 3
    print_engine: str = "pdf_direct"
    page_warn_threshold: int = 100
    watch_folder_path: str = ""
    watch_recursive: bool = False
    watch_debounce_seconds: float = 2.5
    last_browse_dir: str = ""
    sort_mode: SortMode = SortMode.MANUAL

    def to_dict(self) -> dict[str, Any]:
        def _v(val: Any) -> Any:
            return val.value if hasattr(val, "value") else val

        return {
            "printer_name": self.printer_name,
            "paper_bin": self.paper_bin,
            "dispatch_mode": _v(self.dispatch_mode),
            "paper_size": _v(self.paper_size),
            "copies": self.copies,
            "duplex": _v(self.duplex),
            "orientation": _v(self.orientation),
            "scale": _v(self.scale),
            "color": _v(self.color),
            "page_range_mode": _v(self.page_range_mode),
            "page_range_custom": self.page_range_custom,
            "reverse_order": self.reverse_order,
            "collate": self.collate,
            "max_pages_per_job": self.max_pages_per_job,
            "gdi_dpi": self.gdi_dpi,
            "skip_blank_pages": self.skip_blank_pages,
            "excel_auto_fit": self.excel_auto_fit,
            "excel_sheet_mode": _v(self.excel_sheet_mode),
            "excel_fast_export": self.excel_fast_export,
            "excel_workers": self.excel_workers,
            "cover_sheet": self.cover_sheet,
            "wait_printer_idle": self.wait_printer_idle,
            "duplex_blank_padding": self.duplex_blank_padding,
            "manual_duplex": self.manual_duplex,
            "pipeline_print": self.pipeline_print,
            "settings_schema_version": self.settings_schema_version,
            "print_engine": self.print_engine,
            "page_warn_threshold": self.page_warn_threshold,
            "watch_folder_path": self.watch_folder_path,
            "watch_recursive": self.watch_recursive,
            "watch_debounce_seconds": self.watch_debounce_seconds,
            "last_browse_dir": self.last_browse_dir,
            "sort_mode": _v(self.sort_mode),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PrintSettings:
        if not isinstance(data, dict):
            return cls()
        defaults = cls()
        return cls(
            printer_name=str(data.get("printer_name", defaults.printer_name) or ""),
            paper_bin=str(data.get("paper_bin", defaults.paper_bin) or ""),
            dispatch_mode=_parse_enum(DispatchMode, data.get("dispatch_mode"), defaults.dispatch_mode),
            paper_size=_parse_enum(PaperSize, data.get("paper_size"), defaults.paper_size),
            copies=_parse_int(data.get("copies"), defaults.copies, 1, 99),
            duplex=_parse_enum(DuplexMode, data.get("duplex"), defaults.duplex),
            orientation=_parse_enum(OrientationMode, data.get("orientation"), defaults.orientation),
            scale=_parse_enum(ScaleMode, data.get("scale"), defaults.scale),
            color=_parse_enum(ColorMode, data.get("color"), defaults.color),
            page_range_mode=_parse_enum(PageRangeMode, data.get("page_range_mode"), defaults.page_range_mode),
            page_range_custom=str(data.get("page_range_custom", defaults.page_range_custom) or ""),
            reverse_order=bool(data.get("reverse_order", defaults.reverse_order)),
            collate=bool(data.get("collate", defaults.collate)),
            max_pages_per_job=_parse_int(data.get("max_pages_per_job"), defaults.max_pages_per_job, 0, 50000),
            gdi_dpi=(
                _parse_int(data.get("gdi_dpi"), defaults.gdi_dpi, 150, 300)
                if _parse_int(data.get("gdi_dpi"), defaults.gdi_dpi, 150, 300) in (150, 200, 300)
                else 200
            ),
            skip_blank_pages=bool(data.get("skip_blank_pages", defaults.skip_blank_pages)),
            excel_auto_fit=bool(data.get("excel_auto_fit", defaults.excel_auto_fit)),
            excel_sheet_mode=_parse_enum(ExcelSheetMode, data.get("excel_sheet_mode"), defaults.excel_sheet_mode),
            excel_fast_export=bool(data.get("excel_fast_export", defaults.excel_fast_export)),
            excel_workers=_parse_int(data.get("excel_workers"), defaults.excel_workers, 1, 4),
            cover_sheet=bool(data.get("cover_sheet", defaults.cover_sheet)),
            wait_printer_idle=bool(data.get("wait_printer_idle", defaults.wait_printer_idle)),
            duplex_blank_padding=bool(data.get("duplex_blank_padding", defaults.duplex_blank_padding)),
            manual_duplex=bool(data.get("manual_duplex", defaults.manual_duplex)),
            pipeline_print=bool(data.get("pipeline_print", defaults.pipeline_print)),
            settings_schema_version=_parse_int(
                data.get("settings_schema_version"),
                defaults.settings_schema_version,
                1,
                99,
            ),
            print_engine=(
                str(data.get("print_engine", defaults.print_engine) or "auto")
                if str(data.get("print_engine", defaults.print_engine) or "auto") in ("auto", "pdf_direct", "gdi")
                else "auto"
            ),
            page_warn_threshold=_parse_int(data.get("page_warn_threshold"), defaults.page_warn_threshold, 1, 99999),
            watch_folder_path=str(data.get("watch_folder_path", defaults.watch_folder_path) or ""),
            watch_recursive=bool(data.get("watch_recursive", defaults.watch_recursive)),
            watch_debounce_seconds=_parse_float(data.get("watch_debounce_seconds"), defaults.watch_debounce_seconds, 0.5, 60.0),
            last_browse_dir=str(data.get("last_browse_dir", defaults.last_browse_dir) or ""),
            sort_mode=_parse_enum(SortMode, data.get("sort_mode"), defaults.sort_mode),
        )


@dataclass
class FileOverride:
    copies: int | None = None
    paper_size: PaperSize | None = None
    duplex: DuplexMode | None = None
    orientation: OrientationMode | None = None
    scale: ScaleMode | None = None
    color: ColorMode | None = None
    page_range_mode: PageRangeMode | None = None
    page_range_custom: str | None = None
    # Tùy chỉnh bố cục ảnh trực tiếp trên tờ giấy (0 / 0.0 / 1.0 là mặc định trung tính)
    image_rotation: int = 0
    image_offset_x: float = 0.0
    image_offset_y: float = 0.0
    image_scale: float = 1.0

    def has_overrides(self) -> bool:
        return (
            any(
                val is not None
                for val in (
                    self.copies,
                    self.paper_size,
                    self.duplex,
                    self.orientation,
                    self.scale,
                    self.color,
                    self.page_range_mode,
                    self.page_range_custom,
                )
            )
            or (int(self.image_rotation) % 360 != 0)
            or (abs(float(self.image_offset_x)) > 1e-4)
            or (abs(float(self.image_offset_y)) > 1e-4)
            or (abs(float(self.image_scale) - 1.0) > 1e-4)
        )

    def summary_text(self) -> str:
        parts: list[str] = []
        if self.copies is not None:
            parts.append(f"{self.copies} bản")
        if self.paper_size is not None:
            parts.append(self.paper_size.value)
        if self.duplex is not None:
            labels = {
                DuplexMode.SIMPLEX: "1 mặt",
                DuplexMode.DUPLEX_LONG: "2 mặt dài",
                DuplexMode.DUPLEX_SHORT: "2 mặt ngắn",
            }
            parts.append(labels[self.duplex])
        if self.orientation is not None:
            labels_o = {
                OrientationMode.AUTO: "Hướng TĐ",
                OrientationMode.PORTRAIT: "Dọc",
                OrientationMode.LANDSCAPE: "Ngang",
            }
            parts.append(labels_o[self.orientation])
        if self.scale is not None:
            scale_labels = {
                ScaleMode.FIT: "Vừa trang",
                ScaleMode.SHRINK: "Chỉ thu nhỏ",
                ScaleMode.ACTUAL: "Tỷ lệ gốc",
            }
            parts.append(scale_labels.get(self.scale, self.scale.value))
        if self.color is not None:
            parts.append("Màu" if self.color == ColorMode.COLOR else "Đen trắng")
        if self.page_range_mode is not None:
            if self.page_range_mode == PageRangeMode.ALL:
                parts.append("Tất cả tr.")
            elif self.page_range_mode == PageRangeMode.FIRST:
                parts.append("Tr. đầu")
            elif self.page_range_mode == PageRangeMode.ODD:
                parts.append("Tr. lẻ")
            elif self.page_range_mode == PageRangeMode.EVEN:
                parts.append("Tr. chẵn")
            else:
                parts.append(f"Tr. {self.page_range_custom or '?'}")
        if int(self.image_rotation) % 360 != 0:
            parts.append(f"Xoay {int(self.image_rotation) % 360}°")
        if abs(float(self.image_offset_x)) > 1e-4 or abs(float(self.image_offset_y)) > 1e-4:
            parts.append("Đã căn vị trí")
        if abs(float(self.image_scale) - 1.0) > 1e-4:
            parts.append(f"Tỷ lệ ảnh {int(round(self.image_scale * 100))}%")
        return ", ".join(parts)

    def reset(self) -> None:
        self.copies = None
        self.paper_size = None
        self.duplex = None
        self.orientation = None
        self.scale = None
        self.color = None
        self.page_range_mode = None
        self.page_range_custom = None
        self.image_rotation = 0
        self.image_offset_x = 0.0
        self.image_offset_y = 0.0
        self.image_scale = 1.0


@dataclass(frozen=True)
class HardwarePrintProfile:
    paper_size: PaperSize
    duplex: DuplexMode
    orientation: OrientationMode
    scale: ScaleMode
    color: ColorMode
    paper_bin: str = ""


@dataclass(frozen=True)
class EffectiveItemConfig:
    hardware: HardwarePrintProfile
    copies: int
    page_range_mode: PageRangeMode
    page_range_custom: str


def resolve_effective_config(global_cfg: PrintSettings, override: FileOverride) -> EffectiveItemConfig:
    hw = HardwarePrintProfile(
        paper_size=override.paper_size if override.paper_size is not None else global_cfg.paper_size,
        duplex=override.duplex if override.duplex is not None else global_cfg.duplex,
        orientation=override.orientation if override.orientation is not None else global_cfg.orientation,
        scale=override.scale if override.scale is not None else global_cfg.scale,
        color=override.color if override.color is not None else global_cfg.color,
        paper_bin=global_cfg.paper_bin,
    )
    copies = override.copies if override.copies is not None else global_cfg.copies
    pr_mode = override.page_range_mode if override.page_range_mode is not None else global_cfg.page_range_mode
    if override.page_range_mode is not None:
        pr_custom = override.page_range_custom or ""
    elif override.page_range_custom is not None:
        pr_custom = override.page_range_custom
    else:
        pr_custom = global_cfg.page_range_custom
    return EffectiveItemConfig(
        hardware=hw,
        copies=max(1, int(copies)),
        page_range_mode=pr_mode,
        page_range_custom=pr_custom,
    )


@dataclass
class QueueItem:
    id: str
    path: Path
    file_type: FileType
    checked: bool = True
    status: FileStatus = FileStatus.PENDING
    error_message: str = ""
    converted_pdf: Path | None = None
    source_page_count: int | None = None
    password_required: bool = False  # Chỉ giữ ở runtime, không bao giờ lưu ra đĩa
    override: FileOverride = field(default_factory=FileOverride)


@dataclass
class PrintSubJob:
    index: int
    pdf_path: Path
    hardware: HardwarePrintProfile
    engine_copies: int
    source_item_ids: list[str]
    total_pdf_pages: int
    blank_pages_added: int
    label: str


@dataclass
class BatchPlan:
    sub_jobs: list[PrintSubJob]
    total_files: int
    total_logical_pages: int
    total_pdf_pages: int
    total_blank_pages: int
    estimated_physical_sheets: int
