# -*- coding: utf-8 -*-
"""Dò tìm danh sách máy in, trạng thái, lề in và hộp thoại Windows gốc."""
from __future__ import annotations

import logging
import subprocess
import sys
from dataclasses import dataclass, field

logger = logging.getLogger("fastprint.printers")

_DEFAULT_MARGINS_MM: dict[str, float] = {
    "left": 4.2,
    "right": 4.2,
    "top": 4.2,
    "bottom": 4.2,
}

# Win32 PRINTER_STATUS_* bitmask constants (works without pywin32 installed)
_PRINTER_STATUS_PAUSED = 0x00000001
_PRINTER_STATUS_ERROR = 0x00000002
_PRINTER_STATUS_PAPER_JAM = 0x00000008
_PRINTER_STATUS_PAPER_OUT = 0x00000010
_PRINTER_STATUS_OFFLINE = 0x00000080
_PRINTER_STATUS_IO_ACTIVE = 0x00000100
_PRINTER_STATUS_BUSY = 0x00000200
_PRINTER_STATUS_PRINTING = 0x00000400
_PRINTER_STATUS_USER_INTERVENTION = 0x00100000


@dataclass(frozen=True)
class PrinterInfo:
    name: str
    is_default: bool = False
    port: str = ""
    driver: str = ""
    status: int = 0
    jobs_count: int = 0

    @property
    def status_text(self) -> str:
        return format_printer_status(self.status)


@dataclass(frozen=True)
class PrinterCapabilities:
    bins: list[str] = field(default_factory=list)
    papers: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PrinterHealth:
    ok: bool
    status: int
    status_text: str
    jobs_in_queue: int = 0
    warning: str = ""


def format_printer_status(status_bits: int) -> str:
    """Chuyển bitmask trạng thái Windows PRINTER_STATUS_* sang nhãn tiếng Việt."""
    bits = int(status_bits or 0)
    if bits == 0:
        return "Sẵn sàng"
    if bits & _PRINTER_STATUS_PAPER_JAM:
        return "Kẹt giấy"
    if bits & _PRINTER_STATUS_PAPER_OUT:
        return "Hết giấy"
    if bits & _PRINTER_STATUS_OFFLINE:
        return "Ngoại tuyến"
    if bits & _PRINTER_STATUS_ERROR:
        return "Lỗi"
    if bits & _PRINTER_STATUS_USER_INTERVENTION:
        return "Cần kiểm tra"
    if bits & _PRINTER_STATUS_PAUSED:
        return "Tạm dừng"
    if bits & (_PRINTER_STATUS_PRINTING | _PRINTER_STATUS_BUSY | _PRINTER_STATUS_IO_ACTIVE):
        return "Đang in"
    return "Sẵn sàng"


def _launch_printui(flag: str, printer_name: str) -> bool:
    if not sys.platform.startswith("win") or not printer_name:
        return False
    try:
        subprocess.Popen(
            ["rundll32", "printui.dll,PrintUIEntry", flag, "/n", printer_name],
            shell=False,
        )
        return True
    except Exception as exc:
        logger.warning("Không mở được hộp thoại máy in (%s, '%s'): %s", flag, printer_name, exc)
        return False


def open_printer_properties(printer_name: str) -> bool:
    """Mở hộp thoại Printing Preferences gốc của driver máy in Windows."""
    return _launch_printui("/e", printer_name)


def open_system_print_queue(printer_name: str) -> bool:
    """Mở cửa sổ hàng đợi in hệ thống Windows (Print Queue)."""
    return _launch_printui("/o", printer_name)


def print_test_page(printer_name: str) -> bool:
    """Gửi lệnh in trang thử (Test Page) của Windows."""
    return _launch_printui("/k", printer_name)


_margins_cache: dict[str, dict[str, float]] = {}


def get_printer_margins_mm(printer_name: str) -> dict[str, float]:
    """Đọc lề vật lý không in được (mm) của máy in qua Win32 GetDeviceCaps, có giá trị dự phòng."""
    if not sys.platform.startswith("win") or not printer_name:
        return dict(_DEFAULT_MARGINS_MM)
    if printer_name in _margins_cache:
        return dict(_margins_cache[printer_name])
    hdc = None
    com_inited = False
    try:
        import pythoncom
        import win32con
        import win32gui
        import win32ui

        try:
            pythoncom.CoInitialize()
            com_inited = True
        except Exception:
            pass

        raw_hdc = win32gui.CreateDC("WINSPOOL", printer_name, None)
        hdc = win32ui.CreateDCFromHandle(raw_hdc)

        dpi_x = max(1, hdc.GetDeviceCaps(win32con.LOGPIXELSX))
        dpi_y = max(1, hdc.GetDeviceCaps(win32con.LOGPIXELSY))
        phys_w = hdc.GetDeviceCaps(win32con.PHYSICALWIDTH)
        phys_h = hdc.GetDeviceCaps(win32con.PHYSICALHEIGHT)
        off_x = hdc.GetDeviceCaps(win32con.PHYSICALOFFSETX)
        off_y = hdc.GetDeviceCaps(win32con.PHYSICALOFFSETY)
        horz_res = hdc.GetDeviceCaps(win32con.HORZRES)
        vert_res = hdc.GetDeviceCaps(win32con.VERTRES)

        if phys_w <= 0 or phys_h <= 0 or horz_res <= 0 or vert_res <= 0:
            return dict(_DEFAULT_MARGINS_MM)

        px_to_mm_x = 25.4 / dpi_x
        px_to_mm_y = 25.4 / dpi_y
        left = max(0.0, off_x * px_to_mm_x)
        top = max(0.0, off_y * px_to_mm_y)
        right = max(0.0, (phys_w - off_x - horz_res) * px_to_mm_x)
        bottom = max(0.0, (phys_h - off_y - vert_res) * px_to_mm_y)

        margins = {
            "left": round(min(left, 25.0), 1),
            "right": round(min(right, 25.0), 1),
            "top": round(min(top, 25.0), 1),
            "bottom": round(min(bottom, 25.0), 1),
        }
        _margins_cache[printer_name] = margins
        return dict(margins)
    except Exception as exc:
        logger.debug("Không đọc được lề máy in '%s', dùng mặc định: %s", printer_name, exc)
        return dict(_DEFAULT_MARGINS_MM)
    finally:
        if hdc is not None:
            try:
                hdc.DeleteDC()
            except Exception:
                pass
        if com_inited:
            try:
                import pythoncom

                pythoncom.CoUninitialize()
            except Exception:
                pass


def get_default_printer_name() -> str:
    if not sys.platform.startswith("win"):
        return ""
    try:
        import win32print

        return str(win32print.GetDefaultPrinter() or "")
    except Exception as exc:
        logger.debug("Không lấy được máy in mặc định: %s", exc)
        return ""


def is_spooler_running() -> bool:
    """Kiểm tra dịch vụ Windows Print Spooler có đang chạy hay không."""
    if not sys.platform.startswith("win"):
        return True
    try:
        import win32service

        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            svc = win32service.OpenService(scm, "Spooler", win32service.SERVICE_QUERY_STATUS)
            try:
                status = win32service.QueryServiceStatus(svc)
                return int(status[1]) == win32service.SERVICE_RUNNING
            finally:
                win32service.CloseServiceHandle(svc)
        finally:
            win32service.CloseServiceHandle(scm)
    except Exception:
        return True


_caps_cache: dict[str, PrinterCapabilities] = {}


def get_printer_capabilities(printer_name: str) -> PrinterCapabilities:
    """Đọc danh sách khay giấy (bins) & khổ giấy thực tế của máy in qua DeviceCapabilities."""
    if not sys.platform.startswith("win") or not printer_name:
        return PrinterCapabilities()
    if printer_name in _caps_cache:
        return _caps_cache[printer_name]
    bins: list[str] = []
    papers: list[str] = []
    h_printer = None
    try:
        import win32con
        import win32print

        h_printer = win32print.OpenPrinter(printer_name)
        info = win32print.GetPrinter(h_printer, 2)
        port = str(info.get("pPortName") or "")
        try:
            raw_bins = win32print.DeviceCapabilities(printer_name, port, win32con.DC_BINNAMES)
            if raw_bins:
                seen_b: set[str] = set()
                for b in raw_bins:
                    name = str(b).strip("\x00 ").strip()
                    if name and name not in seen_b:
                        seen_b.add(name)
                        bins.append(name)
        except Exception:
            pass
        try:
            raw_papers = win32print.DeviceCapabilities(printer_name, port, win32con.DC_PAPERNAMES)
            if raw_papers:
                seen_p: set[str] = set()
                for p in raw_papers:
                    name = str(p).strip("\x00 ").strip()
                    if name and name not in seen_p:
                        seen_p.add(name)
                        papers.append(name)
        except Exception:
            pass
    except Exception as exc:
        logger.debug("Không đọc được DeviceCapabilities cho '%s': %s", printer_name, exc)
    finally:
        if h_printer is not None:
            try:
                import win32print

                win32print.ClosePrinter(h_printer)
            except Exception:
                pass
    caps = PrinterCapabilities(bins=bins, papers=papers)
    _caps_cache[printer_name] = caps
    return caps


def get_printer_health(printer_name: str) -> PrinterHealth:
    """Kiểm tra nhanh trạng thái máy in & số lệnh đang nằm trong hàng đợi Windows trước khi in."""
    if not sys.platform.startswith("win") or not printer_name:
        return PrinterHealth(ok=True, status=0, status_text="Sẵn sàng", jobs_in_queue=0, warning="")
    h_printer = None
    try:
        import win32print

        h_printer = win32print.OpenPrinter(printer_name)
        info = win32print.GetPrinter(h_printer, 2)
        status = int(info.get("Status") or 0)
        jobs = int(info.get("cJobs") or 0)
        st_text = format_printer_status(status)
        bad_mask = _PRINTER_STATUS_PAPER_JAM | _PRINTER_STATUS_PAPER_OUT | _PRINTER_STATUS_OFFLINE | _PRINTER_STATUS_ERROR
        if status & bad_mask:
            return PrinterHealth(
                ok=False,
                status=status,
                status_text=st_text,
                jobs_in_queue=jobs,
                warning=f"Máy in '{printer_name}' đang báo trạng thái: {st_text}.",
            )
        return PrinterHealth(ok=True, status=status, status_text=st_text, jobs_in_queue=jobs, warning="")
    except Exception as exc:
        logger.debug("Không kiểm tra được sức khỏe máy in '%s': %s", printer_name, exc)
        return PrinterHealth(ok=True, status=0, status_text="Sẵn sàng", jobs_in_queue=0, warning="")
    finally:
        if h_printer is not None:
            try:
                import win32print

                win32print.ClosePrinter(h_printer)
            except Exception:
                pass


def list_printers() -> list[PrinterInfo]:
    """Liệt kê toàn bộ máy in cục bộ & máy in mạng LAN đã kết nối trên Windows."""
    if not sys.platform.startswith("win"):
        logger.debug("Không phải Windows — bỏ qua EnumPrinters.")
        return []

    default_name = get_default_printer_name()
    printers: list[PrinterInfo] = []
    try:
        import win32print

        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        raw_list = win32print.EnumPrinters(flags, None, 2)
        for info in raw_list:
            name = str(info.get("pPrinterName") or "")
            if not name:
                continue
            printers.append(
                PrinterInfo(
                    name=name,
                    is_default=(name.casefold() == default_name.casefold()),
                    port=str(info.get("pPortName") or ""),
                    driver=str(info.get("pDriverName") or ""),
                    status=int(info.get("Status") or 0),
                    jobs_count=int(info.get("cJobs") or 0),
                )
            )
    except Exception as exc:
        logger.exception("Lỗi khi liệt kê máy in Windows: %s", exc)
        return []

    printers.sort(key=lambda p: (not p.is_default, p.name.casefold()))
    logger.info("Đã phát hiện %d máy in Windows (mặc định: '%s').", len(printers), default_name or "không có")
    for p in printers:
        logger.debug("  - Máy in: '%s' | Cổng=%s | Driver=%s | Default=%s", p.name, p.port, p.driver, p.is_default)
    return printers
