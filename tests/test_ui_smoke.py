# -*- coding: utf-8 -*-
"""Smoke tests cho giao diện WebView2 và cầu nối FastPrintApi."""
from __future__ import annotations

from pathlib import Path

from PIL import Image
from pypdf import PdfWriter

from fastprint.paths import get_app_paths
from fastprint.webui.bridge import FastPrintApi
from fastprint.webui.window import locate_web_index


def _make_pdf(path: Path, pages: int = 2) -> Path:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=595, height=842)
    with open(path, "wb") as f:
        w.write(f)
    return path


def test_web_assets_exist():
    paths = get_app_paths()
    index = locate_web_index(paths)
    assert index.is_file()
    web_root = index.parent
    for rel in (
        "css/tokens.css",
        "css/app.css",
        "js/bridge.js",
        "js/settings.js",
        "js/queue.js",
        "js/preview.js",
        "js/app.js",
    ):
        assert (web_root / rel).is_file(), f"Thiếu asset {rel}"


def test_api_queue_settings_preview_roundtrip(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    api = FastPrintApi(paths=paths)

    pdf = _make_pdf(tmp_path / "hop_dong_1.pdf", pages=3)
    img_path = tmp_path / "scan_01.png"
    Image.new("RGB", (300, 200), (220, 235, 255)).save(img_path)

    state = api.add_paths([str(pdf), str(img_path)], recursive=False)
    assert state["total_items"] == 2
    assert state["checked_count"] == 2

    # Settings update + reset
    updated = api.update_settings({"copies": 3, "paper_size": "A5", "manual_duplex": True})
    assert updated["copies"] == 3
    assert updated["paper_size"] == "A5"
    assert updated["manual_duplex"] is True

    # Override + placement
    pdf_item = next(x for x in state["items"] if x["file_type"] == "pdf")
    img_item = next(x for x in state["items"] if x["file_type"] == "image")
    st2 = api.update_item_override(pdf_item["id"], {"copies": 5, "color": "color"})
    assert next(x for x in st2["items"] if x["id"] == pdf_item["id"])["effective_copies"] == 5

    api.update_image_placement(img_item["id"], {"rotation": 90, "offset_x": 0.1, "offset_y": -0.1, "scale": 1.1})
    prev = api.get_sheet_preview(img_item["id"], page_index=1, max_px=300)
    assert prev["data_url"].startswith("data:image/png;base64,")
    assert prev["is_image"] is True
    assert prev["placement"]["rotation"] == 90

    # Save / load queue
    qfile = tmp_path / "queue.fpqueue.json"
    api.save_queue_to_file(qfile)
    api.clear_queue()
    assert api.get_state()["total_items"] == 0
    reloaded = api.load_queue_from_file(qfile)
    assert reloaded["total_items"] == 2
