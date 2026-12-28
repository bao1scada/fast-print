# -*- coding: utf-8 -*-
"""Theo dõi thư mục (Watch Folder): chờ ghi ổn định, tự động in ngầm, chuyển Da_In/ & Loi/."""
from __future__ import annotations

import logging
import shutil
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastprint.batch_planner import build_batch_plan
from fastprint.converter import ConversionOptions, ConversionResult, DocumentConverter
from fastprint.models import DispatchMode, FileStatus, FileType, PrintSettings, QueueItem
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
    first_seen: float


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
    """Quét định kỳ Watch Folder, đợi hết cửa sổ ổn định rồi gom cả lô thành 1 lệnh in duy nhất."""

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

    def _move_to_error(self, fpath: Path, err_msg: str, tb_text: str) -> WatchEvent:
        dest: Path | None = None
        try:
            dest = safe_move_file(fpath, self.watch_dir / WATCH_ERROR_DIR)
            _write_error_sidecar(dest, err_msg, tb_text)
        except OSError as move_exc:
            logger.error("Không thể chuyển file lỗi '%s' sang %s/: %s", fpath.name, WATCH_ERROR_DIR, move_exc)
        self._tracked.pop(fpath, None)
        return WatchEvent(fpath, False, dest, f"Lỗi khi in '{fpath.name}': {err_msg}")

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
        has_unstable = False
        for fpath in found:
            try:
                st = fpath.stat()
            except OSError:
                continue
            prev = self._tracked.get(fpath)
            if prev is None or prev.size != st.st_size or prev.mtime_ns != st.st_mtime_ns:
                first_seen = prev.first_seen if prev is not None else now
                self._tracked[fpath] = _TrackedFile(
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    stable_since=now,
                    first_seen=first_seen,
                )
                has_unstable = True
                continue
            if (now - prev.stable_since) >= self.debounce_seconds and _is_readable(fpath):
                ready.append(fpath)
            else:
                has_unstable = True

        if not ready:
            return []

        # Quiet batch window: wait until all files in the drop stabilize so they merge into 1 print job.
        max_batch_wait = max(30.0, self.debounce_seconds * 6.0)
        if has_unstable:
            oldest_ready_wait = max(
                (now - self._tracked[p].first_seen) for p in ready if p in self._tracked
            )
            if oldest_ready_wait < max_batch_wait:
                return []

        ready.sort(key=lambda p: p.name.lower())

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
        converted_items: list[QueueItem] = []
        item_meta: dict[str, tuple[Path, ConversionResult]] = {}

        conv_opts = ConversionOptions(
            excel_auto_fit=settings.excel_auto_fit,
            excel_sheet_mode=settings.excel_sheet_mode,
            excel_fast_export=settings.excel_fast_export,
            image_paper_size=settings.paper_size,
            image_orientation=settings.orientation,
        )

        use_warm = bool(getattr(self._converter, "has_warm_pool", False))
        needs_office = any(detect_file_type(p) in (FileType.EXCEL, FileType.WORD) for p in ready)
        office_ctx = self._converter.create_office_session() if (needs_office and not use_warm) else None
        backend = self._backend_provider()

        try:
            session = office_ctx.__enter__() if office_ctx is not None else None
            if use_warm:
                typed_ready: list[tuple[int, Path, FileType | None]] = [
                    (idx, fpath, detect_file_type(fpath)) for idx, fpath in enumerate(ready)
                ]
                results_by_idx: dict[int, tuple[ConversionResult | None, Exception | None, str]] = {}
                xl_ready = [(idx, fp) for idx, fp, ft in typed_ready if ft == FileType.EXCEL]
                other_ready = [(idx, fp, ft) for idx, fp, ft in typed_ready if ft != FileType.EXCEL]

                def _convert_excel_item(idx_fp: tuple[int, Path]) -> tuple[int, ConversionResult | None, Exception | None, str]:
                    idx, fp = idx_fp
                    try:
                        logger.info("Watch Folder bắt đầu chuẩn bị: %s", fp.name)
                        return idx, self._converter.convert(fp, FileType.EXCEL, conv_opts, session=None), None, ""
                    except Exception as exc:
                        return idx, None, exc, traceback.format_exc()

                if xl_ready:
                    xl_workers = min(max(1, int(getattr(settings, "excel_workers", 3) or 3)), len(xl_ready))
                    with ThreadPoolExecutor(max_workers=xl_workers, thread_name_prefix="FastPrint-WatchXL") as xl_pool:
                        for idx, res, exc, tb_text in xl_pool.map(_convert_excel_item, xl_ready):
                            results_by_idx[idx] = (res, exc, tb_text)

                for idx, fp, ft in other_ready:
                    if ft is None:
                        continue
                    try:
                        logger.info("Watch Folder bắt đầu chuẩn bị: %s", fp.name)
                        res = self._converter.convert(fp, ft, conv_opts, session=None)
                        results_by_idx[idx] = (res, None, "")
                    except Exception as exc:
                        results_by_idx[idx] = (None, exc, traceback.format_exc())

                for idx, fpath, ftype in typed_ready:
                    if ftype is None:
                        self._tracked.pop(fpath, None)
                        events.append(WatchEvent(fpath, False, None, f"Định dạng không được hỗ trợ: {fpath.name}"))
                        continue
                    conv_res, conv_exc, tb_text = results_by_idx[idx]
                    if conv_exc is not None or conv_res is None:
                        logger.exception("Watch Folder LỖI chuyển đổi '%s': %s", fpath.name, conv_exc)
                        events.append(self._move_to_error(fpath, str(conv_exc), tb_text))
                        continue
                    item_id = f"watch-{idx}-{fpath.name}"
                    item = QueueItem(
                        id=item_id,
                        path=fpath,
                        file_type=ftype,
                        checked=True,
                        status=FileStatus.READY,
                        converted_pdf=conv_res.pdf_path,
                        source_page_count=conv_res.page_count,
                    )
                    converted_items.append(item)
                    item_meta[item_id] = (fpath, conv_res)
            else:
                for idx, fpath in enumerate(ready):
                    ftype = detect_file_type(fpath)
                    if ftype is None:
                        self._tracked.pop(fpath, None)
                        events.append(WatchEvent(fpath, False, None, f"Định dạng không được hỗ trợ: {fpath.name}"))
                        continue
                    try:
                        logger.info("Watch Folder bắt đầu chuẩn bị: %s", fpath.name)
                        conv_res = self._converter.convert(fpath, ftype, conv_opts, session=session)
                        item_id = f"watch-{idx}-{fpath.name}"
                        item = QueueItem(
                            id=item_id,
                            path=fpath,
                            file_type=ftype,
                            checked=True,
                            status=FileStatus.READY,
                            converted_pdf=conv_res.pdf_path,
                            source_page_count=conv_res.page_count,
                        )
                        converted_items.append(item)
                        item_meta[item_id] = (fpath, conv_res)
                    except Exception as exc:
                        tb_text = traceback.format_exc()
                        logger.exception("Watch Folder LỖI chuyển đổi '%s': %s", fpath.name, exc)
                        events.append(self._move_to_error(fpath, str(exc), tb_text))
        finally:
            if office_ctx is not None:
                office_ctx.__exit__(None, None, None)

        if not converted_items:
            return events

        # Always merge the entire Watch Folder batch into 1 atomic print job to prevent interleaving.
        watch_settings = replace(settings, dispatch_mode=DispatchMode.MERGED)
        try:
            with tempfile.TemporaryDirectory(prefix="fp_watch_") as tmp_dir:
                plan = build_batch_plan(converted_items, watch_settings, Path(tmp_dir))
                for sub_job in plan.sub_jobs:
                    try:
                        backend.print_subjob(sub_job, settings.printer_name)
                        for sid in sub_job.source_item_ids:
                            fpath, conv_res = item_meta[sid]
                            dest = safe_move_file(fpath, self.watch_dir / WATCH_DONE_DIR)
                            self._tracked.pop(fpath, None)
                            msg = (
                                f"Đã in gộp ({len(sub_job.source_item_ids)} file, "
                                f"{conv_res.page_count} tr.) và chuyển vào {WATCH_DONE_DIR}/{dest.name}"
                            )
                            logger.info("Watch Folder OK: %s -> %s", fpath.name, dest)
                            events.append(WatchEvent(fpath, True, dest, msg))
                    except Exception as exc:
                        tb_text = traceback.format_exc()
                        err_msg = str(exc)
                        logger.exception("Watch Folder LỖI khi in lô '%s': %s", sub_job.label, err_msg)
                        for sid in sub_job.source_item_ids:
                            fpath, _conv_res = item_meta[sid]
                            events.append(self._move_to_error(fpath, err_msg, tb_text))
        except Exception as exc:
            tb_text = traceback.format_exc()
            err_msg = str(exc)
            logger.exception("Watch Folder LỖI lập kế hoạch lô in: %s", err_msg)
            for item in converted_items:
                fpath, _conv_res = item_meta[item.id]
                if fpath.exists():
                    events.append(self._move_to_error(fpath, err_msg, tb_text))

        return events
