# -*- coding: utf-8 -*-
"""Chuẩn hóa mọi loại tài liệu (PDF, Excel, Word, Ảnh) về PDF tạm có cache đĩa."""
from __future__ import annotations

import hashlib
import itertools
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageOps, ImageSequence
from pypdf import PdfReader, PdfWriter

from fastprint.models import ExcelSheetMode, FileType, OrientationMode, PaperSize
from fastprint.pdf_fast import PdfFastPasswordError, fast_pdf_decrypt_to_file, fast_pdf_info

logger = logging.getLogger("fastprint.converter")

_DUMMY_PASSWORD = "__fastprint_no_pwd__"
_EXCEL_SHEET_VISIBLE = -1
_EXCEL_PORTRAIT = 1
_EXCEL_LANDSCAPE = 2
_EXCEL_CALC_MANUAL = -4135
_EXCEL_QUALITY_STANDARD = 0
_EXCEL_QUALITY_MINIMUM = 1
_EXCEL_CORRUPT_LOAD_REPAIR = 1
_MSO_FILE_VALIDATION_SKIP = 1
_WORD_EXPORT_PDF = 17
_MARGIN_POINTS_NARROW = 18.0  # 0.25 inch

# 200 DPI canvas sizes (portrait) — sharp for office printing & ~5-10x smaller than uncompressed 300 DPI
_PAPER_PIXELS_200DPI: dict[PaperSize, tuple[int, int]] = {
    PaperSize.A4: (1654, 2339),
    PaperSize.A5: (1165, 1654),
    PaperSize.A3: (2339, 3307),
    PaperSize.LETTER: (1700, 2200),
}
_IMAGE_MARGIN_PX = 47  # ~6 mm at 200 DPI
_MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3
_NORMAL_PRIORITY_CLASS = 0x00000020


class ConversionError(RuntimeError):
    """Lỗi khi kiểm tra hoặc chuyển đổi tài liệu sang PDF."""


class PdfPasswordRequiredError(ConversionError):
    """Lỗi khi file PDF được bảo vệ bằng mật khẩu và chưa có mật khẩu hợp lệ."""

    def __init__(self, path: Path, message: str | None = None) -> None:
        self.path = Path(path)
        super().__init__(
            message
            or f"File PDF '{self.path.name}' có mật khẩu bảo vệ — bấm 'Nhập mật khẩu' để mở khóa."
        )


def is_office_available() -> bool:
    """Kiểm tra nhanh Microsoft Excel/Word có được đăng ký COM trên Windows hay không."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg

        for prog_id in ("Excel.Application", "Word.Application"):
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id):
                    return True
            except OSError:
                continue
        return False
    except Exception:
        return False


@dataclass(frozen=True)
class ConversionOptions:
    excel_auto_fit: bool = False
    excel_sheet_mode: ExcelSheetMode = ExcelSheetMode.ALL_VISIBLE
    excel_fast_export: bool = True
    excel_page_from: int | None = None
    excel_page_to: int | None = None
    image_paper_size: PaperSize = PaperSize.A4
    image_orientation: OrientationMode = OrientationMode.AUTO
    image_rotation: int = 0
    image_offset_x: float = 0.0
    image_offset_y: float = 0.0
    image_scale: float = 1.0

    def cache_key_suffix(self, file_type: FileType) -> str:
        """Chỉ đưa các tùy chọn liên quan tới loại file để tránh làm mất cache không cần thiết."""
        if file_type == FileType.EXCEL:
            key = f"xl:fit={int(self.excel_auto_fit)}:sheet={self.excel_sheet_mode.value}:fast={int(self.excel_fast_export)}"
            if self.excel_page_from is not None and self.excel_page_to is not None:
                key += f":p={int(self.excel_page_from)}-{int(self.excel_page_to)}"
            return key
        if file_type == FileType.IMAGE:
            rot = int(self.image_rotation) % 360
            return (
                f"img2:paper={self.image_paper_size.value}:orient={self.image_orientation.value}"
                f":rot={rot}:ox={self.image_offset_x:.3f}:oy={self.image_offset_y:.3f}:sc={self.image_scale:.3f}"
            )
        if file_type == FileType.WORD:
            return "word:v1"
        return "pdf:v1"


@dataclass
class ConversionResult:
    source_path: Path
    pdf_path: Path
    page_count: int
    from_cache: bool
    elapsed_ms: float


def _is_sheet_non_empty(ws: Any) -> bool:
    try:
        shapes = getattr(ws, "Shapes", None)
        if shapes is not None and getattr(shapes, "Count", 0) > 0:
            return True
    except Exception:
        pass
    try:
        used = ws.UsedRange
        rows = int(used.Rows.Count)
        cols = int(used.Columns.Count)
        if rows > 1 or cols > 1:
            return True
        val = getattr(used, "Value2", None)
        return val is not None and str(val).strip() != ""
    except Exception:
        return True


def _apply_excel_auto_fit(ws: Any) -> None:
    ps = ws.PageSetup
    ps.Zoom = False
    ps.FitToPagesWide = 1
    ps.FitToPagesTall = False
    ps.LeftMargin = _MARGIN_POINTS_NARROW
    ps.RightMargin = _MARGIN_POINTS_NARROW
    ps.TopMargin = _MARGIN_POINTS_NARROW
    ps.BottomMargin = _MARGIN_POINTS_NARROW
    ps.HeaderMargin = _MARGIN_POINTS_NARROW / 2
    ps.FooterMargin = _MARGIN_POINTS_NARROW / 2
    try:
        used = ws.UsedRange
        width = float(used.Width)
        height = float(used.Height)
        ps.Orientation = _EXCEL_LANDSCAPE if width > height * 1.1 else _EXCEL_PORTRAIT
    except Exception:
        ps.Orientation = _EXCEL_PORTRAIT


def _export_excel_pdf(target: Any, dest_str: str, options: ConversionOptions) -> None:
    kwargs: dict[str, Any] = {
        "Type": 0,
        "Filename": dest_str,
        "Quality": _EXCEL_QUALITY_MINIMUM if options.excel_fast_export else _EXCEL_QUALITY_STANDARD,
        "IncludeDocProperties": False,
        "IgnorePrintAreas": False,
        "OpenAfterPublish": False,
    }
    if (
        options.excel_page_from is not None
        and options.excel_page_to is not None
        and int(options.excel_page_from) >= 1
        and int(options.excel_page_to) >= int(options.excel_page_from)
    ):
        kwargs["From"] = int(options.excel_page_from)
        kwargs["To"] = int(options.excel_page_to)
    try:
        target.ExportAsFixedFormat(**kwargs)
    except TypeError:
        target.ExportAsFixedFormat(0, dest_str)


def _apply_excel_sheet_selection_and_export(wb: Any, dest_pdf: Path, options: ConversionOptions) -> None:
    """Chọn các sheet hợp lệ (bỏ ẩn/trống), tùy chọn Auto-Fit, và xuất PDF."""
    visible_sheets: list[Any] = []
    for ws in wb.Worksheets:
        if getattr(ws, "Visible", _EXCEL_SHEET_VISIBLE) != _EXCEL_SHEET_VISIBLE:
            continue
        if not _is_sheet_non_empty(ws):
            continue
        visible_sheets.append(ws)

    if not visible_sheets:
        raise ConversionError("File Excel không có sheet hiển thị nào có dữ liệu.")

    if options.excel_sheet_mode == ExcelSheetMode.FIRST_OR_ACTIVE:
        active = getattr(wb, "ActiveSheet", None)
        if active is not None and any(getattr(s, "Name", None) == getattr(active, "Name", object()) for s in visible_sheets):
            target_sheets = [active]
        else:
            target_sheets = [visible_sheets[0]]
    else:
        target_sheets = visible_sheets

    app = getattr(wb, "Application", None)
    has_print_comm = app is not None and hasattr(app, "PrintCommunication")
    if has_print_comm:
        try:
            app.PrintCommunication = False
        except Exception:
            has_print_comm = False
    try:
        if options.excel_auto_fit:
            for ws in target_sheets:
                _apply_excel_auto_fit(ws)

        target_names = [str(getattr(s, "Name", "")) for s in target_sheets]
        if hasattr(wb, "selected_names"):
            wb.selected_names = target_names

        dest_str = str(Path(dest_pdf).resolve())
        try:
            total_ws_count = int(getattr(wb.Worksheets, "Count", -1))
        except Exception:
            total_ws_count = -1
        all_sheets_selected = total_ws_count > 0 and len(target_sheets) == total_ws_count

        if all_sheets_selected and hasattr(wb, "ExportAsFixedFormat"):
            export_target = wb
        else:
            # Select sheets cleanly so ActiveSheet.ExportAsFixedFormat exports grouped target sheets only
            target_sheets[0].Select(Replace=True)
            for ws in target_sheets[1:]:
                ws.Select(Replace=False)
            active_sheet = getattr(wb, "ActiveSheet", None)
            export_target = (
                active_sheet
                if (active_sheet is not None and hasattr(active_sheet, "ExportAsFixedFormat"))
                else wb
            )

        _export_excel_pdf(export_target, dest_str, options)
    finally:
        if has_print_comm:
            try:
                app.PrintCommunication = True
            except Exception:
                pass


def _copy_unblocked_temp(src: Path, dest: Path) -> None:
    """Sao chép nội dung file sang thư mục tạm, không mang theo luồng Mark-of-the-Web (Zone.Identifier)."""
    shutil.copyfile(src, dest)
    if sys.platform.startswith("win"):
        try:
            os.remove(f"{dest}:Zone.Identifier")
        except OSError:
            pass


def _is_office_file_validation_error(exc: Exception) -> bool:
    low = str(exc).lower()
    if any(tok in low for tok in ("password", "mật khẩu", "encrypted")):
        return False
    return any(
        tok in low
        for tok in (
            "detected a problem with this file",
            "file validation",
            "protected view",
            "cannot be opened",
        )
    )


def _set_skip_file_validation(excel_app: Any) -> None:
    """Bỏ qua Office File Validation trước MỖI lần Workbooks.Open (Excel tự reset sau mỗi lần mở)."""
    try:
        excel_app.FileValidation = _MSO_FILE_VALIDATION_SKIP
    except Exception:
        pass


def _friendly_office_error(kind: str, src: Path, exc: Exception) -> str:
    text = str(exc)
    low = text.lower()
    if _is_office_file_validation_error(exc):
        return (
            f"Microsoft {kind} chặn mở '{src.name}' do kiểm tra bảo mật Office File Validation "
            "(thường gặp với file .xls cũ xuất từ hệ thống ERP/hải quan). "
            "Hãy lưu lại file sang định dạng .xlsx hoặc thêm thư mục chứa file vào "
            "Excel → Options → Trust Center → Trusted Locations."
        )
    if "password" in low or "mật khẩu" in low or "encrypted" in low or "0x800a03ec" in low or "5408" in low:
        return f"File {kind} '{src.name}' có mật khẩu bảo vệ — vui lòng gỡ mật khẩu trước khi in."
    if "corrupt" in low or "damaged" in low or "format" in low:
        return f"File {kind} '{src.name}' bị hỏng hoặc sai định dạng ({text})."
    return f"Không thể chuyển đổi file {kind} '{src.name}' sang PDF: {text}"


_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_PROCESS_SET_INFORMATION = 0x0200


def _set_process_priority(pid: int | None, below_normal: bool) -> None:
    """Điều chỉnh mức ưu tiên tiến trình Office nền trên Windows (NORMAL khi in / BELOW_NORMAL khi nền)."""
    if not pid or not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(_PROCESS_SET_INFORMATION, False, int(pid))
        if not handle:
            return
        try:
            prio = _BELOW_NORMAL_PRIORITY_CLASS if below_normal else _NORMAL_PRIORITY_CLASS
            kernel32.SetPriorityClass(handle, prio)
        finally:
            kernel32.CloseHandle(handle)
    except Exception as exc:
        logger.debug("Không thể đặt ưu tiên tiến trình PID=%s: %s", pid, exc)


def _set_process_below_normal(pid: int | None) -> None:
    """Hạ mức ưu tiên tiến trình nền trên Windows để không gây giật lag ứng dụng đang dùng."""
    _set_process_priority(pid, below_normal=True)


def _is_com_disconnect_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(
        tok in low
        for tok in (
            "rpc server is unavailable",
            "the object invoked has disconnected",
            "call was rejected by callee",
            "0x800706ba",
            "0x80010108",
            "0x80010001",
            "com_error",
        )
    )


class OfficeSession:
    """Quản lý dùng chung 1 phiên Microsoft Excel/Word COM xuyên suốt cả lô in."""

    def __init__(
        self,
        excel_factory: Callable[[], Any] | None = None,
        word_factory: Callable[[], Any] | None = None,
        com_init: Callable[[], None] | None = None,
        com_uninit: Callable[[], None] | None = None,
        low_priority: bool = False,
    ) -> None:
        self._excel_factory = excel_factory
        self._word_factory = word_factory
        self._com_init = com_init
        self._com_uninit = com_uninit
        self._low_priority = bool(low_priority)
        self._excel_app: Any = None
        self._excel_pid: int | None = None
        self._excel_anchor_wb: Any = None
        self._aborted = False
        self._word_app: Any = None
        self._word_pid: int | None = None
        self._com_initialized = False

    def __enter__(self) -> OfficeSession:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _ensure_com(self) -> None:
        if self._com_initialized:
            return
        if self._com_init is not None:
            self._com_init()
            self._com_initialized = True
            return
        if not sys.platform.startswith("win"):
            raise ConversionError(
                "Chuyển đổi file Excel/Word yêu cầu chạy trên Windows có cài sẵn Microsoft Office."
            )
        try:
            import pythoncom

            pythoncom.CoInitialize()
            self._com_initialized = True
        except Exception as exc:
            raise ConversionError(f"Không thể khởi tạo Windows COM (pywin32): {exc}") from exc

    def _get_excel(self) -> Any:
        if self._excel_app is not None:
            return self._excel_app
        self._ensure_com()
        if self._excel_factory is not None:
            self._excel_app = self._excel_factory()
            return self._excel_app
        try:
            import win32com.client

            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            app.ScreenUpdating = False
            for attr, val in (
                ("EnableEvents", False),
                ("AskToUpdateLinks", False),
                ("DisplayStatusBar", False),
                ("AutomationSecurity", _MSO_AUTOMATION_SECURITY_FORCE_DISABLE),
                ("EnableLargeOperationAlert", False),
                ("AlertBeforeOverwriting", False),
            ):
                try:
                    setattr(app, attr, val)
                except Exception:
                    pass
            try:
                import win32process

                _, pid = win32process.GetWindowThreadProcessId(app.Hwnd)
                if pid:
                    self._excel_pid = int(pid)
                    if self._low_priority:
                        _set_process_below_normal(self._excel_pid)
            except Exception:
                self._excel_pid = None
            try:
                self._excel_anchor_wb = app.Workbooks.Add()
                app.Calculation = _EXCEL_CALC_MANUAL
            except Exception:
                pass
            self._excel_app = app
            logger.debug("Đã khởi chạy phiên Microsoft Excel nền (PID=%s).", self._excel_pid)
            return app
        except Exception as exc:
            raise ConversionError(
                f"Không mở được Microsoft Excel trên máy. Vui lòng kiểm tra Office đã cài đặt: {exc}"
            ) from exc

    def _get_word(self) -> Any:
        if self._word_app is not None:
            return self._word_app
        self._ensure_com()
        if self._word_factory is not None:
            self._word_app = self._word_factory()
            return self._word_app
        try:
            import win32com.client

            app = win32com.client.DispatchEx("Word.Application")
            app.Visible = False
            app.DisplayAlerts = 0
            try:
                app.AutomationSecurity = _MSO_AUTOMATION_SECURITY_FORCE_DISABLE
            except Exception:
                pass
            try:
                opts_obj = getattr(app, "Options", None)
                if opts_obj is not None:
                    opts_obj.ConfirmConversions = False
                    opts_obj.UpdateLinksAtPrint = False
            except Exception:
                pass
            try:
                import win32process

                hwnd = getattr(app, "Hwnd", None)
                if hwnd is None:
                    win = getattr(app, "ActiveWindow", None)
                    hwnd = getattr(win, "Hwnd", None) if win is not None else None
                if hwnd:
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    if pid:
                        self._word_pid = int(pid)
                        if self._low_priority:
                            _set_process_below_normal(self._word_pid)
            except Exception:
                self._word_pid = None
            self._word_app = app
            logger.debug("Đã khởi chạy phiên Microsoft Word nền (PID=%s).", self._word_pid)
            return app
        except Exception as exc:
            raise ConversionError(
                f"Không mở được Microsoft Word trên máy. Vui lòng kiểm tra Office đã cài đặt: {exc}"
            ) from exc

    def set_priority(self, below_normal: bool) -> None:
        self._low_priority = bool(below_normal)
        _set_process_priority(self._excel_pid, self._low_priority)
        _set_process_priority(self._word_pid, self._low_priority)

    def _open_excel_workbook(self, excel_app: Any, temp_src: Path, corrupt_load: int | None = None) -> Any:
        kwargs: dict[str, Any] = {
            "ReadOnly": True,
            "UpdateLinks": 0,
            "IgnoreReadOnlyRecommended": True,
            "Password": _DUMMY_PASSWORD,
            "WriteResPassword": _DUMMY_PASSWORD,
        }
        if corrupt_load is not None:
            kwargs["CorruptLoad"] = corrupt_load
        try:
            return excel_app.Workbooks.Open(str(temp_src), **kwargs)
        except TypeError:
            kwargs.pop("WriteResPassword", None)
            return excel_app.Workbooks.Open(str(temp_src), **kwargs)

    def convert_excel_to_pdf(self, src: Path, dest_pdf: Path, options: ConversionOptions) -> None:
        src = Path(src).resolve()
        dest_pdf = Path(dest_pdf).resolve()
        excel_app = self._get_excel()
        wb = None
        with tempfile.TemporaryDirectory(prefix="fp_xl_") as tmp_dir:
            temp_src = Path(tmp_dir) / src.name
            _copy_unblocked_temp(src, temp_src)
            try:
                _set_skip_file_validation(excel_app)
                try:
                    wb = self._open_excel_workbook(excel_app, temp_src)
                except Exception as open_exc:
                    if not _is_office_file_validation_error(open_exc):
                        raise
                    logger.warning(
                        "Excel chặn '%s' do Office File Validation — thử mở lại với chế độ sửa file (CorruptLoad=Repair).",
                        src.name,
                    )
                    _set_skip_file_validation(excel_app)
                    try:
                        wb = self._open_excel_workbook(excel_app, temp_src, corrupt_load=_EXCEL_CORRUPT_LOAD_REPAIR)
                    except Exception as repair_exc:
                        logger.warning(
                            "Chế độ CorruptLoad=Repair chưa mở được '%s' (%s) — thử qua ProtectedViewWindows.",
                            src.name,
                            repair_exc,
                        )
                        pvw = None
                        try:
                            pvw_coll = getattr(excel_app, "ProtectedViewWindows", None)
                            if pvw_coll is None:
                                raise open_exc
                            pvw = pvw_coll.Open(str(temp_src))
                            wb = pvw.Edit()
                        except Exception:
                            if pvw is not None:
                                try:
                                    pvw.Close()
                                except Exception:
                                    pass
                            raise open_exc
                _apply_excel_sheet_selection_and_export(wb, dest_pdf, options)
                if not dest_pdf.is_file() or dest_pdf.stat().st_size == 0:
                    raise ConversionError(f"Excel không tạo được file PDF cho '{src.name}'.")
            except ConversionError:
                raise
            except Exception as exc:
                raise ConversionError(_friendly_office_error("Excel", src, exc)) from exc
            finally:
                if wb is not None:
                    try:
                        wb.Close(SaveChanges=False)
                    except Exception:
                        pass

    def convert_word_to_pdf(self, src: Path, dest_pdf: Path) -> None:
        src = Path(src).resolve()
        dest_pdf = Path(dest_pdf).resolve()
        word_app = self._get_word()
        doc = None
        saved_printer = None
        try:
            saved_printer = getattr(word_app, "ActivePrinter", None)
        except Exception:
            saved_printer = None
        with tempfile.TemporaryDirectory(prefix="fp_wd_") as tmp_dir:
            temp_src = Path(tmp_dir) / src.name
            _copy_unblocked_temp(src, temp_src)
            try:
                open_kwargs: dict[str, Any] = {
                    "ConfirmConversions": False,
                    "ReadOnly": True,
                    "AddToRecentFiles": False,
                    "PasswordDocument": _DUMMY_PASSWORD,
                    "WritePasswordDocument": _DUMMY_PASSWORD,
                    "OpenAndRepair": False,
                }
                try:
                    doc = word_app.Documents.Open(str(temp_src), **open_kwargs)
                except TypeError:
                    open_kwargs.pop("WritePasswordDocument", None)
                    open_kwargs.pop("OpenAndRepair", None)
                    doc = word_app.Documents.Open(str(temp_src), **open_kwargs)
                doc.ExportAsFixedFormat(
                    OutputFileName=str(dest_pdf),
                    ExportFormat=_WORD_EXPORT_PDF,
                )
                if not dest_pdf.is_file() or dest_pdf.stat().st_size == 0:
                    raise ConversionError(f"Word không tạo được file PDF cho '{src.name}'.")
            except ConversionError:
                raise
            except Exception as exc:
                raise ConversionError(_friendly_office_error("Word", src, exc)) from exc
            finally:
                if doc is not None:
                    try:
                        doc.Close(SaveChanges=0)
                    except Exception:
                        pass
                if saved_printer is not None:
                    try:
                        if getattr(word_app, "ActivePrinter", None) != saved_printer:
                            word_app.ActivePrinter = saved_printer
                    except Exception:
                        pass

    def abort(self) -> None:
        """Ngắt khẩn cấp tiến trình Excel/Word nền riêng của phiên này khi người dùng bấm DỪNG IN."""
        self._aborted = True
        for kind, pid_attr in (("Excel", "_excel_pid"), ("Word", "_word_pid")):
            pid = getattr(self, pid_attr, None)
            if pid and sys.platform.startswith("win"):
                try:
                    kwargs: dict[str, Any] = {"capture_output": True, "shell": False}
                    if hasattr(subprocess, "CREATE_NO_WINDOW"):
                        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                    subprocess.run(["taskkill", "/F", "/PID", str(pid)], **kwargs)
                    logger.warning("Đã buộc dừng tiến trình %s nền PID=%s theo yêu cầu hủy in.", kind, pid)
                except Exception as exc:
                    logger.debug("Không taskkill được %s PID=%s: %s", kind, pid, exc)
                finally:
                    setattr(self, pid_attr, None)

    def close(self) -> None:
        if self._excel_anchor_wb is not None:
            try:
                self._excel_anchor_wb.Close(SaveChanges=False)
            except Exception:
                pass
            self._excel_anchor_wb = None

        if self._excel_app is not None:
            try:
                if not self._aborted:
                    self._excel_app.Quit()
                    logger.debug("Đã đóng phiên Microsoft Excel nền.")
            except Exception as exc:
                logger.debug("Bỏ qua lỗi khi đóng Excel COM: %s", exc)
            self._excel_app = None
        self._excel_pid = None

        if self._word_app is not None:
            try:
                if not self._aborted:
                    self._word_app.Quit()
                    logger.debug("Đã đóng phiên Microsoft Word nền.")
            except Exception as exc:
                logger.debug("Bỏ qua lỗi khi đóng Word COM: %s", exc)
            self._word_app = None
        self._word_pid = None

        if self._com_initialized:
            try:
                if self._com_uninit is not None:
                    self._com_uninit()
                elif sys.platform.startswith("win"):
                    import pythoncom

                    pythoncom.CoUninitialize()
            except Exception:
                pass
            self._com_initialized = False


class _WarmOfficeLane:
    """Pool luồng STA giữ ấm cho Excel hoặc Word COM (PriorityQueue + mở rộng song song + tự tái chế + tự phục hồi)."""

    def __init__(
        self,
        kind: str,
        session_factory: Callable[[], OfficeSession],
        idle_timeout_s: float = 180.0,
        max_jobs: int = 60,
        max_workers: int = 1,
    ) -> None:
        self.kind = kind
        self._factory = session_factory
        self._idle_timeout_s = max(5.0, float(idle_timeout_s))
        self._max_jobs = max(1, int(max_jobs))
        self._max_workers = max(1, min(4, int(max_workers)))
        self._queue: queue.PriorityQueue[tuple[int, int, tuple[Any, ...] | None]] = queue.PriorityQueue()
        self._seq = itertools.count()
        self._slot_seq = itertools.count(1)
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._sessions: dict[int, OfficeSession] = {}
        self._pending_jobs = 0
        self._stopped = False

    def set_max_workers(self, max_workers: int) -> None:
        with self._lock:
            self._max_workers = max(1, min(4, int(max_workers)))

    def submit(
        self,
        src: Path,
        dest_pdf: Path,
        options: ConversionOptions,
        priority: int = 0,
        timeout_s: float = 180.0,
    ) -> None:
        done = threading.Event()
        err_holder: list[Exception] = []
        with self._lock:
            if self._stopped:
                raise ConversionError(f"Phiên {self.kind} nền đã dừng.")
            self._threads = [t for t in self._threads if t.is_alive()]
            seq = next(self._seq)
            self._pending_jobs += 1
            self._queue.put((int(priority), seq, (src, dest_pdf, options, done, err_holder)))
            if len(self._threads) < self._max_workers and (not self._threads or self._pending_jobs > len(self._threads)):
                slot = next(self._slot_seq)
                t = threading.Thread(
                    target=self._worker_loop,
                    daemon=True,
                    name=f"FastPrint-Warm{self.kind}-{slot}",
                )
                self._threads.append(t)
                t.start()

        if not done.wait(timeout=timeout_s):
            self.abort()
            raise ConversionError(
                f"Chuyển đổi {self.kind} '{src.name}' quá thời gian chờ ({timeout_s:.0f}s) — đã tự khởi động lại phiên {self.kind}."
            )
        if err_holder:
            raise err_holder[0]

    @staticmethod
    def _safe_close_session(sess: OfficeSession | None) -> None:
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass

    def _worker_loop(self) -> None:
        tid = threading.get_ident()
        session: OfficeSession | None = None
        jobs_run = 0

        def _drop_local_session() -> None:
            nonlocal session, jobs_run
            old = session
            session = None
            jobs_run = 0
            with self._lock:
                self._sessions.pop(tid, None)
            self._safe_close_session(old)

        try:
            while True:
                try:
                    priority, _seq, payload = self._queue.get(timeout=self._idle_timeout_s)
                except queue.Empty:
                    _drop_local_session()
                    with self._lock:
                        cur = threading.current_thread()
                        self._threads = [t for t in self._threads if t.is_alive() and t is not cur]
                        return

                if payload is None:
                    _drop_local_session()
                    return

                src, dest_pdf, options, done, err_holder = payload
                try:
                    for attempt in range(2):
                        if session is None:
                            session = self._factory()
                            jobs_run = 0
                            with self._lock:
                                self._sessions[tid] = session
                        if hasattr(session, "set_priority"):
                            session.set_priority(below_normal=(priority >= 10))
                        try:
                            if self.kind == "Excel":
                                session.convert_excel_to_pdf(src, dest_pdf, options)
                            else:
                                session.convert_word_to_pdf(src, dest_pdf)
                            jobs_run += 1
                            if jobs_run >= self._max_jobs:
                                _drop_local_session()
                            break
                        except Exception as exc:
                            if attempt == 0 and _is_com_disconnect_error(exc):
                                logger.warning(
                                    "%s COM mất kết nối khi xử lý '%s' — tự tạo phiên mới và thử lại.",
                                    self.kind,
                                    src.name,
                                )
                                try:
                                    session.abort()
                                except Exception:
                                    pass
                                _drop_local_session()
                                continue
                            raise
                except Exception as exc:
                    err_holder.append(exc)
                finally:
                    with self._lock:
                        self._pending_jobs = max(0, self._pending_jobs - 1)
                    done.set()
        finally:
            _drop_local_session()
            with self._lock:
                cur = threading.current_thread()
                self._threads = [t for t in self._threads if t.is_alive() and t is not cur]

    def abort(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for sess in sessions:
            try:
                sess.abort()
            except Exception:
                pass

    def shutdown(self) -> None:
        with self._lock:
            self._stopped = True
            threads = [t for t in self._threads if t.is_alive()]
            for _ in range(max(1, len(threads))):
                self._queue.put((-999, next(self._seq), None))
        self.abort()
        deadline = time.monotonic() + 3.0
        for t in threads:
            rem = max(0.1, deadline - time.monotonic())
            t.join(timeout=rem)
        with self._lock:
            leftovers = list(self._sessions.values())
            self._sessions.clear()
            self._threads.clear()
        for sess in leftovers:
            self._safe_close_session(sess)


class WarmOfficePool:
    """Quản lý pool COM giữ ấm (nhiều tiến trình Excel song song & Word) với ưu tiên Print/Preview > nền."""

    def __init__(
        self,
        session_factory: Callable[[], OfficeSession] = OfficeSession,
        idle_timeout_s: float = 180.0,
        max_jobs: int = 60,
        excel_workers: int = 1,
    ) -> None:
        self._excel_lane = _WarmOfficeLane(
            "Excel",
            session_factory,
            idle_timeout_s=idle_timeout_s,
            max_jobs=max_jobs,
            max_workers=excel_workers,
        )
        self._word_lane = _WarmOfficeLane(
            "Word",
            session_factory,
            idle_timeout_s=idle_timeout_s,
            max_jobs=max_jobs,
            max_workers=1,
        )

    def set_excel_workers(self, workers: int) -> None:
        self._excel_lane.set_max_workers(max(1, min(4, int(workers))))

    def convert_excel(
        self,
        src: Path,
        dest_pdf: Path,
        options: ConversionOptions,
        priority: int = 0,
        timeout_s: float = 180.0,
    ) -> None:
        self._excel_lane.submit(src, dest_pdf, options, priority=priority, timeout_s=timeout_s)

    def convert_word(
        self,
        src: Path,
        dest_pdf: Path,
        options: ConversionOptions,
        priority: int = 0,
        timeout_s: float = 180.0,
    ) -> None:
        self._word_lane.submit(src, dest_pdf, options, priority=priority, timeout_s=timeout_s)

    def abort_all(self) -> None:
        self._excel_lane.abort()
        self._word_lane.abort()

    def shutdown(self) -> None:
        self._excel_lane.shutdown()
        self._word_lane.shutdown()


class DocumentConverter:
    """Chuyển đổi & kiểm tra tài liệu sang PDF kèm cache theo (path, mtime, size, options)."""

    def __init__(
        self,
        cache_dir: Path,
        office_session_factory: Callable[[], OfficeSession] | None = None,
        use_warm_pool: bool | None = None,
        excel_workers: int = 3,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._office_session_factory = office_session_factory or OfficeSession
        # Enable warm pool automatically for real OfficeSession on Windows unless explicitly disabled
        if use_warm_pool is None:
            self._use_warm_pool = (self._office_session_factory is OfficeSession) and sys.platform.startswith("win")
        else:
            self._use_warm_pool = bool(use_warm_pool)
        self._excel_workers = max(1, min(4, int(excel_workers)))
        self._warm_pool: WarmOfficePool | None = (
            WarmOfficePool(self._office_session_factory, excel_workers=self._excel_workers)
            if self._use_warm_pool
            else None
        )
        self._session_unlock_dir: Path | None = None
        self._unlock_lock = threading.Lock()
        self._inflight_lock = threading.Lock()
        self._inflight: dict[Path, threading.Event] = {}

    @property
    def has_warm_pool(self) -> bool:
        return self._warm_pool is not None

    def set_excel_workers(self, workers: int) -> None:
        clamped = max(1, min(4, int(workers)))
        self._excel_workers = clamped
        if self._warm_pool is not None:
            self._warm_pool.set_excel_workers(clamped)

    def _get_unlock_dir(self) -> Path:
        with self._unlock_lock:
            if self._session_unlock_dir is None or not self._session_unlock_dir.is_dir():
                self._session_unlock_dir = Path(tempfile.mkdtemp(prefix="fp_unlock_"))
            return self._session_unlock_dir

    def cleanup_session_unlocks(self) -> None:
        """Xóa toàn bộ file PDF mật khẩu đã giải mã tạm trong phiên khi thoát app (bảo mật)."""
        with self._unlock_lock:
            d = self._session_unlock_dir
            self._session_unlock_dir = None
        if d is not None:
            shutil.rmtree(d, ignore_errors=True)

    def abort_warm_pool(self) -> None:
        if self._warm_pool is not None:
            self._warm_pool.abort_all()

    def shutdown_warm_pool(self) -> None:
        if self._warm_pool is not None:
            self._warm_pool.shutdown()

    @staticmethod
    def prune_stale_temp_dirs(max_age_hours: float = 24.0) -> int:
        """Dọn thư mục tạm fp_unlock_* / fp_batch_* còn sót sau crash cũ."""
        removed = 0
        tmp_root = Path(tempfile.gettempdir())
        cutoff = time.time() - max_age_hours * 3600.0
        for prefix in ("fp_unlock_", "fp_batch_", "fp_watch_"):
            for entry in tmp_root.glob(f"{prefix}*"):
                if not entry.is_dir():
                    continue
                try:
                    if entry.stat().st_mtime < cutoff:
                        shutil.rmtree(entry, ignore_errors=True)
                        removed += 1
                except OSError:
                    pass
        return removed

    def prune_cache(self, max_bytes: int = 512 * 1024 * 1024, max_age_days: int = 14) -> int:
        """Giới hạn dung lượng và tuổi file cache để ổ đĩa luôn sạch & nhanh."""
        if not self.cache_dir.is_dir():
            return 0
        now = time.time()
        max_age_s = max_age_days * 86400.0
        entries: list[tuple[float, int, Path]] = []
        removed = 0
        for p in self.cache_dir.glob("*.pdf"):
            try:
                st = p.stat()
                if (now - st.st_mtime) > max_age_s:
                    p.unlink(missing_ok=True)
                    removed += 1
                    continue
                entries.append((st.st_mtime, st.st_size, p))
            except OSError:
                continue
        total_size = sum(sz for _mt, sz, _p in entries)
        if total_size > max_bytes:
            entries.sort(key=lambda x: x[0])  # oldest first
            for _mt, sz, p in entries:
                if total_size <= max_bytes:
                    break
                try:
                    p.unlink(missing_ok=True)
                    total_size -= sz
                    removed += 1
                except OSError:
                    continue
        if removed:
            logger.info("Đã dọn %d file cache PDF cũ/vượt dung lượng.", removed)
        return removed

    def create_office_session(self, low_priority: bool = False) -> OfficeSession:
        if self._office_session_factory is OfficeSession:
            return OfficeSession(low_priority=low_priority)
        try:
            return self._office_session_factory(low_priority=low_priority)  # type: ignore[call-arg]
        except TypeError:
            return self._office_session_factory()

    def _compute_cache_path(self, src: Path, file_type: FileType, options: ConversionOptions) -> Path:
        st = src.stat()
        payload = f"{src.resolve()}|{st.st_mtime_ns}|{st.st_size}|{options.cache_key_suffix(file_type)}"
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{digest}.pdf"

    @staticmethod
    def _count_pdf_pages(pdf_path: Path, password: str | None = None) -> int:
        try:
            count, pwd_req = fast_pdf_info(pdf_path, password=password)
            if pwd_req:
                raise PdfPasswordRequiredError(pdf_path)
        except ConversionError:
            raise
        except Exception as exc:
            raise ConversionError(f"File PDF '{pdf_path.name}' bị hỏng hoặc không đọc được: {exc}") from exc
        if count <= 0:
            raise ConversionError(f"File PDF '{pdf_path.name}' không có trang nào.")
        return count

    def _decrypt_pdf_to_cache(self, src: Path, password: str) -> tuple[Path, int]:
        """Giải mã PDF mật khẩu vào thư mục tạm RIÊNG CỦA PHIÊN (tự xóa sạch khi thoát app)."""
        st = src.stat()
        payload = f"{src.resolve()}|{st.st_mtime_ns}|{st.st_size}|pdf:unlocked"
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
        unlock_dir = self._get_unlock_dir()
        out_path = unlock_dir / f"{digest}.pdf"
        if out_path.is_file() and out_path.stat().st_size > 0:
            cnt, pwd_req = fast_pdf_info(out_path)
            if not pwd_req and cnt > 0:
                return out_path, cnt
        try:
            count = fast_pdf_decrypt_to_file(src, password, out_path)
            return out_path, count
        except PdfFastPasswordError as exc:
            raise PdfPasswordRequiredError(src, f"Mật khẩu không đúng cho '{src.name}'.") from exc
        except ValueError as exc:
            raise ConversionError(str(exc)) from exc

    def convert_pdf_check(
        self,
        src: Path,
        password: str | None = None,
        password_candidates: list[str] | None = None,
    ) -> tuple[Path, int]:
        resolved = Path(src).resolve()
        if not resolved.is_file():
            raise ConversionError(f"Không tìm thấy file: {resolved}")
        try:
            count, pwd_req = fast_pdf_info(resolved)
            if not pwd_req:
                if count <= 0:
                    raise ConversionError(f"File PDF '{resolved.name}' không có trang nào.")
                return resolved, count
        except ConversionError:
            raise
        except Exception as exc:
            raise ConversionError(f"File PDF '{resolved.name}' bị hỏng hoặc không đọc được: {exc}") from exc

        candidates: list[str] = []
        if password is not None:
            candidates.append(password)
        if password_candidates:
            for c in password_candidates:
                if c not in candidates:
                    candidates.append(c)

        for cand in candidates:
            try:
                return self._decrypt_pdf_to_cache(resolved, cand)
            except PdfPasswordRequiredError:
                continue

        raise PdfPasswordRequiredError(resolved)

    def convert_image_to_pdf(
        self,
        src: Path,
        dest_pdf: Path,
        paper_size: PaperSize = PaperSize.A4,
        orientation: OrientationMode = OrientationMode.AUTO,
        image_rotation: int = 0,
        image_offset_x: float = 0.0,
        image_offset_y: float = 0.0,
        image_scale: float = 1.0,
    ) -> int:
        resolved = Path(src).resolve()
        pages: list[Image.Image] = []
        base_w, base_h = _PAPER_PIXELS_200DPI[paper_size]
        rot = int(image_rotation) % 360

        try:
            with Image.open(resolved) as img:
                try:
                    if getattr(img, "format", "").upper() == "JPEG":
                        img.draft("RGB", (base_h, base_h))
                except Exception:
                    pass
                for raw_frame in ImageSequence.Iterator(img):
                    frame = ImageOps.exif_transpose(raw_frame)
                    if frame.mode in ("RGBA", "LA") or (frame.mode == "P" and "transparency" in frame.info):
                        rgba = frame.convert("RGBA")
                        bg = Image.new("RGB", rgba.size, (255, 255, 255))
                        bg.paste(rgba, mask=rgba.split()[3])
                        rgb = bg
                    else:
                        rgb = frame.convert("RGB")

                    if rot != 0:
                        rgb = rgb.rotate(-rot, expand=True)

                    if orientation == OrientationMode.LANDSCAPE:
                        canvas_w, canvas_h = base_h, base_w
                    elif orientation == OrientationMode.PORTRAIT:
                        canvas_w, canvas_h = base_w, base_h
                    else:
                        if rgb.width > rgb.height:
                            canvas_w, canvas_h = base_h, base_w
                        else:
                            canvas_w, canvas_h = base_w, base_h

                    max_w = canvas_w - 2 * _IMAGE_MARGIN_PX
                    max_h = canvas_h - 2 * _IMAGE_MARGIN_PX
                    base_scale = min(max_w / max(1, rgb.width), max_h / max(1, rgb.height))
                    scale = base_scale * max(0.2, min(3.0, float(image_scale)))
                    new_w = max(1, int(round(rgb.width * scale)))
                    new_h = max(1, int(round(rgb.height * scale)))
                    resized = rgb.resize((new_w, new_h), Image.Resampling.BICUBIC)

                    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
                    off_px_x = int(round(float(image_offset_x) * max_w * 0.5))
                    off_px_y = int(round(float(image_offset_y) * max_h * 0.5))
                    offset_x = (canvas_w - new_w) // 2 + off_px_x
                    offset_y = (canvas_h - new_h) // 2 + off_px_y
                    canvas.paste(resized, (offset_x, offset_y))
                    pages.append(canvas)
        except ConversionError:
            raise
        except Exception as exc:
            raise ConversionError(f"Không thể đọc file ảnh '{resolved.name}': {exc}") from exc

        if not pages:
            raise ConversionError(f"File ảnh '{resolved.name}' không chứa dữ liệu trang.")

        first, rest = pages[0], pages[1:]
        first.save(
            str(dest_pdf),
            format="PDF",
            resolution=200.0,
            quality=84,
            optimize=False,
            save_all=bool(rest),
            append_images=rest,
        )
        return len(pages)

    def convert(
        self,
        src: Path,
        file_type: FileType,
        options: ConversionOptions,
        session: OfficeSession | None = None,
        password: str | None = None,
        password_candidates: list[str] | None = None,
        priority: int = 0,
    ) -> ConversionResult:
        t0 = time.perf_counter()
        resolved = Path(src).resolve()
        if not resolved.is_file():
            raise ConversionError(f"Không tìm thấy file: {resolved}")

        if file_type == FileType.PDF:
            pdf_path, page_count = self.convert_pdf_check(
                resolved,
                password=password,
                password_candidates=password_candidates,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            logger.debug("Kiểm tra PDF '%s': %d trang (%.1f ms)", resolved.name, page_count, elapsed)
            return ConversionResult(resolved, pdf_path, page_count, from_cache=(pdf_path == resolved), elapsed_ms=elapsed)

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = self._compute_cache_path(resolved, file_type, options)

        # In-flight deduplication: if another thread is already converting this exact cache_path, wait and reuse!
        wait_event: threading.Event | None = None
        is_owner = False
        while True:
            if cache_path.is_file() and cache_path.stat().st_size > 0:
                try:
                    page_count = self._count_pdf_pages(cache_path)
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    logger.debug("Dùng cache PDF cho '%s' (%d trang, %.1f ms)", resolved.name, page_count, elapsed)
                    return ConversionResult(resolved, cache_path, page_count, from_cache=True, elapsed_ms=elapsed)
                except ConversionError:
                    cache_path.unlink(missing_ok=True)

            with self._inflight_lock:
                existing_ev = self._inflight.get(cache_path)
                if existing_ev is None:
                    my_ev = threading.Event()
                    self._inflight[cache_path] = my_ev
                    is_owner = True
                    break
                wait_event = existing_ev
            wait_event.wait(timeout=180.0)
            # Re-check cache after the leader finishes
            if cache_path.is_file() and cache_path.stat().st_size > 0:
                continue
            # Leader failed — try taking ownership ourselves on next loop iteration
            if not is_owner:
                with self._inflight_lock:
                    if cache_path not in self._inflight:
                        my_ev = threading.Event()
                        self._inflight[cache_path] = my_ev
                        is_owner = True
                        break

        fd, tmp_name = tempfile.mkstemp(prefix="conv_", suffix=".pdf", dir=str(self.cache_dir))
        os.close(fd)
        tmp_pdf = Path(tmp_name)
        try:
            if file_type == FileType.IMAGE:
                page_count = self.convert_image_to_pdf(
                    resolved,
                    tmp_pdf,
                    paper_size=options.image_paper_size,
                    orientation=options.image_orientation,
                    image_rotation=options.image_rotation,
                    image_offset_x=options.image_offset_x,
                    image_offset_y=options.image_offset_y,
                    image_scale=options.image_scale,
                )
            elif file_type == FileType.EXCEL:
                if session is not None:
                    session.convert_excel_to_pdf(resolved, tmp_pdf, options)
                elif self._warm_pool is not None:
                    self._warm_pool.convert_excel(resolved, tmp_pdf, options, priority=priority)
                else:
                    with self.create_office_session() as own_session:
                        own_session.convert_excel_to_pdf(resolved, tmp_pdf, options)
                page_count = self._count_pdf_pages(tmp_pdf)
            elif file_type == FileType.WORD:
                if session is not None:
                    session.convert_word_to_pdf(resolved, tmp_pdf)
                elif self._warm_pool is not None:
                    self._warm_pool.convert_word(resolved, tmp_pdf, options, priority=priority)
                else:
                    with self.create_office_session() as own_session:
                        own_session.convert_word_to_pdf(resolved, tmp_pdf)
                page_count = self._count_pdf_pages(tmp_pdf)
            else:
                raise ConversionError(f"Định dạng chưa được hỗ trợ: {file_type}")

            os.replace(tmp_pdf, cache_path)
            elapsed = (time.perf_counter() - t0) * 1000.0
            logger.info(
                "Đã chuyển đổi '%s' -> PDF (%d trang, %.0f ms)",
                resolved.name,
                page_count,
                elapsed,
            )
            return ConversionResult(resolved, cache_path, page_count, from_cache=False, elapsed_ms=elapsed)
        except Exception:
            tmp_pdf.unlink(missing_ok=True)
            raise
        finally:
            if is_owner:
                with self._inflight_lock:
                    ev = self._inflight.pop(cache_path, None)
                    if ev is not None:
                        ev.set()

    def clear_cache(self) -> int:
        removed = 0
        if not self.cache_dir.is_dir():
            return 0
        for p in self.cache_dir.glob("*.pdf"):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
        logger.info("Đã xóa %d file cache PDF.", removed)
        return removed
