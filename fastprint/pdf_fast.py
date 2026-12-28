# -*- coding: utf-8 -*-
"""Động cơ PDF C++ tốc độ cao (pypdfium2) an toàn đa luồng với dự phòng pypdf tự động."""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Sequence

from pypdf import PdfReader, PdfWriter

logger = logging.getLogger("fastprint.pdf_fast")

# PDFium C++ library is not guaranteed thread-safe across concurrent document mutations/renders.
PDFIUM_LOCK = threading.RLock()


class PdfFastPasswordError(RuntimeError):
    """Mật khẩu PDF thiếu hoặc không đúng."""


def _is_password_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return "password" in low or "incorrect password" in low or "encrypted" in low


def _atomic_save_pdf_pdfium(doc, dest: Path) -> None:
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="pdfium_", suffix=".pdf", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        doc.save(str(tmp_path))
        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise RuntimeError("PDFium tạo file PDF rỗng.")
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_pypdf(writer: PdfWriter, dest: Path) -> None:
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="pypdf_", suffix=".pdf", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with open(tmp_path, "wb") as f:
            writer.write(f)
        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise RuntimeError("pypdf tạo file PDF rỗng.")
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def fast_pdf_info(path: Path, password: str | None = None) -> tuple[int, bool]:
    """Trả về (page_count, password_required) cực nhanh bằng pypdfium2, fallback pypdf."""
    resolved = Path(path)
    try:
        import pypdfium2 as pdfium

        with PDFIUM_LOCK:
            doc = None
            try:
                doc = pdfium.PdfDocument(str(resolved), password=password)
                count = len(doc)
                return count, False
            except Exception as exc:
                if _is_password_error(exc):
                    return 0, True
                raise
            finally:
                if doc is not None:
                    try:
                        doc.close()
                    except Exception:
                        pass
    except Exception as pdfium_exc:
        logger.debug("fast_pdf_info fallback pypdf cho '%s': %s", resolved.name, pdfium_exc)

    reader = PdfReader(str(resolved))
    if reader.is_encrypted:
        ok = reader.decrypt("")
        if not ok and password is not None:
            ok = reader.decrypt(password)
        if not ok:
            return 0, True
    return len(reader.pages), False


def fast_pdf_decrypt_to_file(src: Path, password: str, dest: Path) -> int:
    """Giải mã PDF bằng mật khẩu sang file đích tạm thời (atomic replace)."""
    resolved = Path(src)
    target = Path(dest)
    try:
        import pypdfium2 as pdfium

        with PDFIUM_LOCK:
            src_doc = None
            out_doc = None
            try:
                src_doc = pdfium.PdfDocument(str(resolved), password=password)
                count = len(src_doc)
                if count <= 0:
                    raise ValueError(f"File PDF '{resolved.name}' không có trang nào.")
                out_doc = pdfium.PdfDocument.new()
                out_doc.import_pages(src_doc)
                _atomic_save_pdf_pdfium(out_doc, target)
                return count
            except Exception as exc:
                if _is_password_error(exc):
                    raise PdfFastPasswordError(f"Mật khẩu không đúng cho '{resolved.name}'.") from exc
                raise
            finally:
                if out_doc is not None:
                    try:
                        out_doc.close()
                    except Exception:
                        pass
                if src_doc is not None:
                    try:
                        src_doc.close()
                    except Exception:
                        pass
    except PdfFastPasswordError:
        raise
    except Exception as pdfium_exc:
        logger.debug("fast_pdf_decrypt_to_file fallback pypdf cho '%s': %s", resolved.name, pdfium_exc)

    reader = PdfReader(str(resolved))
    if reader.is_encrypted:
        if not reader.decrypt(password):
            raise PdfFastPasswordError(f"Mật khẩu không đúng cho '{resolved.name}'.")
    count = len(reader.pages)
    if count <= 0:
        raise ValueError(f"File PDF '{resolved.name}' không có trang nào.")
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    _atomic_write_pypdf(writer, target)
    return count


def fast_pdf_merge(
    ops: Sequence[tuple[Path, list[int], bool]],
    out_path: Path,
) -> tuple[int, int]:
    """Gộp nhiều tài liệu/trang PDF kèm tùy chọn chèn trang trắng sau mỗi mục.

    ops: danh sách (pdf_path, selected_zero_based_pages, add_trailing_blank).
    Trả về (total_pdf_pages, blank_pages_added).
    """
    if not ops:
        raise ValueError("Không có tài liệu nào để gộp.")

    target = Path(out_path)
    try:
        import pypdfium2 as pdfium

        with PDFIUM_LOCK:
            dest = pdfium.PdfDocument.new()
            docs: dict[str, object] = {}
            total_pages = 0
            blanks = 0
            try:
                for pdf_path, pages, add_blank in ops:
                    key = str(Path(pdf_path).resolve())
                    src_doc = docs.get(key)
                    if src_doc is None:
                        src_doc = pdfium.PdfDocument(key)
                        docs[key] = src_doc
                    if pages:
                        dest.import_pages(src_doc, pages=list(pages))
                        total_pages += len(pages)
                        last_idx = pages[-1]
                        pw, ph = src_doc[last_idx].get_size()  # type: ignore[index]
                    else:
                        pw, ph = 595.28, 841.89
                    if add_blank:
                        dest.new_page(float(pw), float(ph))
                        blanks += 1
                        total_pages += 1
                _atomic_save_pdf_pdfium(dest, target)
                return total_pages, blanks
            finally:
                for d in docs.values():
                    try:
                        d.close()  # type: ignore[attr-defined]
                    except Exception:
                        pass
                try:
                    dest.close()
                except Exception:
                    pass
    except Exception as pdfium_exc:
        logger.debug("fast_pdf_merge fallback pypdf cho '%s': %s", target.name, pdfium_exc)

    writer = PdfWriter()
    readers: dict[str, PdfReader] = {}
    total_pages = 0
    blanks = 0
    try:
        for pdf_path, pages, add_blank in ops:
            key = str(Path(pdf_path).resolve())
            rd = readers.get(key)
            if rd is None:
                rd = PdfReader(key)
                if rd.is_encrypted:
                    rd.decrypt("")
                readers[key] = rd
            last_w, last_h = 595.28, 841.89
            for p_idx in pages:
                page = rd.pages[p_idx]
                writer.add_page(page)
                last_w = float(page.mediabox.width)
                last_h = float(page.mediabox.height)
                total_pages += 1
            if add_blank:
                writer.add_blank_page(width=last_w, height=last_h)
                blanks += 1
                total_pages += 1
        _atomic_write_pypdf(writer, target)
        return total_pages, blanks
    finally:
        readers.clear()


def fast_pdf_split_odd_even(
    src_pdf: Path,
    output_dir: Path,
    prefix: str = "mdup",
) -> tuple[Path, Path | None]:
    """Tách file PDF thành trang lẻ (mặt 1) và trang chẵn đảo ngược (mặt 2) cực nhanh."""
    resolved = Path(src_pdf)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    odd_path = out_dir / f"{prefix}_odd.pdf"
    even_path = out_dir / f"{prefix}_even.pdf"

    try:
        import pypdfium2 as pdfium

        with PDFIUM_LOCK:
            src_doc = None
            odd_doc = None
            even_doc = None
            try:
                src_doc = pdfium.PdfDocument(str(resolved))
                total = len(src_doc)
                if total <= 0:
                    raise ValueError(f"File PDF '{resolved.name}' không có trang nào.")
                odd_indices = [i for i in range(total) if i % 2 == 0]
                even_indices = [i for i in range(total - 1, -1, -1) if i % 2 == 1]
                odd_doc = pdfium.PdfDocument.new()
                odd_doc.import_pages(src_doc, pages=odd_indices)
                _atomic_save_pdf_pdfium(odd_doc, odd_path)
                if not even_indices:
                    return odd_path, None
                even_doc = pdfium.PdfDocument.new()
                even_doc.import_pages(src_doc, pages=even_indices)
                _atomic_save_pdf_pdfium(even_doc, even_path)
                return odd_path, even_path
            finally:
                for d in (even_doc, odd_doc, src_doc):
                    if d is not None:
                        try:
                            d.close()
                        except Exception:
                            pass
    except Exception as pdfium_exc:
        logger.debug("fast_pdf_split_odd_even fallback pypdf cho '%s': %s", resolved.name, pdfium_exc)

    reader = PdfReader(str(resolved))
    if reader.is_encrypted:
        reader.decrypt("")
    total = len(reader.pages)
    if total <= 0:
        raise ValueError(f"File PDF '{resolved.name}' không có trang nào.")
    odd_writer = PdfWriter()
    even_pages = []
    for idx in range(total):
        page = reader.pages[idx]
        if idx % 2 == 0:
            odd_writer.add_page(page)
        else:
            even_pages.append(page)
    _atomic_write_pypdf(odd_writer, odd_path)
    if not even_pages:
        return odd_path, None
    even_writer = PdfWriter()
    for page in reversed(even_pages):
        even_writer.add_page(page)
    _atomic_write_pypdf(even_writer, even_path)
    return odd_path, even_path


def fast_pdf_non_blank_indices(
    pdf_path: Path,
    candidate_indices: list[int],
    ink_threshold: float = 0.0004,
) -> list[int]:
    """Lọc bỏ trang trắng bằng cách render siêu nhỏ 24 DPI grayscale qua PDFium.

    Luôn giữ lại ít nhất trang đầu tiên nếu toàn bộ trang đều trắng để không làm sập lệnh in.
    """
    if not candidate_indices:
        return []
    resolved = Path(pdf_path)
    kept: list[int] = []
    try:
        import pypdfium2 as pdfium

        scale = 24.0 / 72.0
        with PDFIUM_LOCK:
            doc = None
            try:
                doc = pdfium.PdfDocument(str(resolved))
                total = len(doc)
                for idx in candidate_indices:
                    if idx < 0 or idx >= total:
                        continue
                    page = doc[idx]
                    bitmap = page.render(scale=scale, grayscale=True)
                    try:
                        pil_img = bitmap.to_pil()
                        hist = pil_img.histogram()
                        total_px = max(1, pil_img.width * pil_img.height)
                        # Count pixels darker than 245 (0..244)
                        ink_px = sum(hist[:245])
                        if (ink_px / total_px) >= ink_threshold:
                            kept.append(idx)
                    finally:
                        try:
                            bitmap.close()
                        except Exception:
                            pass
            finally:
                if doc is not None:
                    try:
                        doc.close()
                    except Exception:
                        pass
    except Exception as exc:
        logger.debug("Không lọc được trang trắng '%s' (%s) — giữ nguyên toàn bộ.", resolved.name, exc)
        return list(candidate_indices)

    return kept if kept else [candidate_indices[0]]
