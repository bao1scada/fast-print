# -*- coding: utf-8 -*-
"""Dò tìm danh sách máy in và máy in mặc định trên Windows."""
from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

logger = logging.getLogger("fastprint.printers")


@dataclass(frozen=True)
class PrinterInfo:
    name: str
    is_default: bool = False
    port: str = ""
    driver: str = ""
    status: int = 0


def get_default_printer_name() -> str:
    if not sys.platform.startswith("win"):
        return ""
    try:
        import win32print

        return str(win32print.GetDefaultPrinter() or "")
    except Exception as exc:
        logger.debug("Không lấy được máy in mặc định: %s", exc)
        return ""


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
