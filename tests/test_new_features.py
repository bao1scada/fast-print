# -*- coding: utf-8 -*-
"""Unit tests cho các tính năng mới: PasswordStore, SheetPreview, PrinterStatus, Manual Duplex."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

from fastprint.converter import ConversionOptions, DocumentConverter, PdfPasswordRequiredError
from fastprint.models import ColorMode, FileType, OrientationMode, PaperSize, ScaleMode
from fastprint.password_store import PasswordStore
from fastprint.print_engine import split_pdf_odd_even
from fastprint.printer_discovery import format_printer_status, get_printer_margins_mm
from fastprint.sheet_preview import clear_preview_cache, render_image_sheet_preview, render_pdf_sheet_preview


def _make_encrypted_pdf(path: Path, password: str, pages: int = 2) -> Path:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.encrypt(password)
    with open(path, "wb") as f:
        writer.write(f)
    return path


def _make_plain_pdf(path: Path, pages: int = 4) -> Path:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    with open(path, "wb") as f:
        writer.write(f)
    return path


def test_password_store_and_pdf_unlock(tmp_path: Path):
    enc = _make_encrypted_pdf(tmp_path / "secret.pdf", "bao123", pages=2)
    conv = DocumentConverter(tmp_path / "cache")

    with pytest.raises(PdfPasswordRequiredError):
        conv.convert_pdf_check(enc)

    store = PasswordStore()
    store.set_password(enc, "wrong")
    with pytest.raises(PdfPasswordRequiredError):
        conv.convert_pdf_check(enc, password_candidates=store.get_candidates(enc))

    store.set_password(enc, "bao123", apply_all=True)
    res = conv.convert(enc, FileType.PDF, ConversionOptions(), password_candidates=store.get_candidates(enc))
    assert res.page_count == 2
    assert res.pdf_path.is_file()
    assert not PdfReader(str(res.pdf_path)).is_encrypted


def test_printer_status_and_margins_fallback():
    assert format_printer_status(0) == "Sẵn sàng"
    assert format_printer_status(0x00000008) == "Kẹt giấy"
    assert format_printer_status(0x00000010) == "Hết giấy"
    assert format_printer_status(0x00000080) == "Ngoại tuyến"
    assert format_printer_status(0x00000001) == "Tạm dừng"
    assert format_printer_status(0x00000400) == "Đang in"
    assert format_printer_status(0x00000002) == "Lỗi"

    margins = get_printer_margins_mm("")
    assert set(margins.keys()) == {"left", "right", "top", "bottom"}
    assert all(v >= 0 for v in margins.values())


def test_sheet_preview_pdf_and_image(tmp_path: Path):
    clear_preview_cache()
    pdf = _make_plain_pdf(tmp_path / "doc.pdf", pages=3)
    res_pdf = render_pdf_sheet_preview(
        pdf,
        page_index=2,
        paper_size=PaperSize.A4,
        orientation=OrientationMode.PORTRAIT,
        scale_mode=ScaleMode.FIT,
        color_mode=ColorMode.MONOCHROME,
        max_px=320,
    )
    assert res_pdf["data_url"].startswith("data:image/png;base64,")
    assert res_pdf["page_count"] == 3
    assert res_pdf["page_index"] == 2
    assert res_pdf["width_mm"] == 210.0

    img = tmp_path / "photo.png"
    Image.new("RGB", (400, 200), (30, 120, 220)).save(img)
    res_img = render_image_sheet_preview(
        img,
        paper_size=PaperSize.A5,
        orientation=OrientationMode.AUTO,
        max_px=320,
        image_rotation=90,
    )
    assert res_img["data_url"].startswith("data:image/png;base64,")
    assert res_img["is_image"] is True


def test_split_pdf_odd_even_for_manual_duplex(tmp_path: Path):
    pdf = _make_plain_pdf(tmp_path / "four.pdf", pages=4)
    odd_pdf, even_pdf = split_pdf_odd_even(pdf, tmp_path / "out")
    assert len(PdfReader(str(odd_pdf)).pages) == 2
    assert even_pdf is not None
    assert len(PdfReader(str(even_pdf)).pages) == 2

    one = _make_plain_pdf(tmp_path / "one.pdf", pages=1)
    odd1, even1 = split_pdf_odd_even(one, tmp_path / "out1")
    assert len(PdfReader(str(odd1)).pages) == 1
    assert even1 is None
