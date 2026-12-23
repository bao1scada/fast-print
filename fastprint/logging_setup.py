# -*- coding: utf-8 -*-
"""Ghi log xoay vòng UTF-8 mức DEBUG, bắt lỗi toàn cục (crash hooks) và xuất gói ZIP chẩn đoán."""
from __future__ import annotations

import json
import logging
import platform
import sys
import threading
import traceback
import zipfile
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from fastprint import APP_NAME, __version__
from fastprint.paths import AppPaths, locate_sumatra_pdf

LogRecordCallback = Callable[[str, str], None]

_MAX_RECENT_LINES = 500
_LOG_FORMAT = (
    "%(asctime)s.%(msecs)03d | %(levelname)-7s | %(threadName)s | "
    "%(name)s:%(funcName)s:%(lineno)d | %(message)s"
)
_UI_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
_DATE_FMT = "%Y-%m-%d %H:%M:%S"

_recent_lock = threading.Lock()
_recent_logs: deque[str] = deque(maxlen=_MAX_RECENT_LINES)
_active_log_file: Path | None = None
_last_env_snapshot: dict[str, Any] = {}
_crash_hooks_installed = False
_qt_prev_handler = None


class _RingBufferHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FMT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            with _recent_lock:
                _recent_logs.append(line)
        except Exception:
            pass


class _UiCallbackHandler(logging.Handler):
    def __init__(self, callback: LogRecordCallback) -> None:
        super().__init__(level=logging.INFO)
        self._callback = callback
        self.setFormatter(logging.Formatter(_UI_FORMAT, datefmt="%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._callback(record.levelname, msg)
        except Exception:
            pass


def get_recent_logs() -> list[str]:
    """Trả về tối đa 500 dòng log gần nhất (thread-safe)."""
    with _recent_lock:
        return list(_recent_logs)


def get_active_log_file() -> Path | None:
    return _active_log_file


def setup_logging(logs_dir: Path, ui_callback: LogRecordCallback | None = None) -> Path:
    """Cấu hình logger 'fastprint' ghi file xoay vòng UTF-8 DEBUG + tùy chọn callback cho UI."""
    global _active_log_file
    logs_dir = Path(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    log_path = logs_dir / f"fastprint_{today}.log"
    _active_log_file = log_path

    logger = logging.getLogger("fastprint")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Close & remove existing handlers to prevent duplicates when reconfiguring in tests/restarts
    for handler in list(logger.handlers):
        try:
            handler.close()
        except Exception:
            pass
        logger.removeHandler(handler)

    with _recent_lock:
        _recent_logs.clear()

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=10,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FMT))
    logger.addHandler(file_handler)

    ring_handler = _RingBufferHandler()
    logger.addHandler(ring_handler)

    if ui_callback is not None:
        logger.addHandler(_UiCallbackHandler(ui_callback))

    logger.debug("Đã khởi tạo hệ thống ghi log: %s", log_path)
    return log_path


def _write_crash_file(logs_dir: Path, source: str, details: str) -> Path | None:
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        crash_file = logs_dir / f"crash_{stamp}.log"
        header = (
            f"=== FASTPRINT CRASH REPORT ===\n"
            f"Phiên bản: {APP_NAME} v{__version__}\n"
            f"Thời gian: {datetime.now().isoformat()}\n"
            f"Nguồn lỗi: {source}\n"
            f"Hệ điều hành: {platform.platform()}\n"
            f"Python: {sys.version}\n"
            f"==============================\n\n"
        )
        crash_file.write_text(header + details, encoding="utf-8")
        return crash_file
    except OSError:
        return None


def install_crash_hooks(logs_dir: Path) -> None:
    """Cài đặt hook bắt lỗi không xử lý cho main thread, background thread và Qt."""
    global _qt_prev_handler
    target_logs_dir = Path(logs_dir)
    logger = logging.getLogger("fastprint.crash")

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logger.critical("Lỗi không bắt được (main thread):\n%s", tb_text)
        crash_path = _write_crash_file(target_logs_dir, "sys.excepthook", tb_text)
        if crash_path:
            logger.critical("Đã lưu báo cáo sự cố tại: %s", crash_path)

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        tb_text = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        )
        tname = getattr(args.thread, "name", "unknown")
        logger.critical("Lỗi không bắt được trong thread '%s':\n%s", tname, tb_text)
        _write_crash_file(target_logs_dir, f"threading.excepthook ({tname})", tb_text)

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook

    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        def _qt_handler(mode, context, message) -> None:
            loc = ""
            if context and getattr(context, "file", None):
                loc = f" [{context.file}:{context.line}]"
            if mode == QtMsgType.QtFatalMsg:
                logger.critical("QtFatal%s: %s", loc, message)
                _write_crash_file(target_logs_dir, "QtFatalMsg", f"{loc}\n{message}\n")
            elif mode == QtMsgType.QtCriticalMsg:
                logger.error("QtCritical%s: %s", loc, message)
            elif mode == QtMsgType.QtWarningMsg:
                logger.warning("QtWarning%s: %s", loc, message)
            else:
                logger.debug("QtMsg%s: %s", loc, message)

        _qt_prev_handler = qInstallMessageHandler(_qt_handler)
    except Exception:
        pass


def _is_pywin32_available() -> bool:
    try:
        import win32print  # noqa: F401
        return True
    except Exception:
        return False


def log_environment_snapshot(
    paths: AppPaths,
    printers: list[str] | None = None,
    default_printer: str | None = None,
) -> dict[str, Any]:
    """Thu thập và ghi snapshot thông tin môi trường để hỗ trợ chẩn đoán lỗi."""
    global _last_env_snapshot
    sumatra = locate_sumatra_pdf(paths)
    snapshot: dict[str, Any] = {
        "app_name": APP_NAME,
        "app_version": __version__,
        "timestamp": datetime.now().isoformat(),
        "platform": platform.platform(),
        "system": sys.platform,
        "machine": platform.machine(),
        "python_version": sys.version,
        "frozen": bool(getattr(sys, "frozen", False)),
        "app_dir": str(paths.app_dir),
        "bundle_dir": str(paths.bundle_dir),
        "data_dir": str(paths.data_dir),
        "logs_dir": str(paths.logs_dir),
        "cache_dir": str(paths.cache_dir),
        "sumatra_pdf_path": str(sumatra) if sumatra else None,
        "pywin32_available": _is_pywin32_available(),
        "printers": list(printers) if printers is not None else [],
        "default_printer": default_printer or "",
    }
    _last_env_snapshot = snapshot
    logger = logging.getLogger("fastprint.env")
    logger.info(
        "Khởi động %s v%s | OS=%s | Python=%s | Frozen=%s | SumatraPDF=%s | Máy in mặc định='%s'",
        APP_NAME,
        __version__,
        snapshot["platform"],
        platform.python_version(),
        snapshot["frozen"],
        snapshot["sumatra_pdf_path"] or "KHÔNG TÌM THẤY (dùng GDI dự phòng)",
        snapshot["default_printer"] or "(chưa có)",
    )
    logger.debug("Snapshot môi trường đầy đủ: %s", json.dumps(snapshot, ensure_ascii=False))
    return snapshot


def export_diagnostic_bundle(
    output_zip: Path,
    paths: AppPaths,
    extra_info: dict[str, Any] | None = None,
) -> Path:
    """Đóng gói logs, settings.json, environment_info.json và recent_logs.txt thành file ZIP gửi fix bug."""
    out = Path(output_zip)
    out.parent.mkdir(parents=True, exist_ok=True)

    env_data: dict[str, Any] = dict(_last_env_snapshot) if _last_env_snapshot else {
        "app_name": APP_NAME,
        "app_version": __version__,
        "platform": platform.platform(),
        "python_version": sys.version,
        "frozen": bool(getattr(sys, "frozen", False)),
        "app_dir": str(paths.app_dir),
        "data_dir": str(paths.data_dir),
        "logs_dir": str(paths.logs_dir),
    }
    env_data["exported_at"] = datetime.now().isoformat()
    if extra_info:
        env_data["extra"] = extra_info

    # Ensure buffered file handlers flush before zipping
    logger = logging.getLogger("fastprint")
    for handler in logger.handlers:
        try:
            handler.flush()
        except Exception:
            pass

    log_files: list[Path] = []
    if paths.logs_dir.is_dir():
        candidates = sorted(
            paths.logs_dir.glob("*.log*"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        log_files = [p for p in candidates if p.is_file()][:10]

    with zipfile.ZipFile(out, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("environment_info.json", json.dumps(env_data, ensure_ascii=False, indent=2))
        zf.writestr("recent_logs.txt", "\n".join(get_recent_logs()))

        if paths.settings_file.is_file():
            zf.write(paths.settings_file, arcname="settings.json")

        for lf in log_files:
            zf.write(lf, arcname=f"logs/{lf.name}")

    logging.getLogger("fastprint.diag").info("Đã xuất gói chẩn đoán lỗi: %s", out)
    return out
