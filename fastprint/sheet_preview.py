# -*- coding: utf-8 -*-
"""Dựng ảnh xem trước nguyên tờ giấy (kèm lề vật lý máy in & khung nét đứt vùng in)."""
from __future__ import annotations

import base64
import io
import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps, ImageSequence

from fastprint.models import ColorMode, OrientationMode, PaperSize, ScaleMode
from fastprint.printer_discovery import get_printer_margins_mm

logger = logging.getLogger("fastprint.preview")

_PAPER_MM: dict[PaperSize, tuple[float, float]] = {
    PaperSize.A4: (210.0, 297.0),
    PaperSize.A5: (148.0, 210.0),
}

_PREVIEW_CACHE_MAX = 48
_cache_lock = threading.Lock()
_preview_cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()


def clear_preview_cache() -> None:
    with _cache_lock:
        _preview_cache.clear()


def _dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    color: tuple[int, int, int],
    dash: int = 6,
    gap: int = 4,
    width: int = 1,
) -> None:
    x0, y0, x1, y1 = box
    # Top & Bottom
    x = x0
    while x < x1:
        nx = min(x1, x + dash)
        draw.line([(x, y0), (nx, y0)], fill=color, width=width)
        draw.line([(x, y1), (nx, y1)], fill=color, width=width)
        x += dash + gap
    # Left & Right
    y = y0
    while y < y1:
        ny = min(y1, y + dash)
        draw.line([(x0, y), (x0, ny)], fill=color, width=width)
        draw.line([(x1, y), (x1, ny)], fill=color, width=width)
        y += dash + gap


def _apply_color_mode(img: Image.Image, color_mode: ColorMode) -> Image.Image:
    if color_mode == ColorMode.MONOCHROME:
        return img.convert("L").convert("RGB")
    return img.convert("RGB")


def _sheet_dimensions_mm(
    paper_size: PaperSize,
    orientation: OrientationMode,
    content_w: float,
    content_h: float,
) -> tuple[float, float]:
    base_w, base_h = _PAPER_MM.get(paper_size, _PAPER_MM[PaperSize.A4])
    if orientation == OrientationMode.LANDSCAPE:
        return base_h, base_w
    if orientation == OrientationMode.PORTRAIT:
        return base_w, base_h
    if content_w > content_h * 1.02:
        return base_h, base_w
    return base_w, base_h


def _render_on_sheet(
    content_img: Image.Image,
    paper_size: PaperSize,
    orientation: OrientationMode,
    scale_mode: ScaleMode,
    color_mode: ColorMode,
    margins_mm: dict[str, float],
    max_px: int,
    image_offset_x: float = 0.0,
    image_offset_y: float = 0.0,
    image_scale: float = 1.0,
) -> tuple[Image.Image, float, float]:
    sheet_w_mm, sheet_h_mm = _sheet_dimensions_mm(
        paper_size, orientation, float(content_img.width), float(content_img.height)
    )
    if sheet_w_mm >= sheet_h_mm:
        canvas_w = max_px
        canvas_h = max(1, int(round(max_px * sheet_h_mm / sheet_w_mm)))
    else:
        canvas_h = max_px
        canvas_w = max(1, int(round(max_px * sheet_w_mm / sheet_h_mm)))

    px_per_mm_x = canvas_w / sheet_w_mm
    px_per_mm_y = canvas_h / sheet_h_mm

    m_left = int(round(margins_mm.get("left", 4.2) * px_per_mm_x))
    m_right = int(round(margins_mm.get("right", 4.2) * px_per_mm_x))
    m_top = int(round(margins_mm.get("top", 4.2) * px_per_mm_y))
    m_bottom = int(round(margins_mm.get("bottom", 4.2) * px_per_mm_y))

    area_x0 = max(1, m_left)
    area_y0 = max(1, m_top)
    area_x1 = max(area_x0 + 1, canvas_w - m_right - 1)
    area_y1 = max(area_y0 + 1, canvas_h - m_bottom - 1)
    area_w = max(1, area_x1 - area_x0)
    area_h = max(1, area_y1 - area_y0)

    sheet = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))

    scaled = _apply_color_mode(content_img, color_mode)
    base_ratio = min(area_w / max(1, scaled.width), area_h / max(1, scaled.height))
    if scale_mode == ScaleMode.ACTUAL:
        ratio = base_ratio * max(0.2, min(3.0, float(image_scale)))
    else:
        ratio = base_ratio * max(0.2, min(3.0, float(image_scale)))

    draw_w = max(1, int(round(scaled.width * ratio)))
    draw_h = max(1, int(round(scaled.height * ratio)))
    resized = scaled.resize((draw_w, draw_h), Image.Resampling.LANCZOS)

    # Offset is normalized fraction (-1.0..1.0) of printable area size
    off_px_x = int(round(float(image_offset_x) * area_w * 0.5))
    off_px_y = int(round(float(image_offset_y) * area_h * 0.5))
    paste_x = area_x0 + (area_w - draw_w) // 2 + off_px_x
    paste_y = area_y0 + (area_h - draw_h) // 2 + off_px_y

    # Clip pasted image to sheet printable rectangle
    clip_layer = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
    clip_layer.paste(resized, (paste_x, paste_y))
    mask = Image.new("L", (canvas_w, canvas_h), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rectangle([area_x0, area_y0, area_x1, area_y1], fill=255)
    sheet = Image.composite(clip_layer, sheet, mask)

    draw = ImageDraw.Draw(sheet)
    # Subtle dashed printable-area outline
    _dashed_rect(draw, (area_x0, area_y0, area_x1, area_y1), color=(148, 163, 184), dash=5, gap=4, width=1)
    # Outer crisp paper edge
    draw.rectangle([0, 0, canvas_w - 1, canvas_h - 1], outline=(203, 213, 225), width=1)

    return sheet, sheet_w_mm, sheet_h_mm


def render_pdf_sheet_preview(
    pdf_path: Path,
    page_index: int = 1,
    paper_size: PaperSize = PaperSize.A4,
    orientation: OrientationMode = OrientationMode.AUTO,
    scale_mode: ScaleMode = ScaleMode.FIT,
    color_mode: ColorMode = ColorMode.COLOR,
    printer_name: str = "",
    max_px: int = 560,
    password: str | None = None,
) -> dict[str, Any]:
    """Render 1 trang PDF (1-indexed) lên ảnh tờ giấy kèm lề máy in, trả về data URL PNG."""
    resolved = Path(pdf_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Không tìm thấy PDF để xem trước: {resolved}")

    st = resolved.stat()
    cache_key = (
        "pdf",
        str(resolved),
        st.st_mtime_ns,
        st.st_size,
        int(page_index),
        paper_size.value,
        orientation.value,
        scale_mode.value,
        color_mode.value,
        printer_name,
        int(max_px),
        bool(password),
    )
    with _cache_lock:
        if cache_key in _preview_cache:
            _preview_cache.move_to_end(cache_key)
            return dict(_preview_cache[cache_key])

    import pypdfium2 as pdfium

    doc = None
    try:
        doc = pdfium.PdfDocument(str(resolved), password=password)
        page_count = len(doc)
        if page_count <= 0:
            raise ValueError("File PDF không có trang nào.")
        safe_idx = max(1, min(page_count, int(page_index)))
        page = doc[safe_idx - 1]
        pw, ph = page.get_size()
        render_scale = max(0.5, min(4.5, (max_px * 1.15) / max(1.0, max(pw, ph))))
        bitmap = page.render(scale=render_scale)
        pil_page = bitmap.to_pil()
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass

    margins = get_printer_margins_mm(printer_name)
    sheet, w_mm, h_mm = _render_on_sheet(
        content_img=pil_page,
        paper_size=paper_size,
        orientation=orientation,
        scale_mode=scale_mode,
        color_mode=color_mode,
        margins_mm=margins,
        max_px=int(max_px),
    )

    buf = io.BytesIO()
    sheet.save(buf, format="PNG", optimize=False)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    result: dict[str, Any] = {
        "data_url": f"data:image/png;base64,{b64}",
        "page_count": page_count,
        "page_index": safe_idx,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "margins_mm": margins,
        "is_image": False,
    }
    with _cache_lock:
        _preview_cache[cache_key] = result
        while len(_preview_cache) > _PREVIEW_CACHE_MAX:
            _preview_cache.popitem(last=False)
    return dict(result)


def render_image_sheet_preview(
    image_path: Path,
    page_index: int = 1,
    paper_size: PaperSize = PaperSize.A4,
    orientation: OrientationMode = OrientationMode.AUTO,
    scale_mode: ScaleMode = ScaleMode.FIT,
    color_mode: ColorMode = ColorMode.COLOR,
    printer_name: str = "",
    max_px: int = 560,
    image_rotation: int = 0,
    image_offset_x: float = 0.0,
    image_offset_y: float = 0.0,
    image_scale: float = 1.0,
) -> dict[str, Any]:
    """Render ảnh (hỗ trợ TIFF nhiều trang, xoay, căn chỉnh vị trí) lên tờ giấy kèm lề."""
    resolved = Path(image_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Không tìm thấy ảnh để xem trước: {resolved}")

    with Image.open(resolved) as img:
        frames = [ImageOps.exif_transpose(f).copy() for f in ImageSequence.Iterator(img)]

    page_count = len(frames)
    if page_count <= 0:
        raise ValueError("File ảnh không chứa dữ liệu trang.")
    safe_idx = max(1, min(page_count, int(page_index)))
    frame = frames[safe_idx - 1]
    if frame.mode in ("RGBA", "LA") or (frame.mode == "P" and "transparency" in frame.info):
        rgba = frame.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        frame = bg
    else:
        frame = frame.convert("RGB")

    rot = int(image_rotation) % 360
    if rot != 0:
        frame = frame.rotate(-rot, expand=True)

    margins = get_printer_margins_mm(printer_name)
    sheet, w_mm, h_mm = _render_on_sheet(
        content_img=frame,
        paper_size=paper_size,
        orientation=orientation,
        scale_mode=scale_mode,
        color_mode=color_mode,
        margins_mm=margins,
        max_px=int(max_px),
        image_offset_x=image_offset_x,
        image_offset_y=image_offset_y,
        image_scale=image_scale,
    )

    buf = io.BytesIO()
    sheet.save(buf, format="PNG", optimize=False)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "data_url": f"data:image/png;base64,{b64}",
        "page_count": page_count,
        "page_index": safe_idx,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "margins_mm": margins,
        "is_image": True,
    }
