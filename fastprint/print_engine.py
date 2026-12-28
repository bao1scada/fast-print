# -*- coding: utf-8 -*-
"""Động cơ in kép: SumatraPDF (chính, vector siêu tốc) + PyPDFium2/Win32 GDI (dự phòng)."""
from __future__ import annotations

import logging
import queue
import subprocess
import sys
import threading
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
from fastprint.pdf_fast import PDFIUM_LOCK, fast_pdf_split_odd_even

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

    if hardware.scale == ScaleMode.FIT:
        tokens.append("fit")
    elif hardware.scale == ScaleMode.SHRINK:
        tokens.append("shrink")
    else:
        tokens.append("noscale")

    duplex_map = {
        DuplexMode.SIMPLEX: "simplex",
        DuplexMode.DUPLEX_LONG: "duplexlong",
        DuplexMode.DUPLEX_SHORT: "duplexshort",
    }
    tokens.append(duplex_map[hardware.duplex])

    tokens.append("color" if hardware.color == ColorMode.COLOR else "monochrome")
    paper_map = {
        PaperSize.A4: "A4",
        PaperSize.A5: "A5",
        PaperSize.A3: "A3",
        PaperSize.LETTER: "letter",
    }
    tokens.append(f"paper={paper_map.get(hardware.paper_size, hardware.paper_size.value)}")

    if hardware.paper_bin:
        tokens.append(f"bin={hardware.paper_bin}")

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
    """Động cơ dự phòng thuần Python: render-ahead pypdfium2 rồi vẽ qua Windows GDI/DEVMODE."""

    name = "Win32GDI"

    def __init__(self, dpi: int = 200, collate: bool = True) -> None:
        self.dpi = dpi if dpi in (150, 200, 300) else 200
        self.collate = bool(collate)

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
            with PDFIUM_LOCK:
                pdf_doc = pdfium.PdfDocument(str(sub_job.pdf_path))
                page_count = len(pdf_doc)
            if page_count <= 0:
                raise PrintEngineError(f"File PDF '{sub_job.label}' không có trang nào.")

            h_printer = win32print.OpenPrinter(printer_name)
            p_info = win32print.GetPrinter(h_printer, 2)
            devmode = p_info["pDevMode"]

            paper_map = {
                PaperSize.A4: win32con.DMPAPER_A4,
                PaperSize.A5: win32con.DMPAPER_A5,
                PaperSize.A3: getattr(win32con, "DMPAPER_A3", 8),
                PaperSize.LETTER: getattr(win32con, "DMPAPER_LETTER", 1),
            }
            devmode.PaperSize = paper_map.get(hw.paper_size, win32con.DMPAPER_A4)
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

            try:
                devmode.Collate = win32con.DMCOLLATE_TRUE if self.collate else win32con.DMCOLLATE_FALSE
                devmode.Fields |= win32con.DM_COLLATE
            except Exception:
                pass

            if hw.paper_bin:
                try:
                    port = str(p_info.get("pPortName") or "")
                    bin_names = win32print.DeviceCapabilities(printer_name, port, win32con.DC_BINNAMES) or []
                    bin_ids = win32print.DeviceCapabilities(printer_name, port, win32con.DC_BINS) or []
                    for bn, bid in zip(bin_names, bin_ids):
                        if str(bn).strip("\x00 ").strip().casefold() == hw.paper_bin.strip().casefold():
                            devmode.DefaultSource = int(bid)
                            devmode.Fields |= win32con.DM_DEFAULTSOURCE
                            break
                except Exception:
                    pass

            current_orient: int | None = None
            if hw.orientation == OrientationMode.LANDSCAPE:
                devmode.Orientation = win32con.DMORIENT_LANDSCAPE
                devmode.Fields |= win32con.DM_ORIENTATION
                current_orient = win32con.DMORIENT_LANDSCAPE
            elif hw.orientation == OrientationMode.PORTRAIT:
                devmode.Orientation = win32con.DMORIENT_PORTRAIT
                devmode.Fields |= win32con.DM_ORIENTATION
                current_orient = win32con.DMORIENT_PORTRAIT

            raw_hdc = win32gui.CreateDC("WINSPOOL", printer_name, devmode)
            hdc = win32ui.CreateDCFromHandle(raw_hdc)

            logger.info(
                "Gửi lệnh in [Win32GDI %d DPI] '%s' (%d tr., %d bản) -> '%s'",
                self.dpi,
                sub_job.label,
                page_count,
                sub_job.engine_copies,
                printer_name,
            )

            hdc.StartDoc(f"FastPrint - {sub_job.label}")
            render_scale = float(self.dpi) / 72.0
            is_mono = hw.color == ColorMode.MONOCHROME

            # Render-ahead 2-slot pipeline: render page i+1 while GDI spools page i
            q: queue.Queue[tuple[int, float, float, object] | Exception | None] = queue.Queue(maxsize=2)

            def _producer() -> None:
                try:
                    for idx in range(page_count):
                        with PDFIUM_LOCK:
                            pg = pdf_doc[idx]
                            pw_l, ph_l = pg.get_size()
                            bmp = pg.render(scale=render_scale, grayscale=is_mono)
                            try:
                                pil = bmp.to_pil().copy()
                            finally:
                                try:
                                    bmp.close()
                                except Exception:
                                    pass
                        if is_mono:
                            pil = pil.convert("L").convert("RGB")
                        else:
                            pil = pil.convert("RGB")
                        q.put((idx, pw_l, ph_l, pil))
                except Exception as exc:
                    q.put(exc)
                finally:
                    q.put(None)

            prod_t = threading.Thread(target=_producer, daemon=True, name="FastPrint-GdiRender")
            prod_t.start()

            while True:
                item = q.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                _i, pw, ph, pil_img = item

                # Fix: only call ResetDC when page orientation actually changes!
                if hw.orientation == OrientationMode.AUTO:
                    target_orient = (
                        win32con.DMORIENT_LANDSCAPE if pw > ph else win32con.DMORIENT_PORTRAIT
                    )
                    if target_orient != current_orient:
                        devmode.Orientation = target_orient
                        devmode.Fields |= win32con.DM_ORIENTATION
                        win32gui.ResetDC(hdc.GetSafeHdc(), devmode)
                        current_orient = target_orient

                printable_w = hdc.GetDeviceCaps(win32con.HORZRES)
                printable_h = hdc.GetDeviceCaps(win32con.VERTRES)

                fit_ratio = min(printable_w / max(1, pil_img.width), printable_h / max(1, pil_img.height))
                if hw.scale == ScaleMode.FIT:
                    ratio = fit_ratio
                elif hw.scale == ScaleMode.SHRINK:
                    dpi_x = hdc.GetDeviceCaps(win32con.LOGPIXELSX)
                    dpi_y = hdc.GetDeviceCaps(win32con.LOGPIXELSY)
                    actual_ratio = min(dpi_x, dpi_y) / float(self.dpi)
                    ratio = min(fit_ratio, actual_ratio)
                else:
                    dpi_x = hdc.GetDeviceCaps(win32con.LOGPIXELSX)
                    dpi_y = hdc.GetDeviceCaps(win32con.LOGPIXELSY)
                    ratio = min(dpi_x, dpi_y) / float(self.dpi)

                draw_w = max(1, int(round(pil_img.width * ratio)))
                draw_h = max(1, int(round(pil_img.height * ratio)))
                x0 = max(0, (printable_w - draw_w) // 2)
                y0 = max(0, (printable_h - draw_h) // 2)

                hdc.StartPage()
                dib = ImageWin.Dib(pil_img)
                dib.draw(hdc.GetHandleOutput(), (x0, y0, x0 + draw_w, y0 + draw_h))
                hdc.EndPage()

            prod_t.join(timeout=5.0)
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
                with PDFIUM_LOCK:
                    try:
                        pdf_doc.close()
                    except Exception:
                        pass


_VIRTUAL_PRINTER_KEYWORDS = (
    "microsoft print to pdf",
    "xps",
    "onenote",
    "fax",
    "foxit",
    "snagit",
    "evernote",
    "pdfcreator",
    "cutepdf",
)
_VIRTUAL_PORTS = ("portprompt:", "nul:", "file:", "shrfax:")
_PJL_UEL = b"\x1b%-12345X"


def is_virtual_printer(printer_name: str, port: str = "", driver: str = "") -> bool:
    """Nhận diện máy in ảo / không hỗ trợ đẩy dữ liệu RAW PDF Direct."""
    combined = f"{printer_name} {driver}".casefold()
    if any(kw in combined for kw in _VIRTUAL_PRINTER_KEYWORDS):
        return True
    port_low = (port or "").strip().casefold()
    if port_low in _VIRTUAL_PORTS or port_low.endswith("_pdf:"):
        return True
    return False


def build_pjl_pdf_payload(
    pdf_bytes: bytes,
    hardware: HardwarePrintProfile,
    copies: int,
    job_name: str = "FastPrint",
) -> bytes:
    """Đóng gói PDF gốc kèm tiêu đề PJL chuẩn để đẩy RAW trực tiếp xuống máy in mạng."""
    safe_name = "".join(ch if (32 <= ord(ch) < 127 and ch not in ('"', "\\", "\r", "\n")) else "_" for ch in (job_name or "FastPrint")).strip()[:64] or "FastPrint"
    qty = max(1, int(copies))
    lines = [
        f'@PJL JOB NAME="{safe_name}"',
        f"@PJL SET QTY={qty}",
        f"@PJL SET COPIES={qty}",
        f"@PJL SET PAPER={hardware.paper_size.value.upper()}",
        f"@PJL SET RENDERMODE={'COLOR' if hardware.color == ColorMode.COLOR else 'GRAYSCALE'}",
    ]
    if hardware.paper_bin:
        safe_bin = "".join(ch if (32 <= ord(ch) < 127 and ch not in ('"', "\\", "\r", "\n")) else "_" for ch in hardware.paper_bin).strip()
        if safe_bin:
            lines.append(f'@PJL SET MEDIATRAY="{safe_bin}"')
    if hardware.duplex == DuplexMode.SIMPLEX:
        lines.append("@PJL SET DUPLEX=OFF")
    elif hardware.duplex == DuplexMode.DUPLEX_LONG:
        lines.append("@PJL SET DUPLEX=ON")
        lines.append("@PJL SET BINDING=LONGEDGE")
    else:
        lines.append("@PJL SET DUPLEX=ON")
        lines.append("@PJL SET BINDING=SHORTEDGE")
    lines.append("@PJL ENTER LANGUAGE=PDF")
    header = _PJL_UEL + ("\r\n".join(lines) + "\r\n").encode("ascii")
    footer = f'\r\n'.encode("ascii") + _PJL_UEL + f'@PJL EOJ NAME="{safe_name}"\r\n'.encode("ascii") + _PJL_UEL
    return header + pdf_bytes + footer


def _lookup_printer_meta_win32(printer_name: str) -> tuple[str, str]:
    if not sys.platform.startswith("win") or not printer_name:
        return "", ""
    h_printer = None
    try:
        import win32print

        h_printer = win32print.OpenPrinter(printer_name)
        info = win32print.GetPrinter(h_printer, 2)
        return str(info.get("pPortName") or ""), str(info.get("pDriverName") or "")
    except Exception:
        return "", ""
    finally:
        if h_printer is not None:
            try:
                import win32print

                win32print.ClosePrinter(h_printer)
            except Exception:
                pass


def _send_raw_bytes_win32(printer_name: str, doc_name: str, payload: bytes) -> None:
    if not sys.platform.startswith("win"):
        raise PrintEngineError("RAW PDF Direct chỉ hỗ trợ trên Windows.")
    import win32print

    h_printer = win32print.OpenPrinter(printer_name)
    try:
        win32print.StartDocPrinter(h_printer, 1, (doc_name, None, "RAW"))
        try:
            win32print.StartPagePrinter(h_printer)
            try:
                win32print.WritePrinter(h_printer, payload)
            finally:
                win32print.EndPagePrinter(h_printer)
        finally:
            win32print.EndDocPrinter(h_printer)
    finally:
        win32print.ClosePrinter(h_printer)


def _send_raw_file_win32(
    printer_name: str,
    doc_name: str,
    header: bytes,
    pdf_path: Path,
    footer: bytes,
    chunk_size: int = 262144,
) -> int:
    """Đẩy dữ liệu RAW PDF theo từng mảnh 256 KB để không ngốn RAM khi in lô hàng trăm MB."""
    if not sys.platform.startswith("win"):
        raise PrintEngineError("RAW PDF Direct chỉ hỗ trợ trên Windows.")
    import win32print

    total_sent = 0
    h_printer = win32print.OpenPrinter(printer_name)
    try:
        win32print.StartDocPrinter(h_printer, 1, (doc_name, None, "RAW"))
        try:
            win32print.StartPagePrinter(h_printer)
            try:
                if header:
                    win32print.WritePrinter(h_printer, header)
                    total_sent += len(header)
                with open(pdf_path, "rb") as f:
                    while True:
                        chunk = f.read(chunk_size)
                        if not chunk:
                            break
                        win32print.WritePrinter(h_printer, chunk)
                        total_sent += len(chunk)
                if footer:
                    win32print.WritePrinter(h_printer, footer)
                    total_sent += len(footer)
            finally:
                win32print.EndPagePrinter(h_printer)
        finally:
            win32print.EndDocPrinter(h_printer)
    finally:
        win32print.ClosePrinter(h_printer)
    return total_sent


class PdfDirectRawBackend(PrintBackend):
    """Đẩy thẳng PDF gốc (RAW + PJL) xuống máy in hỗ trợ PDF Direct; tự fallback khi không phù hợp."""

    name = "PDF-Direct-RAW"

    def __init__(
        self,
        fallback_backend: PrintBackend,
        raw_sender: Callable[[str, str, bytes], None] | None = None,
        printer_meta_lookup: Callable[[str], tuple[str, str]] | None = None,
    ) -> None:
        self.fallback_backend = fallback_backend
        self._raw_sender = raw_sender
        self._printer_meta_lookup = printer_meta_lookup or _lookup_printer_meta_win32

    def print_subjob(
        self,
        sub_job: PrintSubJob,
        printer_name: str,
        timeout_sec: float = 300.0,
    ) -> PrintJobResult:
        if not printer_name:
            raise PrintEngineError("Chưa chọn máy in đích.")

        port, driver = self._printer_meta_lookup(printer_name)
        if is_virtual_printer(printer_name, port, driver):
            logger.info(
                "Máy in '%s' (cổng=%s) là máy in ảo — chuyển sang %s.",
                printer_name,
                port or "n/a",
                self.fallback_backend.name,
            )
            return self.fallback_backend.print_subjob(sub_job, printer_name, timeout_sec=timeout_sec)

        t0 = time.perf_counter()
        try:
            doc_title = f"FastPrint - {sub_job.label}"
            if self._raw_sender is not None:
                pdf_bytes = Path(sub_job.pdf_path).read_bytes()
                payload = build_pjl_pdf_payload(
                    pdf_bytes,
                    sub_job.hardware,
                    sub_job.engine_copies,
                    job_name=sub_job.label,
                )
                self._raw_sender(printer_name, doc_title, payload)
                sent_bytes = len(payload)
            else:
                sentinel = b"__FASTPRINT_PDF_SENTINEL__"
                framed = build_pjl_pdf_payload(
                    sentinel,
                    sub_job.hardware,
                    sub_job.engine_copies,
                    job_name=sub_job.label,
                )
                header, footer = framed.split(sentinel, 1)
                sent_bytes = _send_raw_file_win32(
                    printer_name,
                    doc_title,
                    header,
                    Path(sub_job.pdf_path),
                    footer,
                )
            elapsed = (time.perf_counter() - t0) * 1000.0
            logger.info(
                "PDF-Direct-RAW đã đẩy '%s' (%.2f MB, %d tr., %d bản) -> '%s' trong %.0f ms.",
                sub_job.label,
                sent_bytes / (1024.0 * 1024.0),
                sub_job.total_pdf_pages,
                sub_job.engine_copies,
                printer_name,
                elapsed,
            )
            return PrintJobResult(
                sub_job_index=sub_job.index,
                engine_name=self.name,
                success=True,
                elapsed_ms=elapsed,
            )
        except Exception as exc:
            logger.warning(
                "PDF-Direct-RAW thất bại cho '%s' trên '%s' (%s) — tự fallback sang %s.",
                sub_job.label,
                printer_name,
                exc,
                self.fallback_backend.name,
            )
            return self.fallback_backend.print_subjob(sub_job, printer_name, timeout_sec=timeout_sec)


def select_print_backend(
    paths: AppPaths | None = None,
    preferred: str = "auto",
    gdi_dpi: int = 200,
    collate: bool = True,
) -> PrintBackend:
    """Ưu tiên PDF Direct (nếu chọn) hoặc SumatraPDF portable; ngược lại dùng Win32 GDI."""
    if preferred == "gdi":
        logger.info("Chọn thủ công backend Win32 GDI (%d DPI).", gdi_dpi)
        return Win32GDIBackend(dpi=gdi_dpi, collate=collate)

    sumatra = locate_sumatra_pdf(paths)
    fallback: PrintBackend = (
        SumatraPDFBackend(sumatra) if sumatra is not None else Win32GDIBackend(dpi=gdi_dpi, collate=collate)
    )

    if preferred == "pdf_direct":
        logger.info("Sử dụng PDF-Direct-RAW (fallback: %s).", fallback.name)
        return PdfDirectRawBackend(fallback_backend=fallback)

    if sumatra is not None:
        logger.info("Sử dụng động cơ in chính SumatraPDF: %s", sumatra)
        return fallback

    logger.warning("Không tìm thấy SumatraPDF.exe — tự động chuyển sang động cơ dự phòng Win32 GDI.")
    return fallback


def split_pdf_odd_even(src_pdf: Path, output_dir: Path, prefix: str = "mdup") -> tuple[Path, Path | None]:
    """Tách file PDF thành trang lẻ (mặt 1) và trang chẵn (mặt 2, đảo ngược để lật giấy dễ dàng)."""
    try:
        return fast_pdf_split_odd_even(src_pdf, output_dir, prefix=prefix)
    except ValueError as exc:
        raise PrintEngineError(str(exc)) from exc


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
