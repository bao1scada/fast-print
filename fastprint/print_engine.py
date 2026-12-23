# -*- coding: utf-8 -*-
"""Động cơ in kép: SumatraPDF (chính, vector siêu tốc) + PyPDFium2/Win32 GDI (dự phòng)."""
from __future__ import annotations

import logging
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from fastprint.models import (
    ColorMode,
    DuplexMode,
    HardwarePrintProfile,
    OrientationMode,
    PaperSize,
    PrintSubJob,
    ScaleMode,
)
from fastprint.paths import AppPaths, locate_sumatra_pdf

logger = logging.getLogger("fastprint.engine")


class PrintEngineError(RuntimeError):
    """Lỗi khi đẩy tài liệu xuống máy in."""


@dataclass
class PrintJobResult:
    sub_job_index: int
    engine_name: str
    success: bool
    elapsed_ms: float
    command: list[str] | None = None
    error: str = ""


class PrintBackend(ABC):
    name: str

    @abstractmethod
    def print_subjob(
        self,
        sub_job: PrintSubJob,
        printer_name: str,
        timeout_sec: float = 300.0,
    ) -> PrintJobResult:
        raise NotImplementedError


def build_sumatra_print_settings(hardware: HardwarePrintProfile, copies: int) -> str:
    """Xây chuỗi -print-settings chuẩn của SumatraPDF."""
    tokens: list[str] = []

    tokens.append("fit" if hardware.scale == ScaleMode.FIT else "noscale")

    duplex_map = {
        DuplexMode.SIMPLEX: "simplex",
        DuplexMode.DUPLEX_LONG: "duplexlong",
        DuplexMode.DUPLEX_SHORT: "duplexshort",
    }
    tokens.append(duplex_map[hardware.duplex])

    tokens.append("color" if hardware.color == ColorMode.COLOR else "monochrome")
    tokens.append(f"paper={hardware.paper_size.value}")

    # Chỉ truyền portrait/landscape khi người dùng ép cứng; bỏ qua khi AUTO để tự xoay theo từng trang
    if hardware.orientation == OrientationMode.PORTRAIT:
        tokens.append("portrait")
    elif hardware.orientation == OrientationMode.LANDSCAPE:
        tokens.append("landscape")

    if copies > 1:
        tokens.append(f"{int(copies)}x")

    return ",".join(tokens)


class SumatraPDFBackend(PrintBackend):
    """In PDF vector siêu tốc qua SumatraPDF portable CLI (không dùng shell=True)."""

    name = "SumatraPDF"

    def __init__(self, sumatra_exe: Path, runner: Callable = subprocess.run) -> None:
        self.sumatra_exe = Path(sumatra_exe)
        self._runner = runner

    def print_subjob(
        self,
        sub_job: PrintSubJob,
        printer_name: str,
        timeout_sec: float = 300.0,
    ) -> PrintJobResult:
        if not printer_name:
            raise PrintEngineError("Chưa chọn máy in đích.")
        settings_str = build_sumatra_print_settings(sub_job.hardware, sub_job.engine_copies)
        cmd = [
            str(self.sumatra_exe),
            "-print-to",
            printer_name,
            "-silent",
            "-exit-when-done",
            "-print-settings",
            settings_str,
            str(sub_job.pdf_path),
        ]
        logger.info(
            "Gửi lệnh in [SumatraPDF] '%s' (%d tr., %d bản) -> '%s' | %s",
            sub_job.label,
            sub_job.total_pdf_pages,
            sub_job.engine_copies,
            printer_name,
            settings_str,
        )
        logger.debug("CLI command: %r", cmd)

        kwargs: dict = {
            "capture_output": True,
            "text": True,
            "timeout": timeout_sec,
            "shell": False,
        }
        if sys.platform.startswith("win") and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        t0 = time.perf_counter()
        try:
            proc = self._runner(cmd, **kwargs)
        except subprocess.TimeoutExpired as exc:
            msg = f"SumatraPDF quá thời gian chờ ({timeout_sec:.0f}s) khi in '{sub_job.label}'."
            logger.error(msg)
            raise PrintEngineError(msg) from exc
        except OSError as exc:
            msg = f"Không khởi chạy được SumatraPDF ({self.sumatra_exe}): {exc}"
            logger.exception(msg)
            raise PrintEngineError(msg) from exc

        elapsed = (time.perf_counter() - t0) * 1000.0
        if proc.returncode != 0:
            err_detail = (proc.stderr or proc.stdout or "").strip()
            msg = (
                f"SumatraPDF trả về mã lỗi {proc.returncode} khi in '{sub_job.label}'"
                + (f": {err_detail}" if err_detail else ".")
            )
            logger.error(msg)
            raise PrintEngineError(msg)

        logger.info("SumatraPDF hoàn tất '%s' trong %.0f ms.", sub_job.label, elapsed)
        return PrintJobResult(
            sub_job_index=sub_job.index,
            engine_name=self.name,
            success=True,
            elapsed_ms=elapsed,
            command=cmd,
        )


class Win32GDIBackend(PrintBackend):
    """Động cơ dự phòng thuần Python: render PDF bằng pypdfium2 rồi vẽ qua Windows GDI/DEVMODE."""

    name = "Win32GDI"

    def print_subjob(
        self,
        sub_job: PrintSubJob,
        printer_name: str,
        timeout_sec: float = 300.0,
    ) -> PrintJobResult:
        if not printer_name:
            raise PrintEngineError("Chưa chọn máy in đích.")
        if not sys.platform.startswith("win"):
            raise PrintEngineError("Win32 GDI chỉ hỗ trợ trên Windows.")

        t0 = time.perf_counter()
        try:
            import pypdfium2 as pdfium
            import win32con
            import win32gui
            import win32print
            import win32ui
            from PIL import ImageWin
        except Exception as exc:
            raise PrintEngineError(f"Thiếu thư viện in Win32 GDI: {exc}") from exc

        hw = sub_job.hardware
        pdf_doc = None
        h_printer = None
        hdc = None
        try:
            pdf_doc = pdfium.PdfDocument(str(sub_job.pdf_path))
            page_count = len(pdf_doc)
            if page_count <= 0:
                raise PrintEngineError(f"File PDF '{sub_job.label}' không có trang nào.")

            h_printer = win32print.OpenPrinter(printer_name)
            p_info = win32print.GetPrinter(h_printer, 2)
            devmode = p_info["pDevMode"]

            devmode.PaperSize = win32con.DMPAPER_A4 if hw.paper_size == PaperSize.A4 else win32con.DMPAPER_A5
            devmode.Fields |= win32con.DM_PAPERSIZE

            duplex_map = {
                DuplexMode.SIMPLEX: win32con.DMDUP_SIMPLEX,
                DuplexMode.DUPLEX_LONG: win32con.DMDUP_VERTICAL,
                DuplexMode.DUPLEX_SHORT: win32con.DMDUP_HORIZONTAL,
            }
            devmode.Duplex = duplex_map[hw.duplex]
            devmode.Fields |= win32con.DM_DUPLEX

            devmode.Color = win32con.DMCOLOR_COLOR if hw.color == ColorMode.COLOR else win32con.DMCOLOR_MONOCHROME
            devmode.Fields |= win32con.DM_COLOR

            devmode.Copies = max(1, int(sub_job.engine_copies))
            devmode.Fields |= win32con.DM_COPIES

            if hw.orientation == OrientationMode.LANDSCAPE:
                devmode.Orientation = win32con.DMORIENT_LANDSCAPE
                devmode.Fields |= win32con.DM_ORIENTATION
            elif hw.orientation == OrientationMode.PORTRAIT:
                devmode.Orientation = win32con.DMORIENT_PORTRAIT
                devmode.Fields |= win32con.DM_ORIENTATION

            raw_hdc = win32gui.CreateDC("WINSPOOL", printer_name, devmode)
            hdc = win32ui.CreateDCFromHandle(raw_hdc)

            logger.info(
                "Gửi lệnh in [Win32GDI] '%s' (%d tr., %d bản) -> '%s'",
                sub_job.label,
                page_count,
                sub_job.engine_copies,
                printer_name,
            )

            hdc.StartDoc(f"FastPrint - {sub_job.label}")
            render_scale = 200.0 / 72.0  # 200 DPI balanced speed & sharpness
            for i in range(page_count):
                page = pdf_doc[i]
                pw, ph = page.get_size()
                if hw.orientation == OrientationMode.AUTO:
                    target_orient = (
                        win32con.DMORIENT_LANDSCAPE if pw > ph else win32con.DMORIENT_PORTRAIT
                    )
                    devmode.Orientation = target_orient
                    devmode.Fields |= win32con.DM_ORIENTATION
                    win32gui.ResetDC(hdc.GetSafeHdc(), devmode)

                bitmap = page.render(scale=render_scale)
                pil_img = bitmap.to_pil()
                if hw.color == ColorMode.MONOCHROME:
                    pil_img = pil_img.convert("L").convert("RGB")
                else:
                    pil_img = pil_img.convert("RGB")

                printable_w = hdc.GetDeviceCaps(win32con.HORZRES)
                printable_h = hdc.GetDeviceCaps(win32con.VERTRES)

                if hw.scale == ScaleMode.FIT:
                    ratio = min(printable_w / max(1, pil_img.width), printable_h / max(1, pil_img.height))
                else:
                    dpi_x = hdc.GetDeviceCaps(win32con.LOGPIXELSX)
                    dpi_y = hdc.GetDeviceCaps(win32con.LOGPIXELSY)
                    ratio = min(dpi_x, dpi_y) / 200.0

                draw_w = max(1, int(round(pil_img.width * ratio)))
                draw_h = max(1, int(round(pil_img.height * ratio)))
                x0 = max(0, (printable_w - draw_w) // 2)
                y0 = max(0, (printable_h - draw_h) // 2)

                hdc.StartPage()
                dib = ImageWin.Dib(pil_img)
                dib.draw(hdc.GetHandleOutput(), (x0, y0, x0 + draw_w, y0 + draw_h))
                hdc.EndPage()

            hdc.EndDoc()
            elapsed = (time.perf_counter() - t0) * 1000.0
            logger.info("Win32GDI hoàn tất '%s' trong %.0f ms.", sub_job.label, elapsed)
            return PrintJobResult(
                sub_job_index=sub_job.index,
                engine_name=self.name,
                success=True,
                elapsed_ms=elapsed,
            )
        except PrintEngineError:
            raise
        except Exception as exc:
            msg = f"Lỗi khi in bằng Win32 GDI ('{sub_job.label}'): {exc}"
            logger.exception(msg)
            raise PrintEngineError(msg) from exc
        finally:
            if hdc is not None:
                try:
                    hdc.DeleteDC()
                except Exception:
                    pass
            if h_printer is not None:
                try:
                    win32print.ClosePrinter(h_printer)
                except Exception:
                    pass
            if pdf_doc is not None:
                try:
                    pdf_doc.close()
                except Exception:
                    pass


def select_print_backend(paths: AppPaths | None = None, preferred: str = "auto") -> PrintBackend:
    """Ưu tiên SumatraPDF portable nếu tìm thấy; ngược lại tự động dùng Win32 GDI."""
    if preferred == "gdi":
        logger.info("Chọn thủ công backend Win32 GDI.")
        return Win32GDIBackend()

    sumatra = locate_sumatra_pdf(paths)
    if sumatra is not None:
        logger.info("Sử dụng động cơ in chính SumatraPDF: %s", sumatra)
        return SumatraPDFBackend(sumatra)

    logger.warning("Không tìm thấy SumatraPDF.exe — tự động chuyển sang động cơ dự phòng Win32 GDI.")
    return Win32GDIBackend()


def split_pdf_odd_even(src_pdf: Path, output_dir: Path, prefix: str = "mdup") -> tuple[Path, Path | None]:
    """Tách file PDF thành trang lẻ (mặt 1) và trang chẵn (mặt 2, đảo ngược để lật giấy dễ dàng)."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(src_pdf))
    if reader.is_encrypted:
        reader.decrypt("")
    total = len(reader.pages)
    if total <= 0:
        raise PrintEngineError(f"File PDF '{src_pdf.name}' không có trang nào.")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    odd_writer = PdfWriter()
    even_pages = []
    for idx in range(total):
        page = reader.pages[idx]
        if idx % 2 == 0:
            odd_writer.add_page(page)
        else:
            even_pages.append(page)

    odd_path = out_dir / f"{prefix}_odd.pdf"
    with open(odd_path, "wb") as f:
        odd_writer.write(f)

    if not even_pages:
        return odd_path, None

    even_writer = PdfWriter()
    for page in reversed(even_pages):
        even_writer.add_page(page)
    even_path = out_dir / f"{prefix}_even.pdf"
    with open(even_path, "wb") as f:
        even_writer.write(f)

    return odd_path, even_path


def print_subjob_manual_duplex(
    backend: PrintBackend,
    sub_job: PrintSubJob,
    printer_name: str,
    temp_dir: Path,
    wait_for_flip: Callable[[str], bool],
    timeout_sec: float = 300.0,
) -> PrintJobResult:
    """In 2 mặt thủ công: in mặt lẻ -> tạm dừng chờ người dùng lật giấy -> in mặt chẵn đảo ngược."""
    from dataclasses import replace

    odd_pdf, even_pdf = split_pdf_odd_even(sub_job.pdf_path, temp_dir, prefix=f"mdup_{sub_job.index:03d}")
    simplex_hw = replace(sub_job.hardware, duplex=DuplexMode.SIMPLEX)
    odd_job = replace(
        sub_job,
        pdf_path=odd_pdf,
        hardware=simplex_hw,
        label=f"{sub_job.label} (Mặt 1 - Lẻ)",
    )
    res1 = backend.print_subjob(odd_job, printer_name, timeout_sec=timeout_sec)

    if even_pdf is None:
        return res1

    proceed = wait_for_flip(sub_job.label)
    if not proceed:
        raise PrintEngineError("Người dùng đã hủy in mặt 2 (Manual Duplex).")

    even_job = replace(
        sub_job,
        pdf_path=even_pdf,
        hardware=simplex_hw,
        label=f"{sub_job.label} (Mặt 2 - Chẵn)",
    )
    res2 = backend.print_subjob(even_job, printer_name, timeout_sec=timeout_sec)
    return PrintJobResult(
        sub_job_index=sub_job.index,
        engine_name=res2.engine_name,
        success=res1.success and res2.success,
        elapsed_ms=res1.elapsed_ms + res2.elapsed_ms,
        command=res2.command,
    )
