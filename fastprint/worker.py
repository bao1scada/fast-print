# -*- coding: utf-8 -*-
"""Các worker chạy nền trên QThread để giao diện không bao giờ bị đơ khi chuyển đổi/in."""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Signal

from fastprint.batch_planner import build_batch_plan
from fastprint.converter import ConversionOptions, DocumentConverter
from fastprint.models import FileStatus, FileType, PrintSettings, QueueItem
from fastprint.print_engine import PrintBackend
from fastprint.watch_folder import WatchFolderProcessor

logger = logging.getLogger("fastprint.worker")


class PreflightConvertWorker(QThread):
    """Kiểm tra & chuyển đổi trước toàn bộ các file đã tick (tái sử dụng 1 phiên Office COM)."""

    item_status_changed = Signal(str, str, int, str, str)  # item_id, status_val, pages, pdf_path, err
    progress_changed = Signal(int, int, str)
    finished_preflight = Signal(list, list, bool)  # ready_ids, failed_ids, cancelled

    def __init__(
        self,
        items: list[QueueItem],
        converter: DocumentConverter,
        options: ConversionOptions,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._items = list(items)
        self._converter = converter
        self._options = options
        self._cancel = cancel_event

    def run(self) -> None:
        ready_ids: list[str] = []
        failed_ids: list[str] = []
        total = len(self._items)
        has_office = any(it.file_type in (FileType.EXCEL, FileType.WORD) for it in self._items)
        office_ctx = self._converter.create_office_session() if has_office else None

        try:
            session = office_ctx.__enter__() if office_ctx is not None else None
            for idx, item in enumerate(self._items, start=1):
                if self._cancel.is_set():
                    logger.info("Đã hủy bước kiểm tra trước (pre-flight).")
                    self.finished_preflight.emit(ready_ids, failed_ids, True)
                    return

                self.progress_changed.emit(idx - 1, total, f"Đang kiểm tra ({idx}/{total}): {item.path.name}")
                self.item_status_changed.emit(item.id, FileStatus.CONVERTING.value, 0, "", "")
                try:
                    res = self._converter.convert(
                        item.path,
                        item.file_type,
                        self._options,
                        session=session,
                    )
                    ready_ids.append(item.id)
                    self.item_status_changed.emit(
                        item.id,
                        FileStatus.READY.value,
                        res.page_count,
                        str(res.pdf_path),
                        "",
                    )
                except Exception as exc:
                    err = str(exc)
                    logger.exception("Pre-flight lỗi ở '%s': %s", item.path.name, err)
                    failed_ids.append(item.id)
                    self.item_status_changed.emit(item.id, FileStatus.ERROR.value, 0, "", err)

                self.progress_changed.emit(idx, total, f"Đã kiểm tra ({idx}/{total}): {item.path.name}")
        finally:
            if office_ctx is not None:
                try:
                    office_ctx.__exit__(None, None, None)
                except Exception:
                    pass

        self.finished_preflight.emit(ready_ids, failed_ids, False)


class PrintDispatchWorker(QThread):
    """Lập kế hoạch BatchPlan và đẩy từng cụm/file ra máy in, hỗ trợ Tạm dừng / Hủy."""

    subjob_progress = Signal(int, int, str)
    items_printing = Signal(list)
    items_done = Signal(list)
    items_failed = Signal(list, str)
    finished_print = Signal(int, int, bool)  # success_items, fail_items, cancelled

    def __init__(
        self,
        items: list[QueueItem],
        settings: PrintSettings,
        backend_provider: Callable[[], PrintBackend],
        pause_event: threading.Event,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._items = list(items)
        self._settings = settings
        self._backend_provider = backend_provider
        self._pause = pause_event
        self._cancel = cancel_event

    def _wait_if_paused(self) -> bool:
        while self._pause.is_set():
            if self._cancel.is_set():
                return True
            time.sleep(0.1)
        return self._cancel.is_set()

    def run(self) -> None:
        tmp_dir = Path(tempfile.mkdtemp(prefix="fp_batch_"))
        success_items = 0
        fail_items = 0
        cancelled = False
        try:
            plan = build_batch_plan(self._items, self._settings, tmp_dir)
            backend = self._backend_provider()
            total_jobs = len(plan.sub_jobs)

            for idx, sub_job in enumerate(plan.sub_jobs, start=1):
                if self._wait_if_paused():
                    cancelled = True
                    break

                self.items_printing.emit(list(sub_job.source_item_ids))
                self.subjob_progress.emit(
                    idx - 1,
                    total_jobs,
                    f"Đang in ({idx}/{total_jobs}): {sub_job.label} — {backend.name}",
                )
                try:
                    backend.print_subjob(sub_job, self._settings.printer_name)
                    success_items += len(sub_job.source_item_ids)
                    self.items_done.emit(list(sub_job.source_item_ids))
                except Exception as exc:
                    err = str(exc)
                    logger.exception("Lỗi in sub-job '%s': %s", sub_job.label, err)
                    fail_items += len(sub_job.source_item_ids)
                    self.items_failed.emit(list(sub_job.source_item_ids), err)

                self.subjob_progress.emit(idx, total_jobs, f"Đã gửi ({idx}/{total_jobs}): {sub_job.label}")
        except Exception as exc:
            err = str(exc)
            logger.exception("Lỗi tổng quát trong quá trình in: %s", err)
            all_ids = [it.id for it in self._items]
            fail_items = len(all_ids)
            self.items_failed.emit(all_ids, err)
        finally:
            # Delay slightly before deleting merged temp PDFs so SumatraPDF/Spooler finishes reading handles
            if not self._cancel.is_set():
                time.sleep(0.3)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        self.finished_print.emit(success_items, fail_items, cancelled)


class SinglePreviewWorker(QThread):
    """Chuyển đổi nền 1 file Excel/Word/Ảnh để hiển thị khung xem trước (tái dùng cache lúc in)."""

    preview_ready = Signal(str, str, int)  # item_id, pdf_path, page_count
    preview_failed = Signal(str, str)  # item_id, error_msg

    def __init__(
        self,
        item: QueueItem,
        converter: DocumentConverter,
        options: ConversionOptions,
    ) -> None:
        super().__init__()
        self._item = item
        self._converter = converter
        self._options = options

    def run(self) -> None:
        try:
            res = self._converter.convert(
                self._item.path,
                self._item.file_type,
                self._options,
            )
            self.preview_ready.emit(self._item.id, str(res.pdf_path), res.page_count)
        except Exception as exc:
            logger.warning("Không tạo được bản xem trước cho '%s': %s", self._item.path.name, exc)
            self.preview_failed.emit(self._item.id, str(exc))


class WatchFolderThread(QThread):
    """Vòng lặp chạy nền cho Watch Folder (quét mỗi 1.0s)."""

    watch_event = Signal(object)  # WatchEvent

    def __init__(self, processor: WatchFolderProcessor, interval_sec: float = 1.0) -> None:
        super().__init__()
        self._processor = processor
        self._interval = max(0.5, float(interval_sec))
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        logger.info("Bắt đầu theo dõi Watch Folder: %s", self._processor.watch_dir)
        while not self._stop_event.is_set():
            try:
                events = self._processor.poll_once()
                for ev in events:
                    self.watch_event.emit(ev)
            except Exception as exc:
                logger.exception("Lỗi không mong muốn trong vòng lặp Watch Folder: %s", exc)
            self._stop_event.wait(self._interval)
        logger.info("Đã dừng theo dõi Watch Folder: %s", self._processor.watch_dir)
