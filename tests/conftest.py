# -*- coding: utf-8 -*-
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfWriter


def make_pdf(path: Path, page_count: int, width: float = 595.0, height: float = 842.0) -> Path:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=width, height=height)
    with open(path, "wb") as f:
        writer.write(f)
    return path


def make_encrypted_pdf(path: Path, password: str = "secret") -> Path:
    writer = PdfWriter()
    writer.add_blank_page(width=595.0, height=842.0)
    writer.encrypt(password)
    with open(path, "wb") as f:
        writer.write(f)
    return path


@pytest.fixture
def sample_pdf_1p(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "doc_1p.pdf", 1)


@pytest.fixture
def sample_pdf_2p(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "doc_2p.pdf", 2)


@pytest.fixture
def sample_pdf_3p(tmp_path: Path) -> Path:
    return make_pdf(tmp_path / "doc_3p.pdf", 3)


@pytest.fixture
def encrypted_pdf(tmp_path: Path) -> Path:
    return make_encrypted_pdf(tmp_path / "locked.pdf", "secret123")


@pytest.fixture
def corrupt_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "corrupt.pdf"
    p.write_bytes(b"NOT A VALID PDF FILE %%%")
    return p


@pytest.fixture
def sample_png_rgba(tmp_path: Path) -> Path:
    p = tmp_path / "transparent.png"
    img = Image.new("RGBA", (600, 400), (255, 0, 0, 128))
    img.save(p, format="PNG")
    return p


@pytest.fixture
def sample_jpeg_exif_rotated(tmp_path: Path) -> Path:
    # Stored as landscape (800x400), EXIF Orientation=6 (Rotate 90 CW) -> portrait (400x800)
    p = tmp_path / "exif_rot.jpg"
    img = Image.new("RGB", (800, 400), (40, 120, 200))
    exif = Image.Exif()
    exif[0x0112] = 6
    img.save(p, format="JPEG", exif=exif.tobytes())
    return p


@pytest.fixture
def sample_multipage_tiff(tmp_path: Path) -> Path:
    p = tmp_path / "multi.tif"
    f1 = Image.new("RGB", (500, 700), (200, 200, 200))
    f2 = Image.new("RGB", (700, 500), (180, 220, 180))
    f1.save(p, format="TIFF", save_all=True, append_images=[f2])
    return p
