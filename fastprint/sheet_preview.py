# -*- coding: utf-8 -*-
"""Dựng ảnh xem trước nguyên tờ giấy tốc độ cao (LRU handle cache, TIFF O(1) seek, JPEG modal, prefetch)."""
from __future__ import annotations

import base64
import io
import logging
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from fastprint.models import ColorMode, OrientationMode, PaperSize, ScaleMode
from fastprint.pdf_fast import PDFIUM_LOCK
from fastprint.printer_discovery import get_printer_margins_mm

logger = logging.getLogger("fastprint.preview")

_PAPER_MM: dict[PaperSize, tuple[float, float]] = {
    PaperSize.A4: (210.0, 297.0),
    PaperSize.A5: (148.0, 210.0),
    PaperSize.A3: (297.0, 420.0),
    PaperSize.LETTER: (215.9, 279.4),
}

_PREVIEW_CACHE_MAX = 96
_DOC_CACHE_MAX = 4
_cache_lock = threading.Lock()
_preview_cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_doc_cache: OrderedDict[tuple[Any, ...], Any] = OrderedDict()
_prefetch_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="FastPrint-Prefetch")


def clear_preview_cache() -> None:
    with _cache_lock:
        _preview_cache.clear()
        docs = list(_doc_cache.values())
        _doc_cache.clear()
    with PDFIUM_LOCK:
        for d in docs:
            try:
                d.close()
            except Exception:
                pass


def _get_cached_pdf_doc(resolved: Path, st: Any, password: str | None) -> Any:
    """Giữ handle PDFium đang mở trong LRU nhỏ để lật trang mượt tức thì (không mở lại file)."""
    import pypdfium2 as pdfium

    doc_key = (str(resolved), st.st_mtime_ns, st.st_size, bool(password))
    with _cache_lock:
        doc = _doc_cache.get(doc_key)
        if doc is not None:
            _doc_cache.move_to_end(doc_key)
            return doc

    new_doc = pdfium.PdfDocument(str(resolved), password=password)
    evicted: list[Any] = []
    with _cache_lock:
        existing = _doc_cache.get(doc_key)
        if existing is not None:
            _doc_cache.move_to_end(doc_key)
            evicted.append(new_doc)
            return existing
        _doc_cache[doc_key] = new_doc
        while len(_doc_cache) > _DOC_CACHE_MAX:
            _old_k, old_d = _doc_cache.popitem(last=False)
            evicted.append(old_d)
    for d in evicted:
        try:
            d.close()
        except Exception:
            pass
    return new_doc


def _encode_sheet(sheet: Image.Image, max_px: int) -> tuple[str, str]:
    """Thumbnail <=600px xuất PNG nén nhanh (compress_level=1); modal lớn xuất JPEG q=88 siêu tốc."""
    buf = io.BytesIO()
    if int(max_px) > 600:
        sheet.save(buf, format="JPEG", quality=88, subsampling=0)
        mime = "image/jpeg"
    else:
        sheet.save(buf, format="PNG", compress_level=1, optimize=False)
        mime = "image/png"
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:{mime};base64,{b64}", mime


def _dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    color: tuple[int, int, int],
    dash: int = 6,
    gap: int = 4,
    width: int = 1,
) -> None:
    x0, y0, x1, y1 = box
    x = x0
    while x < x1:
        nx = min(x1, x + dash)
        draw.line([(x, y0), (nx, y0)], fill=color, width=width)
        draw.line([(x, y1), (nx, y1)], fill=color, width=width)
        x += dash + gap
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
    fit_ratio = min(area_w / max(1, scaled.width), area_h / max(1, scaled.height))
    if scale_mode == ScaleMode.SHRINK:
        ratio = min(1.0, fit_ratio) * max(0.2, min(3.0, float(image_scale)))
    else:
        ratio = fit_ratio * max(0.2, min(3.0, float(image_scale)))

    draw_w = max(1, int(round(scaled.width * ratio)))
    draw_h = max(1, int(round(scaled.height * ratio)))
    resample = Image.Resampling.BILINEAR if max_px <= 500 else Image.Resampling.BICUBIC
    if draw_w == scaled.width and draw_h == scaled.height:
        resized = scaled
    else:
        resized = scaled.resize((draw_w, draw_h), resample)

    off_px_x = int(round(float(image_offset_x) * area_w * 0.5))
    off_px_y = int(round(float(image_offset_y) * area_h * 0.5))
    paste_x = area_x0 + (area_w - draw_w) // 2 + off_px_x
    paste_y = area_y0 + (area_h - draw_h) // 2 + off_px_y

    # Clip pasted image to printable rectangle directly using paste crop (avoids extra full-canvas composite!)
    vis_x0 = max(area_x0, paste_x)
    vis_y0 = max(area_y0, paste_y)
    vis_x1 = min(area_x1, paste_x + draw_w)
    vis_y1 = min(area_y1, paste_y + draw_h)
    if vis_x1 > vis_x0 and vis_y1 > vis_y0:
        crop_box = (vis_x0 - paste_x, vis_y0 - paste_y, vis_x1 - paste_x, vis_y1 - paste_y)
        sheet.paste(resized.crop(crop_box) if crop_box != (0, 0, draw_w, draw_h) else resized, (vis_x0, vis_y0))

    draw = ImageDraw.Draw(sheet)
    _dashed_rect(draw, (area_x0, area_y0, area_x1, area_y1), color=(148, 163, 184), dash=5, gap=4, width=1)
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
    """Render 1 trang PDF (1-indexed) lên ảnh tờ giấy kèm lề máy in, có LRU cache & PDFium handle cache."""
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

    with PDFIUM_LOCK:
        doc = _get_cached_pdf_doc(resolved, st, password)
        page_count = len(doc)
        if page_count <= 0:
            raise ValueError("File PDF không có trang nào.")
        safe_idx = max(1, min(page_count, int(page_index)))
        page = doc[safe_idx - 1]
        pw, ph = page.get_size()
        render_scale = max(0.5, min(4.0, float(max_px) / max(1.0, max(pw, ph))))
        bitmap = page.render(scale=render_scale, grayscale=(color_mode == ColorMode.MONOCHROME))
        try:
            pil_page = bitmap.to_pil().copy()
        finally:
            try:
                bitmap.close()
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

    data_url, _mime = _encode_sheet(sheet, int(max_px))
    result: dict[str, Any] = {
        "data_url": data_url,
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


def prefetch_pdf_sheet_preview(
    pdf_path: Path,
    page_index: int,
    paper_size: PaperSize = PaperSize.A4,
    orientation: OrientationMode = OrientationMode.AUTO,
    scale_mode: ScaleMode = ScaleMode.FIT,
    color_mode: ColorMode = ColorMode.COLOR,
    printer_name: str = "",
    max_px: int = 560,
    password: str | None = None,
) -> None:
    """Nạp sẵn trang kế tiếp vào cache nền để lật trang cảm giác tức thì."""
    if page_index < 1:
        return

    def _task() -> None:
        try:
            render_pdf_sheet_preview(
                pdf_path=pdf_path,
                page_index=page_index,
                paper_size=paper_size,
                orientation=orientation,
                scale_mode=scale_mode,
                color_mode=color_mode,
                printer_name=printer_name,
                max_px=max_px,
                password=password,
            )
        except Exception:
            pass

    try:
        _prefetch_executor.submit(_task)
    except RuntimeError:
        pass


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
    """Render ảnh (TIFF O(1) seek, LRU cache, xoay, căn chỉnh vị trí) lên tờ giấy kèm lề."""
    resolved = Path(image_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Không tìm thấy ảnh để xem trước: {resolved}")

    st = resolved.stat()
    rot = int(image_rotation) % 360
    cache_key = (
        "img",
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
        rot,
        round(float(image_offset_x), 3),
        round(float(image_offset_y), 3),
        round(float(image_scale), 3),
    )
    with _cache_lock:
        if cache_key in _preview_cache:
            _preview_cache.move_to_end(cache_key)
            return dict(_preview_cache[cache_key])

    with Image.open(resolved) as img:
        page_count = int(getattr(img, "n_frames", 1) or 1)
        if page_count <= 0:
            raise ValueError("File ảnh không chứa dữ liệu trang.")
        safe_idx = max(1, min(page_count, int(page_index)))
        if page_count > 1:
            img.seek(safe_idx - 1)
        try:
            if getattr(img, "format", "").upper() == "JPEG":
                img.draft("RGB", (int(max_px), int(max_px)))
        except Exception:
            pass
        frame = ImageOps.exif_transpose(img).copy()

    if frame.mode in ("RGBA", "LA") or (frame.mode == "P" and "transparency" in frame.info):
        rgba = frame.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        frame = bg
    else:
        frame = frame.convert("RGB")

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

    data_url, _mime = _encode_sheet(sheet, int(max_px))
    result: dict[str, Any] = {
        "data_url": data_url,
        "page_count": page_count,
        "page_index": safe_idx,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "margins_mm": margins,
        "is_image": True,
    }
    with _cache_lock:
        _preview_cache[cache_key] = result
        while len(_preview_cache) > _PREVIEW_CACHE_MAX:
            _preview_cache.popitem(last=False)
    return dict(result)
