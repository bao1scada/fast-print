# -*- coding: utf-8 -*-
"""Theo dõi thư mục (Watch Folder): chờ ghi ổn định, tự động in ngầm, chuyển Da_In/ & Loi/."""
from __future__ import annotations

import logging
import shutil
import tempfile
import time
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastprint.batch_planner import build_batch_plan
from fastprint.converter import ConversionOptions, DocumentConverter
from fastprint.models import FileStatus, FileType, PrintSettings, QueueItem
from fastprint.print_engine import PrintBackend
from fastprint.scanner import detect_file_type, scan_inputs

logger = logging.getLogger("fastprint.watch")

WATCH_DONE_DIR = "Da_In"
WATCH_ERROR_DIR = "Loi"


@dataclass
class WatchEvent:
    source_path: Path
    success: bool
    destination_path: Path | None
    message: str


@dataclass
class _TrackedFile:
    size: int
    mtime_ns: int
    stable_since: float


def safe_move_file(src: Path, dest_dir: Path) -> Path:
    """Di chuyển file vào dest_dir, tự thêm hậu tố thời gian nếu bị trùng tên."""
    src_path = Path(src)
    target_dir = Path(dest_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    candidate = target_dir / src_path.name
    if candidate.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate = target_dir / f"{src_path.stem}_{stamp}{src_path.suffix}"
        counter = 1
        while candidate.exists():
            candidate = target_dir / f"{src_path.stem}_{stamp}_{counter}{src_path.suffix}"
            counter += 1

    shutil.move(str(src_path), str(candidate))
    return candidate


def _write_error_sidecar(moved_file: Path, message: str, tb_text: str) -> Path | None:
    sidecar = moved_file.with_name(f"{moved_file.name}.error.txt")
    content = (
        f"Thời gian: {datetime.now().isoformat()}\n"
        f"File gốc: {moved_file.name}\n"
        f"Lỗi: {message}\n"
        f"\n--- Chi tiết kỹ thuật (Traceback) ---\n{tb_text}\n"
    )
    try:
        sidecar.write_text(content, encoding="utf-8")
        return sidecar
    except OSError:
        return None


def _is_readable(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


class WatchFolderProcessor:
    """Quét định kỳ Watch Folder và tự động chuyển đổi/đẩy in các file mới đã ghi xong."""

    def __init__(
        self,
        watch_dir: Path,
        settings_provider: Callable[[], PrintSettings],
        converter: DocumentConverter,
        backend_provider: Callable[[], PrintBackend],
        recursive: bool = False,
        debounce_seconds: float = 2.5,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.watch_dir = Path(watch_dir)
        self._settings_provider = settings_provider
        self._converter = converter
        self._backend_provider = backend_provider
        self.recursive = recursive
        self.debounce_seconds = max(0.5, float(debounce_seconds))
        self._clock = clock
        self._tracked: dict[Path, _TrackedFile] = {}
        self._warned_no_printer = False

    def poll_once(self) -> list[WatchEvent]:
        if not self.watch_dir.is_dir():
            return []

        now = self._clock()
        found = scan_inputs(
            [self.watch_dir],
            recursive=self.recursive,
            ignore_dir_names={WATCH_DONE_DIR, WATCH_ERROR_DIR},
        )
        found_set = set(found)

        # Prune vanished files
        for old_path in list(self._tracked.keys()):
            if old_path not in found_set or not old_path.is_file():
                del self._tracked[old_path]

        ready: list[Path] = []
        for fpath in found:
            try:
                st = fpath.stat()
            except OSError:
                continue
            prev = self._tracked.get(fpath)
            if prev is None or prev.size != st.st_size or prev.mtime_ns != st.st_mtime_ns:
                self._tracked[fpath] = _TrackedFile(
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    stable_since=now,
                )
                continue
            if (now - prev.stable_since) >= self.debounce_seconds and _is_readable(fpath):
                ready.append(fpath)

        if not ready:
            return []

        settings = self._settings_provider()
        if not settings.printer_name:
            if not self._warned_no_printer:
                logger.warning("Watch Folder phát hiện file mới nhưng chưa chọn máy in — tạm giữ file chờ cấu hình.")
                self._warned_no_printer = True
            return [
                WatchEvent(
                    source_path=ready[0],
                    success=False,
                    destination_path=None,
                    message="Chưa chọn máy in đích — vui lòng chọn máy in để Watch Folder tự động in.",
                )
            ]
        self._warned_no_printer = False

        events: list[WatchEvent] = []
        needs_office = any(detect_file_type(p) in (FileType.EXCEL, FileType.WORD) for p in ready)
        office_ctx = self._converter.create_office_session() if needs_office else None
        backend = self._backend_provider()

        try:
            session = office_ctx.__enter__() if office_ctx is not None else None
            for fpath in ready:
                events.append(self._process_one(fpath, settings, backend, session))
        finally:
            if office_ctx is not None:
                office_ctx.__exit__(None, None, None)

        return events

    def _process_one(
        self,
        fpath: Path,
        settings: PrintSettings,
        backend: PrintBackend,
        session,
    ) -> WatchEvent:
        ftype = detect_file_type(fpath)
        if ftype is None:
            self._tracked.pop(fpath, None)
            return WatchEvent(fpath, False, None, f"Định dạng không được hỗ trợ: {fpath.name}")

        conv_opts = ConversionOptions(
            excel_auto_fit=settings.excel_auto_fit,
            excel_sheet_mode=settings.excel_sheet_mode,
            image_paper_size=settings.paper_size,
            image_orientation=settings.orientation,
        )

        try:
            logger.info("Watch Folder bắt đầu xử lý: %s", fpath.name)
            conv_res = self._converter.convert(fpath, ftype, conv_opts, session=session)
            item = QueueItem(
                id=f"watch-{fpath.name}",
                path=fpath,
                file_type=ftype,
                checked=True,
                status=FileStatus.READY,
                converted_pdf=conv_res.pdf_path,
                source_page_count=conv_res.page_count,
            )
            with tempfile.TemporaryDirectory(prefix="fp_watch_") as tmp_dir:
                plan = build_batch_plan([item], settings, Path(tmp_dir))
                for sub_job in plan.sub_jobs:
                    backend.print_subjob(sub_job, settings.printer_name)

            dest = safe_move_file(fpath, self.watch_dir / WATCH_DONE_DIR)
            self._tracked.pop(fpath, None)
            msg = f"Đã in thành công ({conv_res.page_count} tr.) và chuyển vào {WATCH_DONE_DIR}/{dest.name}"
            logger.info("Watch Folder OK: %s -> %s", fpath.name, dest)
            return WatchEvent(fpath, True, dest, msg)
        except Exception as exc:
            tb_text = traceback.format_exc()
            err_msg = str(exc)
            logger.exception("Watch Folder LỖI với '%s': %s", fpath.name, err_msg)
            dest: Path | None = None
            try:
                dest = safe_move_file(fpath, self.watch_dir / WATCH_ERROR_DIR)
                _write_error_sidecar(dest, err_msg, tb_text)
            except OSError as move_exc:
                logger.error("Không thể chuyển file lỗi '%s' sang %s/: %s", fpath.name, WATCH_ERROR_DIR, move_exc)
            self._tracked.pop(fpath, None)
            return WatchEvent(fpath, False, dest, f"Lỗi khi in '{fpath.name}': {err_msg}")
