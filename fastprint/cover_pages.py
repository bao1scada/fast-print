# -*- coding: utf-8 -*-
"""Tạo tờ bìa phân cách lô in (Job Separator / Cover Sheet) bằng Pillow chuẩn font tiếng Việt."""
from __future__ import annotations

import os
import socket
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from fastprint.models import PaperSize

# 150 DPI portrait canvas dimensions (crisp monochrome text, tiny PDF size, ultra-fast encode)
_COVER_PAPER_PX: dict[PaperSize, tuple[int, int]] = {
    PaperSize.A4: (1240, 1754),
    PaperSize.A5: (874, 1240),
    PaperSize.A3: (1754, 2480),
    PaperSize.LETTER: (1275, 1650),
}

_MAX_LISTED_FILES = 28


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\tahomabd.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\tahoma.ttf",
        ]
    )
    for fp in candidates:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)] + "…"


def render_batch_cover_pdf(
    out_pdf: Path,
    paper_size: PaperSize,
    printer_name: str,
    file_names: Sequence[str],
    total_logical_pages: int,
    estimated_sheets: int,
    duplex_label: str = "",
    user_name: str | None = None,
) -> Path:
    """Render 1 trang phiếu phân cách lô in đơn sắc 150 DPI và lưu nguyên tử ra PDF."""
    target = Path(out_pdf)
    target.parent.mkdir(parents=True, exist_ok=True)

    w, h = _COVER_PAPER_PX.get(paper_size, _COVER_PAPER_PX[PaperSize.A4])
    scale = min(w / 1240.0, h / 1754.0)
    sx = lambda v: max(1, int(round(v * scale)))

    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    margin = sx(68)
    draw.rectangle([margin, margin, w - margin, h - margin], outline=(24, 24, 27), width=max(2, sx(3)))

    # Top accent bar (light ink monochrome header)
    header_h = sx(104)
    draw.rectangle([margin, margin, w - margin, margin + header_h], fill=(24, 24, 27))

    font_title = _load_font(sx(34), bold=True)
    font_sub = _load_font(sx(20), bold=False)
    font_label = _load_font(sx(20), bold=True)
    font_body = _load_font(sx(20), bold=False)
    font_list = _load_font(sx(18), bold=False)
    font_foot = _load_font(sx(16), bold=False)

    draw.text(
        (margin + sx(34), margin + sx(30)),
        "PHIẾU PHÂN CÁCH LÔ IN — FASTPRINT",
        fill=(255, 255, 255),
        font=font_title,
    )

    y = margin + header_h + sx(38)
    if user_name is None:
        user_part = os.environ.get("USERNAME") or os.environ.get("USER") or "Người dùng"
        host_part = socket.gethostname()
        owner_display = f"{user_part}  ({host_part})"
    else:
        owner_display = user_name

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    meta_rows = [
        ("Người in / Máy tính:", owner_display),
        ("Thời gian gửi lệnh:", now_str),
        ("Máy in đích:", printer_name or "(Mặc định)"),
        (
            "Quy mô lô in:",
            f"{len(file_names)} file  •  {total_logical_pages} trang nội dung  •  ~{estimated_sheets} tờ giấy",
        ),
    ]
    if duplex_label:
        meta_rows.append(("Chế độ in:", duplex_label))

    label_x = margin + sx(34)
    val_x = margin + sx(300)
    for label, value in meta_rows:
        draw.text((label_x, y), label, fill=(24, 24, 27), font=font_label)
        draw.text((val_x, y), _truncate(str(value), 62), fill=(39, 39, 42), font=font_body)
        y += sx(42)

    y += sx(14)
    draw.line([label_x, y, w - label_x, y], fill=(161, 161, 170), width=max(1, sx(2)))
    y += sx(28)

    draw.text((label_x, y), f"DANH SÁCH TÀI LIỆU ({len(file_names)} file):", fill=(24, 24, 27), font=font_label)
    y += sx(40)

    max_list_y = h - margin - sx(90)
    line_step = sx(32)
    listed = list(file_names[:_MAX_LISTED_FILES])
    hidden_count = max(0, len(file_names) - len(listed))

    for idx, fname in enumerate(listed, start=1):
        if y + line_step > max_list_y:
            hidden_count = len(file_names) - (idx - 1)
            break
        draw.text(
            (label_x + sx(8), y),
            f"{idx:2d}.  {_truncate(str(fname), 76)}",
            fill=(39, 39, 42),
            font=font_list,
        )
        y += line_step

    if hidden_count > 0:
        draw.text(
            (label_x + sx(8), y + sx(6)),
            f"... và {hidden_count} file khác trong cùng lô in này.",
            fill=(82, 82, 91),
            font=font_sub,
        )

    foot_y = h - margin - sx(48)
    draw.line([label_x, foot_y - sx(16), w - label_x, foot_y - sx(16)], fill=(212, 212, 216), width=1)
    draw.text(
        (label_x, foot_y),
        "Phiếu phân cách tự động giúp tránh lẫn tài liệu trên máy in dùng chung.",
        fill=(113, 113, 122),
        font=font_foot,
    )

    fd, tmp_name = tempfile.mkstemp(prefix="cover_", suffix=".pdf", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        img.save(str(tmp_path), format="PDF", resolution=150.0, quality=85)
        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise RuntimeError("Không tạo được file PDF tờ bìa phân cách.")
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target
