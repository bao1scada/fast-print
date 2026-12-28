# -*- coding: utf-8 -*-
"""Cầu nối RPC thread-safe giữa giao diện WebView2 và lõi xử lý FastPrint."""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastprint import __version__
from fastprint.batch_planner import build_batch_plan
from fastprint.converter import (
    ConversionOptions,
    DocumentConverter,
    PdfPasswordRequiredError,
    is_office_available,
)
from fastprint.logging_setup import export_diagnostic_bundle, get_recent_logs
from fastprint.models import (
    ColorMode,
    DispatchMode,
    DuplexMode,
    FileOverride,
    FileStatus,
    FileType,
    OrientationMode,
    PageRangeMode,
    PaperSize,
    PrintSettings,
    PrintSubJob,
    QueueItem,
    ScaleMode,
    SortMode,
    resolve_effective_config,
)
from fastprint.password_store import PasswordStore
from fastprint.paths import AppPaths, locate_user_guide
from fastprint.print_engine import print_subjob_manual_duplex, select_print_backend
from fastprint.printer_discovery import (
    PrinterInfo,
    get_default_printer_name,
    get_printer_capabilities,
    get_printer_health,
    list_printers,
    open_printer_properties,
    open_system_print_queue,
    print_test_page,
)
from fastprint.scanner import detect_file_type, filter_queue_items, scan_inputs, sort_queue_items
from fastprint.settings import atomic_write_text, load_settings, save_settings
from fastprint.sheet_preview import (
    clear_preview_cache,
    prefetch_pdf_sheet_preview,
    render_image_sheet_preview,
    render_pdf_sheet_preview,
)
from fastprint.watch_folder import WatchFolderProcessor

logger = logging.getLogger("fastprint.webui")


def _enum_val(val: Any) -> Any:
    return val.value if hasattr(val, "value") else val


def _parse_opt_enum(enum_cls: type, val: Any) -> Any:
    if val is None or val == "":
        return None
    try:
        return enum_cls(val)
    except Exception:
        return None


def _override_to_dict(ov: FileOverride) -> dict[str, Any]:
    return {
        "copies": ov.copies,
        "paper_size": _enum_val(ov.paper_size),
        "duplex": _enum_val(ov.duplex),
        "orientation": _enum_val(ov.orientation),
        "scale": _enum_val(ov.scale),
        "color": _enum_val(ov.color),
        "page_range_mode": _enum_val(ov.page_range_mode),
        "page_range_custom": ov.page_range_custom,
        "image_rotation": int(ov.image_rotation) % 360,
        "image_offset_x": float(ov.image_offset_x),
        "image_offset_y": float(ov.image_offset_y),
        "image_scale": float(ov.image_scale),
    }


def _apply_override_dict(ov: FileOverride, data: dict[str, Any]) -> None:
    if "copies" in data:
        v = data["copies"]
        ov.copies = None if v in (None, "") else max(1, min(99, int(v)))
    if "paper_size" in data:
        ov.paper_size = _parse_opt_enum(PaperSize, data["paper_size"])
    if "duplex" in data:
        ov.duplex = _parse_opt_enum(DuplexMode, data["duplex"])
    if "orientation" in data:
        ov.orientation = _parse_opt_enum(OrientationMode, data["orientation"])
    if "scale" in data:
        ov.scale = _parse_opt_enum(ScaleMode, data["scale"])
    if "color" in data:
        ov.color = _parse_opt_enum(ColorMode, data["color"])
    if "page_range_mode" in data:
        ov.page_range_mode = _parse_opt_enum(PageRangeMode, data["page_range_mode"])
    if "page_range_custom" in data:
        v = data["page_range_custom"]
        ov.page_range_custom = None if v in (None, "") else str(v)
    if "image_rotation" in data and data["image_rotation"] is not None:
        ov.image_rotation = int(data["image_rotation"]) % 360
    if "image_offset_x" in data and data["image_offset_x"] is not None:
        ov.image_offset_x = max(-0.85, min(0.85, float(data["image_offset_x"])))
    if "image_offset_y" in data and data["image_offset_y"] is not None:
        ov.image_offset_y = max(-0.85, min(0.85, float(data["image_offset_y"])))
    if "image_scale" in data and data["image_scale"] is not None:
        ov.image_scale = max(0.2, min(3.0, float(data["image_scale"])))


def _bounded_excel_page_to(mode: PageRangeMode, custom: str) -> int | None:
    """Trả về trang tối đa cần Excel xuất PDF nếu khoảng trang có giới hạn trên rõ ràng."""
    if mode == PageRangeMode.FIRST:
        return 1
    if mode != PageRangeMode.CUSTOM:
        return None
    raw = (custom or "").strip()
    if not raw:
        return None
    max_page = 0
    found = False
    for part in raw.split(","):
        tok = part.strip()
        if not tok:
            continue
        m_single = re.fullmatch(r"(\d+)", tok)
        if m_single:
            p = int(m_single.group(1))
            if p < 1:
                return None
            max_page = max(max_page, p)
            found = True
            continue
        m_range = re.fullmatch(r"(\d+)\s*-\s*(\d+)", tok)
        if m_range:
            p1, p2 = int(m_range.group(1)), int(m_range.group(2))
            if p1 < 1 or p2 < p1:
                return None
            max_page = max(max_page, p2)
            found = True
            continue
        return None
    return max_page if found and max_page >= 1 else None


def _is_pdf_already_ready(it: QueueItem) -> bool:
    """Kiểm tra file PDF đã được quét số trang hợp lệ sẵn để không phải đọc lại lúc bấm In."""
    if (
        it.file_type != FileType.PDF
        or it.password_required
        or it.converted_pdf is None
        or not it.source_page_count
        or it.source_page_count <= 0
    ):
        return False
    try:
        return it.path.is_file() and Path(it.converted_pdf).is_file()
    except OSError:
        return False


def _safe_rmtree(path: Path, retries: int = 5, delay_s: float = 0.2) -> None:
    for attempt in range(retries):
        if not path.exists():
            return
        try:
            shutil.rmtree(path)
            return
        except OSError:
            if attempt < retries - 1:
                time.sleep(delay_s * (attempt + 1))
    shutil.rmtree(path, ignore_errors=True)


def _open_path_with_shell(path: Path) -> bool:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(path)], shell=False)
        return True
    except Exception as exc:
        logger.warning("Không mở được '%s': %s", path, exc)
        return False


class FastPrintApi:
    """Toàn bộ API được phơi ra cho JS qua window.pywebview.api.*."""

    def __init__(
        self,
        paths: AppPaths,
        emitter: Callable[[str, Any], None] | None = None,
        window_getter: Callable[[], Any] | None = None,
        defer_startup_probe: bool = True,
        enable_bg_preconvert: bool = True,
        preconvert_debounce_s: float = 0.2,
    ) -> None:
        self._lock = threading.RLock()
        self.paths = paths
        self._emitter = emitter or (lambda name, payload: None)
        self._window_getter = window_getter or (lambda: None)

        self.settings: PrintSettings = load_settings(paths.settings_file)
        self.converter = DocumentConverter(paths.cache_dir, excel_workers=self.settings.excel_workers)
        self.password_store = PasswordStore()
        # Default True so the UI does not flash an "Office missing" banner before the background check completes.
        self.office_available: bool = True

        self._printers: list[PrinterInfo] = []
        self._items: list[QueueItem] = []
        self._search_text: str = ""
        self._filter_type: str = ""

        # Background PDF metadata probe executor
        self._probe_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="FastPrint-Probe")
        self._probe_generation: int = 0
        self._shutdown = False
        self._init_done = threading.Event()

        # Background eager pre-conversion (throttled, low-priority, 3 bounded lanes)
        self._enable_bg_preconvert = bool(enable_bg_preconvert)
        self._preconvert_debounce_s = max(0.0, float(preconvert_debounce_s))
        pre_workers = max(2, min(6, os.cpu_count() or 4))
        self._preconvert_executor = ThreadPoolExecutor(max_workers=pre_workers, thread_name_prefix="FastPrint-PreImg")
        self._preconvert_generation: int = 0
        self._preconvert_timer: threading.Timer | None = None
        self._preconvert_pause = threading.Event()
        self._preconverting_count: int = 0
        self._preconvert_failed_ids: set[str] = set()
        self._preconvert_last_emit: float = 0.0
        self._bg_lanes_lock = threading.Lock()
        self._bg_active_threads: list[threading.Thread] = []

        # Print job state
        self._printing = False
        self._pause_event = threading.Event()
        self._cancel_event = threading.Event()
        self._office_lock = threading.Lock()
        self._active_office_sessions: set[Any] = set()

        # Interactive modal synchronization (Manual Duplex & Confirm)
        self._duplex_event = threading.Event()
        self._duplex_result = False
        self._confirm_lock = threading.Lock()
        self._confirm_waiters: dict[str, tuple[threading.Event, list[bool]]] = {}

        # Watch folder thread
        self._watch_thread: threading.Thread | None = None
        self._watch_stop = threading.Event()
        self._watch_active = False

        # Initial printer & Office probe (deferred by default for instant window open)
        if defer_startup_probe:
            threading.Thread(
                target=self._run_startup_probe,
                daemon=True,
                name="FastPrint-InitProbe",
            ).start()
        else:
            self._run_startup_probe()

    def _run_startup_probe(self) -> None:
        try:
            self.converter.prune_stale_temp_dirs()
            self.converter.prune_cache()
            self.refresh_printers()
            with self._lock:
                need_default = bool(not self.settings.printer_name and self._printers)
            default_name = get_default_printer_name() if need_default else ""
            office_ok = is_office_available()
            with self._lock:
                if not self.settings.printer_name and self._printers:
                    self.settings.printer_name = default_name or self._printers[0].name
                self.office_available = office_ok
        except Exception as exc:
            logger.warning("Khởi tạo nền (máy in / Office) lỗi: %s", exc)
        finally:
            self._init_done.set()
        if not self._shutdown:
            self._emit_state()

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown = True
            self._probe_generation += 1
            self._preconvert_generation += 1
            self._preconvert_pause.set()
            timer = self._preconvert_timer
            self._preconvert_timer = None
        if timer is not None:
            timer.cancel()
        with self._office_lock:
            sessions = list(self._active_office_sessions)
        for sess in sessions:
            if hasattr(sess, "abort"):
                try:
                    sess.abort()
                except Exception:
                    pass
        try:
            self._probe_executor.shutdown(wait=False, cancel_futures=True)
        except Exception as exc:
            logger.debug("Lỗi tắt bộ kiểm tra PDF nền: %s", exc)
        try:
            self._preconvert_executor.shutdown(wait=False, cancel_futures=True)
        except Exception as exc:
            logger.debug("Lỗi tắt bộ chuyển sẵn nền: %s", exc)
        try:
            self.converter.shutdown_warm_pool()
        except Exception as exc:
            logger.debug("Lỗi tắt phiên Office giữ ấm: %s", exc)
        try:
            self.converter.cleanup_session_unlocks()
        except Exception as exc:
            logger.debug("Lỗi xóa PDF giải mã tạm: %s", exc)
        try:
            clear_preview_cache()
        except Exception as exc:
            logger.debug("Lỗi giải phóng cache xem trước: %s", exc)

    # ---------- Internal Helpers ----------

    def _emit(self, name: str, payload: Any) -> None:
        try:
            self._emitter(name, payload)
        except Exception as exc:
            logger.debug("Emit '%s' thất bại: %s", name, exc)

    def _get_window(self) -> Any:
        return self._window_getter()

    def _conv_options_for_item(
        self,
        item: QueueItem,
        for_print: bool = False,
        settings_obj: PrintSettings | None = None,
    ) -> ConversionOptions:
        cfg = settings_obj if settings_obj is not None else self.settings
        eff = resolve_effective_config(cfg, item.override)
        xl_from: int | None = None
        xl_to: int | None = None
        if for_print and item.file_type == FileType.EXCEL:
            max_p = _bounded_excel_page_to(eff.page_range_mode, eff.page_range_custom)
            if max_p is not None:
                xl_from = 1
                xl_to = max_p
        return ConversionOptions(
            excel_auto_fit=cfg.excel_auto_fit,
            excel_sheet_mode=cfg.excel_sheet_mode,
            excel_fast_export=cfg.excel_fast_export,
            excel_page_from=xl_from,
            excel_page_to=xl_to,
            image_paper_size=eff.hardware.paper_size,
            image_orientation=eff.hardware.orientation,
            image_rotation=item.override.image_rotation,
            image_offset_x=item.override.image_offset_x,
            image_offset_y=item.override.image_offset_y,
            image_scale=item.override.image_scale,
        )

    def _is_item_cache_ready(
        self,
        it: QueueItem,
        settings_obj: PrintSettings,
        for_print: bool = False,
    ) -> bool:
        if it.file_type == FileType.PDF:
            return _is_pdf_already_ready(it)
        if it.converted_pdf is None or not it.source_page_count or it.source_page_count <= 0:
            return False
        try:
            opts = self._conv_options_for_item(it, for_print=for_print, settings_obj=settings_obj)
            expected = self.converter._compute_cache_path(it.path, it.file_type, opts)
            cur_pdf = Path(it.converted_pdf)
            return cur_pdf == expected and expected.is_file() and expected.stat().st_size > 0
        except Exception:
            return False

    def _serialize_item(self, item: QueueItem) -> dict[str, Any]:
        eff = resolve_effective_config(self.settings, item.override)
        return {
            "id": item.id,
            "name": item.path.name,
            "path": str(item.path),
            "folder": str(item.path.parent),
            "file_type": item.file_type.value,
            "checked": item.checked,
            "status": item.status.value,
            "error_message": item.error_message,
            "source_page_count": item.source_page_count,
            "password_required": item.password_required,
            "effective_copies": eff.copies,
            "has_override": item.override.has_overrides(),
            "override_summary": item.override.summary_text(),
            "override": _override_to_dict(item.override),
        }

    def _compute_totals_locked(self) -> tuple[int, int, int]:
        known_pages = 0
        locked_count = 0
        estimated_subjobs = 0
        prev_hw: Any = None
        is_merged = self.settings.dispatch_mode == DispatchMode.MERGED
        for it in self._items:
            if it.checked:
                eff = resolve_effective_config(self.settings, it.override)
                if it.source_page_count and it.source_page_count > 0:
                    known_pages += it.source_page_count * eff.copies
                if is_merged:
                    if prev_hw is None or eff.hardware != prev_hw:
                        estimated_subjobs += 1
                        prev_hw = eff.hardware
                else:
                    estimated_subjobs += 1
            if it.password_required:
                locked_count += 1
        return known_pages, locked_count, estimated_subjobs

    def _build_state(self) -> dict[str, Any]:
        with self._lock:
            ft = _parse_opt_enum(FileType, self._filter_type) if self._filter_type else None
            visible = filter_queue_items(self._items, self._search_text, ft)
            checked_items = [it for it in self._items if it.checked]
            known_pages, locked_count, estimated_subjobs = self._compute_totals_locked()
            return {
                "version": __version__,
                "settings": self.settings.to_dict(),
                "printers": [
                    {
                        "name": p.name,
                        "is_default": p.is_default,
                        "port": p.port,
                        "driver": p.driver,
                        "status": p.status,
                        "status_text": p.status_text,
                        "jobs_count": getattr(p, "jobs_count", 0),
                    }
                    for p in self._printers
                ],
                "items": [self._serialize_item(it) for it in visible],
                "total_items": len(self._items),
                "checked_count": len(checked_items),
                "known_pages": known_pages,
                "locked_count": locked_count,
                "estimated_subjobs": estimated_subjobs,
                "preconverting_count": self._preconverting_count,
                "office_available": self.office_available,
                "watch_active": self._watch_active,
                "printing": self._printing,
                "paused": self._pause_event.is_set(),
            }

    def _find_item(self, item_id: str) -> QueueItem | None:
        for it in self._items:
            if it.id == item_id:
                return it
        return None

    def _emit_state(self) -> dict[str, Any]:
        st = self._build_state()
        self._emit("state", st)
        return st

    def _ask_confirm(self, title: str, message: str, ok_label: str = "Đồng ý") -> bool:
        cid = uuid.uuid4().hex
        ev = threading.Event()
        holder = [False]
        with self._confirm_lock:
            self._confirm_waiters[cid] = (ev, holder)
        self._emit("confirmPrompt", {"id": cid, "title": title, "message": message, "ok_label": ok_label})
        ev.wait(timeout=300)
        with self._confirm_lock:
            self._confirm_waiters.pop(cid, None)
        return holder[0]

    # ---------- State & Printers ----------

    def get_state(self, search_text: str = "", filter_type: str = "") -> dict[str, Any]:
        with self._lock:
            self._search_text = str(search_text or "")
            self._filter_type = str(filter_type or "")
            return self._build_state()

    def get_recent_logs(self) -> list[str]:
        return get_recent_logs()

    def refresh_printers(self) -> list[dict[str, Any]]:
        printers = list_printers()
        with self._lock:
            self._printers = printers
            return [
                {
                    "name": p.name,
                    "is_default": p.is_default,
                    "port": p.port,
                    "driver": p.driver,
                    "status": p.status,
                    "status_text": p.status_text,
                    "jobs_count": getattr(p, "jobs_count", 0),
                }
                for p in printers
            ]

    def get_printer_capabilities(self, printer_name: str = "") -> dict[str, Any]:
        target = printer_name or self.settings.printer_name
        caps = get_printer_capabilities(target)
        return {"bins": list(caps.bins), "papers": list(caps.papers)}

    def open_printer_properties(self, printer_name: str = "") -> bool:
        target = printer_name or self.settings.printer_name
        return open_printer_properties(target)

    def open_system_print_queue(self, printer_name: str = "") -> bool:
        target = printer_name or self.settings.printer_name
        return open_system_print_queue(target)

    def print_test_page(self, printer_name: str = "") -> bool:
        target = printer_name or self.settings.printer_name
        return print_test_page(target)

    # ---------- Queue Operations ----------

    def _probe_pdfs_async(self, pdf_targets: list[tuple[str, Path]], generation: int) -> None:
        flush_window_s = 0.150
        batch_limit = 10

        def _probe_one(fpath: Path) -> tuple[Path | None, int | None, bool, FileStatus | None, str]:
            try:
                pdf_path, pages = self.converter.convert_pdf_check(
                    fpath,
                    password_candidates=self.password_store.get_candidates(fpath),
                )
                return pdf_path, pages, False, None, ""
            except PdfPasswordRequiredError:
                return None, None, True, None, "File PDF được bảo vệ bằng mật khẩu."
            except Exception as exc:
                return None, None, False, FileStatus.ERROR, str(exc)

        future_to_id: dict[Future[tuple[Path | None, int | None, bool, FileStatus | None, str]], str] = {}
        with self._lock:
            if self._shutdown or generation != self._probe_generation:
                return
        for item_id, fpath in pdf_targets:
            with self._lock:
                if self._shutdown or generation != self._probe_generation:
                    for fut in future_to_id:
                        fut.cancel()
                    return
            try:
                fut = self._probe_executor.submit(_probe_one, fpath)
                future_to_id[fut] = item_id
            except RuntimeError:
                # Executor was shut down concurrently
                return

        pending: set[Future[tuple[Path | None, int | None, bool, FileStatus | None, str]]] = set(future_to_id.keys())
        batch_ids: list[str] = []
        batch_start: float | None = None

        def _flush_batch() -> None:
            nonlocal batch_ids, batch_start
            if not batch_ids:
                return
            with self._lock:
                if self._shutdown or generation != self._probe_generation:
                    batch_ids = []
                    batch_start = None
                    return
                # Read live fields at flush time so a concurrent print/unlock/remove never regresses.
                patched_items: list[dict[str, Any]] = []
                for iid in batch_ids:
                    live = self._find_item(iid)
                    if live is None:
                        continue
                    patched_items.append({
                        "id": live.id,
                        "source_page_count": live.source_page_count,
                        "password_required": live.password_required,
                        "status": live.status.value,
                        "error_message": live.error_message,
                    })
                known_pages, locked_count, _est_jobs = self._compute_totals_locked()
            batch_ids = []
            batch_start = None
            if patched_items:
                self._emit(
                    "itemsPatched",
                    {
                        "items": patched_items,
                        "known_pages": known_pages,
                        "locked_count": locked_count,
                    },
                )

        while pending:
            with self._lock:
                if self._shutdown or generation != self._probe_generation:
                    for fut in pending:
                        fut.cancel()
                    return
            if batch_start is not None:
                timeout = max(0.0, flush_window_s - (time.monotonic() - batch_start))
            else:
                timeout = 0.2
            done, pending = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
            for fut in done:
                item_id = future_to_id[fut]
                if fut.cancelled():
                    continue
                try:
                    pdf_path, pages, pwd_required, err_status, err_msg = fut.result()
                except Exception as exc:
                    pdf_path, pages, pwd_required, err_status, err_msg = None, None, False, FileStatus.ERROR, str(exc)
                with self._lock:
                    if self._shutdown or generation != self._probe_generation:
                        for rem in pending:
                            rem.cancel()
                        return
                    live = self._find_item(item_id)
                    if live is not None and live.converted_pdf is None and live.status == FileStatus.PENDING:
                        if pdf_path is not None:
                            live.converted_pdf = pdf_path
                            live.source_page_count = pages
                            live.password_required = False
                            live.error_message = ""
                        elif pwd_required:
                            live.password_required = True
                            live.error_message = err_msg
                        elif err_status == FileStatus.ERROR:
                            live.status = FileStatus.ERROR
                            live.error_message = err_msg
                        batch_ids.append(live.id)
                        if batch_start is None:
                            batch_start = time.monotonic()

            if batch_ids and (
                len(batch_ids) >= batch_limit
                or not pending
                or (batch_start is not None and (time.monotonic() - batch_start) >= flush_window_s)
            ):
                _flush_batch()

    def _cancel_bg_preconvert(self) -> None:
        with self._lock:
            self._preconvert_generation += 1
            timer = self._preconvert_timer
            self._preconvert_timer = None
        if timer is not None:
            timer.cancel()

    def _emit_status_patch(self, item_ids: list[str] | None = None, force: bool = False) -> None:
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._preconvert_last_emit) < 0.12:
                return
            self._preconvert_last_emit = now
            patched: list[dict[str, Any]] = []
            for iid in (item_ids or []):
                live = self._find_item(iid)
                if live is None:
                    continue
                patched.append({
                    "id": live.id,
                    "source_page_count": live.source_page_count,
                    "password_required": live.password_required,
                    "status": live.status.value,
                    "error_message": live.error_message,
                })
            known_pages, locked_count, estimated_subjobs = self._compute_totals_locked()
            payload = {
                "items": patched,
                "known_pages": known_pages,
                "locked_count": locked_count,
                "estimated_subjobs": estimated_subjobs,
                "preconverting_count": self._preconverting_count,
            }
        if not self._shutdown:
            self._emit("statusPatched", payload)

    def _maybe_emit_preconvert_state(self, force: bool = False) -> None:
        self._emit_status_patch(force=force)

    def _schedule_bg_preconvert(self) -> None:
        if not self._enable_bg_preconvert:
            return
        with self._lock:
            if self._shutdown or self._printing or self._preconvert_pause.is_set():
                return
            has_candidate = any(
                it.checked
                and it.file_type in (FileType.IMAGE, FileType.EXCEL, FileType.WORD)
                and it.status == FileStatus.PENDING
                and it.id not in self._preconvert_failed_ids
                for it in self._items
            )
            if not has_candidate:
                return
            self._preconvert_generation += 1
            gen = self._preconvert_generation
            if self._preconvert_timer is not None:
                self._preconvert_timer.cancel()
            timer = threading.Timer(self._preconvert_debounce_s, self._start_bg_preconvert_run, args=(gen,))
            timer.daemon = True
            self._preconvert_timer = timer
            timer.start()

    def _register_office_session(self, session: Any) -> None:
        with self._office_lock:
            self._active_office_sessions.add(session)

    def _unregister_office_session(self, session: Any) -> None:
        with self._office_lock:
            self._active_office_sessions.discard(session)

    def _call_convert(
        self,
        fpath: Path,
        ftype: FileType,
        opts: ConversionOptions,
        *,
        session: Any = None,
        password_candidates: list[str] | None = None,
        priority: int = 0,
    ) -> Any:
        try:
            return self.converter.convert(
                fpath,
                ftype,
                opts,
                session=session,
                password_candidates=password_candidates,
                priority=priority,
            )
        except TypeError as type_exc:
            if "priority" not in str(type_exc):
                raise
            return self.converter.convert(
                fpath,
                ftype,
                opts,
                session=session,
                password_candidates=password_candidates,
            )

    def _bg_convert_one(
        self,
        item_id: str,
        generation: int,
        session: Any = None,
    ) -> None:
        with self._lock:
            if (
                self._shutdown
                or self._printing
                or self._preconvert_pause.is_set()
                or generation != self._preconvert_generation
            ):
                return
            live = self._find_item(item_id)
            if (
                live is None
                or not live.checked
                or live.status != FileStatus.PENDING
                or live.id in self._preconvert_failed_ids
            ):
                return
            settings_snap = PrintSettings.from_dict(self.settings.to_dict())
            if self._is_item_cache_ready(live, settings_snap, for_print=False):
                live.status = FileStatus.READY
                return
            opts = self._conv_options_for_item(live, for_print=False, settings_obj=settings_snap)
            fpath = live.path
            ftype = live.file_type
            pwds = self.password_store.get_candidates(fpath)
            live.status = FileStatus.CONVERTING
            self._preconverting_count += 1
        self._maybe_emit_preconvert_state()

        conv_res = None
        conv_err: Exception | None = None
        try:
            conv_res = self._call_convert(
                fpath,
                ftype,
                opts,
                session=session,
                password_candidates=pwds,
                priority=10,
            )
        except Exception as exc:
            conv_err = exc
            logger.debug("Chuyển sẵn ngầm bỏ qua '%s': %s", fpath.name, exc)

        with self._lock:
            self._preconverting_count = max(0, self._preconverting_count - 1)
            live = self._find_item(item_id)
            if live is not None and live.status == FileStatus.CONVERTING:
                if conv_res is not None:
                    try:
                        cur_opts = self._conv_options_for_item(live, for_print=False)
                    except Exception:
                        cur_opts = opts
                    if cur_opts == opts and generation == self._preconvert_generation:
                        live.converted_pdf = conv_res.pdf_path
                        live.source_page_count = conv_res.page_count
                        live.password_required = False
                        live.status = FileStatus.READY
                        live.error_message = ""
                    else:
                        live.status = FileStatus.PENDING
                else:
                    if conv_err is not None:
                        self._preconvert_failed_ids.add(live.id)
                    live.status = FileStatus.PENDING
        self._emit_status_patch([item_id], force=(self._preconverting_count == 0))

    def _start_bg_preconvert_run(self, generation: int) -> None:
        with self._lock:
            if (
                self._shutdown
                or self._printing
                or self._preconvert_pause.is_set()
                or generation != self._preconvert_generation
            ):
                return
            img_ids: list[str] = []
            xl_ids: list[str] = []
            wd_ids: list[str] = []
            for it in self._items:
                if not it.checked or it.status != FileStatus.PENDING or it.id in self._preconvert_failed_ids:
                    continue
                if it.file_type == FileType.IMAGE:
                    img_ids.append(it.id)
                elif it.file_type == FileType.EXCEL:
                    xl_ids.append(it.id)
                elif it.file_type == FileType.WORD:
                    wd_ids.append(it.id)

        if not (img_ids or xl_ids or wd_ids):
            return

        def _should_stop() -> bool:
            with self._lock:
                return (
                    self._shutdown
                    or self._printing
                    or self._preconvert_pause.is_set()
                    or generation != self._preconvert_generation
                )

        def _run_office_lane(ids: list[str], lane_name: str) -> None:
            if not ids or _should_stop():
                return
            if getattr(self.converter, "has_warm_pool", False):
                if lane_name == "Excel":
                    with self._lock:
                        xl_workers = min(max(1, int(self.settings.excel_workers)), len(ids))
                    with ThreadPoolExecutor(max_workers=xl_workers, thread_name_prefix="FastPrint-PreXL") as xl_pool:
                        futs = []
                        for iid in ids:
                            if _should_stop():
                                break
                            futs.append(xl_pool.submit(self._bg_convert_one, iid, generation, None))
                        for fut in futs:
                            try:
                                fut.result()
                            except Exception as exc:
                                logger.debug("Luồng chuyển sẵn %s dừng sớm: %s", lane_name, exc)
                else:
                    for iid in ids:
                        if _should_stop():
                            break
                        self._bg_convert_one(iid, generation, session=None)
                return

            office_ctx = self.converter.create_office_session(low_priority=True)
            session = None
            try:
                session = office_ctx.__enter__()
                self._register_office_session(session)
                for iid in ids:
                    if _should_stop():
                        break
                    self._bg_convert_one(iid, generation, session=session)
            except Exception as exc:
                logger.debug("Luồng chuyển sẵn %s dừng sớm: %s", lane_name, exc)
            finally:
                if session is not None:
                    self._unregister_office_session(session)
                try:
                    office_ctx.__exit__(None, None, None)
                except Exception:
                    pass

        def _run_img_lane() -> None:
            futs = []
            for iid in img_ids:
                if _should_stop():
                    break
                try:
                    futs.append(self._preconvert_executor.submit(self._bg_convert_one, iid, generation, None))
                except RuntimeError:
                    break
            for fut in futs:
                try:
                    fut.result()
                except Exception:
                    pass

        threads: list[threading.Thread] = []
        if img_ids:
            threads.append(threading.Thread(target=_run_img_lane, daemon=True, name="FastPrint-PreImgCoord"))
        if xl_ids:
            threads.append(threading.Thread(target=_run_office_lane, args=(xl_ids, "Excel"), daemon=True, name="FastPrint-PreExcel"))
        if wd_ids:
            threads.append(threading.Thread(target=_run_office_lane, args=(wd_ids, "Word"), daemon=True, name="FastPrint-PreWord"))

        with self._bg_lanes_lock:
            self._bg_active_threads = [t for t in self._bg_active_threads if t.is_alive()] + threads
        for t in threads:
            t.start()

    def add_paths(self, raw_paths: list[str], recursive: bool = True) -> dict[str, Any]:
        if not raw_paths:
            return self._build_state()
        pdf_targets: list[tuple[str, Path]] = []
        generation = 0
        should_probe = False
        should_preconvert = False
        self._emit("scanProgress", {"active": True, "text": "Đang quét danh sách file..."})
        try:
            with self._lock:
                existing = {it.path for it in self._items}
            found = scan_inputs(
                [Path(p) for p in raw_paths if p],
                recursive=recursive,
                existing_paths=existing,
            )
            new_items: list[QueueItem] = []
            for fpath in found:
                ftype = detect_file_type(fpath)
                if ftype is None:
                    continue
                item = QueueItem(
                    id=uuid.uuid4().hex[:12],
                    path=fpath,
                    file_type=ftype,
                )
                new_items.append(item)
                if ftype == FileType.PDF:
                    pdf_targets.append((item.id, fpath))
                elif ftype in (FileType.IMAGE, FileType.EXCEL, FileType.WORD):
                    should_preconvert = True

            with self._lock:
                self._items.extend(new_items)
                if self.settings.sort_mode != SortMode.MANUAL:
                    self._items = sort_queue_items(self._items, self.settings.sort_mode)
                if found:
                    self.settings.last_browse_dir = str(found[0].parent)
                    save_settings(self.settings, self.paths.settings_file)
                generation = self._probe_generation
                should_probe = bool(pdf_targets and not self._shutdown)
            logger.info("Đã thêm %d file vào hàng đợi.", len(new_items))
        finally:
            self._emit("scanProgress", {"active": False})
        state = self._emit_state()
        if should_probe:
            threading.Thread(
                target=self._probe_pdfs_async,
                args=(pdf_targets, generation),
                daemon=True,
                name="FastPrint-ProbeBatch",
            ).start()
        if should_preconvert:
            self._schedule_bg_preconvert()
        return state

    def pick_files(self) -> dict[str, Any]:
        win = self._get_window()
        if win is None:
            return self._build_state()
        import webview

        start_dir = self.settings.last_browse_dir if self.settings.last_browse_dir and Path(self.settings.last_browse_dir).is_dir() else ""
        res = win.create_file_dialog(
            webview.OPEN_DIALOG,
            directory=start_dir,
            allow_multiple=True,
            file_types=(
                "Tài liệu hỗ trợ (*.pdf;*.xlsx;*.xls;*.docx;*.doc;*.jpg;*.jpeg;*.png;*.tif;*.tiff;*.bmp)",
                "Tất cả tệp (*.*)",
            ),
        )
        if not res:
            return self._build_state()
        return self.add_paths(list(res), recursive=False)

    def pick_folder(self) -> dict[str, Any]:
        win = self._get_window()
        if win is None:
            return self._build_state()
        import webview

        start_dir = self.settings.last_browse_dir if self.settings.last_browse_dir and Path(self.settings.last_browse_dir).is_dir() else ""
        res = win.create_file_dialog(webview.FOLDER_DIALOG, directory=start_dir)
        if not res:
            return self._build_state()
        return self.add_paths(list(res), recursive=True)

    def set_item_checked(self, item_id: str, checked: bool) -> dict[str, Any]:
        with self._lock:
            it = self._find_item(item_id)
            if it:
                it.checked = bool(checked)
        return self._build_state()

    def set_all_checked(self, checked: bool) -> dict[str, Any]:
        with self._lock:
            for it in self._items:
                it.checked = bool(checked)
        return self._build_state()

    def select_only_items(self, item_ids: list[str]) -> dict[str, Any]:
        target = set(item_ids or [])
        with self._lock:
            for it in self._items:
                it.checked = it.id in target
                if it.id in target and it.status == FileStatus.ERROR:
                    it.status = FileStatus.PENDING
                    it.error_message = ""
        return self._build_state()

    def set_sort_mode(self, mode: str) -> dict[str, Any]:
        with self._lock:
            try:
                sm = SortMode(mode)
            except Exception:
                sm = SortMode.NATURAL_NAME
            self.settings.sort_mode = sm
            self._items = sort_queue_items(self._items, sm)
            save_settings(self.settings, self.paths.settings_file)
        return self._build_state()

    def reorder_item(self, src_id: str, target_id: str, above: bool = True) -> dict[str, Any]:
        with self._lock:
            src_idx = next((i for i, x in enumerate(self._items) if x.id == src_id), -1)
            tgt_idx = next((i for i, x in enumerate(self._items) if x.id == target_id), -1)
            if src_idx < 0 or tgt_idx < 0 or src_idx == tgt_idx:
                return self._build_state()
            item = self._items.pop(src_idx)
            tgt_idx = next((i for i, x in enumerate(self._items) if x.id == target_id), len(self._items))
            insert_at = tgt_idx if above else tgt_idx + 1
            self._items.insert(insert_at, item)
            self.settings.sort_mode = SortMode.MANUAL
            save_settings(self.settings, self.paths.settings_file)
        return self._build_state()

    def move_item(self, item_id: str, delta: int) -> dict[str, Any]:
        with self._lock:
            idx = next((i for i, x in enumerate(self._items) if x.id == item_id), -1)
            if idx < 0:
                return self._build_state()
            new_idx = max(0, min(len(self._items) - 1, idx + int(delta)))
            item = self._items.pop(idx)
            self._items.insert(new_idx, item)
            self.settings.sort_mode = SortMode.MANUAL
        return self._build_state()

    def remove_item(self, item_id: str) -> dict[str, Any]:
        with self._lock:
            self._items = [it for it in self._items if it.id != item_id]
        return self._build_state()

    def remove_done_items(self) -> dict[str, Any]:
        with self._lock:
            self._items = [it for it in self._items if it.status != FileStatus.DONE]
        return self._build_state()

    def reset_item_status(self, item_id: str) -> dict[str, Any]:
        with self._lock:
            it = self._find_item(item_id)
            if it:
                it.status = FileStatus.PENDING
                it.error_message = ""
        return self._build_state()

    def clear_queue(self) -> dict[str, Any]:
        with self._lock:
            self._probe_generation += 1
            self._preconvert_generation += 1
            self._preconvert_failed_ids.clear()
            timer = self._preconvert_timer
            self._preconvert_timer = None
            self._items.clear()
        if timer is not None:
            timer.cancel()
        try:
            clear_preview_cache()
        except Exception:
            pass
        return self._build_state()

    def update_item_override(self, item_id: str, override_data: dict[str, Any]) -> dict[str, Any]:
        requeue = False
        with self._lock:
            it = self._find_item(item_id)
            if it and isinstance(override_data, dict):
                old_opts = self._conv_options_for_item(it)
                _apply_override_dict(it.override, override_data)
                if it.file_type == FileType.IMAGE and self._conv_options_for_item(it) != old_opts:
                    it.converted_pdf = None
                    if it.status != FileStatus.DONE:
                        it.status = FileStatus.PENDING
                    self._preconvert_failed_ids.discard(it.id)
                    requeue = True
        if requeue:
            self._schedule_bg_preconvert()
        return self._build_state()

    def reset_item_override(self, item_id: str) -> dict[str, Any]:
        requeue = False
        with self._lock:
            it = self._find_item(item_id)
            if it:
                it.override.reset()
                if it.file_type == FileType.IMAGE:
                    it.converted_pdf = None
                    if it.status != FileStatus.DONE:
                        it.status = FileStatus.PENDING
                    self._preconvert_failed_ids.discard(it.id)
                    requeue = True
        if requeue:
            self._schedule_bg_preconvert()
        return self._build_state()

    def update_image_placement(self, item_id: str, placement: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            it = self._find_item(item_id)
            if it and it.file_type == FileType.IMAGE and isinstance(placement, dict):
                if "rotation" in placement:
                    it.override.image_rotation = int(placement["rotation"]) % 360
                if "offset_x" in placement:
                    it.override.image_offset_x = max(-0.85, min(0.85, float(placement["offset_x"])))
                if "offset_y" in placement:
                    it.override.image_offset_y = max(-0.85, min(0.85, float(placement["offset_y"])))
                if "scale" in placement:
                    it.override.image_scale = max(0.2, min(3.0, float(placement["scale"])))
                it.converted_pdf = None
        return self._build_state()

    def open_item_file(self, item_id: str) -> bool:
        with self._lock:
            it = self._find_item(item_id)
        return _open_path_with_shell(it.path) if it else False

    def reveal_item_file(self, item_id: str) -> bool:
        with self._lock:
            it = self._find_item(item_id)
        if not it:
            return False
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", f"/select,{it.path}"], shell=False)
            return True
        return _open_path_with_shell(it.path.parent)

    # ---------- Queue Save / Load (.fpqueue.json, NEVER stores passwords) ----------

    def save_queue_to_file(self, path: Path) -> Path:
        with self._lock:
            payload = {
                "version": 1,
                "saved_at": datetime.now().isoformat(),
                "items": [
                    {
                        "path": str(it.path),
                        "checked": it.checked,
                        "override": _override_to_dict(it.override),
                    }
                    for it in self._items
                ],
            }
        target = Path(path)
        atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("Đã lưu hàng đợi (%d file) vào %s", len(payload["items"]), target)
        return target

    def load_queue_from_file(self, path: Path) -> dict[str, Any]:
        target = Path(path)
        raw = json.loads(target.read_text(encoding="utf-8"))
        entries = raw.get("items", []) if isinstance(raw, dict) else []
        new_items: list[QueueItem] = []
        pdf_targets: list[tuple[str, Path]] = []
        should_preconvert = False
        for ent in entries:
            if not isinstance(ent, dict) or not ent.get("path"):
                continue
            fpath = Path(str(ent["path"]))
            ftype = detect_file_type(fpath)
            if not fpath.is_file() or ftype is None:
                continue
            ov = FileOverride()
            if isinstance(ent.get("override"), dict):
                _apply_override_dict(ov, ent["override"])
            it = QueueItem(
                id=uuid.uuid4().hex[:12],
                path=fpath.resolve(),
                file_type=ftype,
                checked=bool(ent.get("checked", True)),
                override=ov,
            )
            new_items.append(it)
            if ftype == FileType.PDF:
                pdf_targets.append((it.id, it.path))
            elif ftype in (FileType.IMAGE, FileType.EXCEL, FileType.WORD):
                should_preconvert = True
        with self._lock:
            self._probe_generation += 1
            generation = self._probe_generation
            self._preconvert_failed_ids.clear()
            self._items = new_items
            should_probe = bool(pdf_targets and not self._shutdown)
        state = self._emit_state()
        if should_probe:
            threading.Thread(
                target=self._probe_pdfs_async,
                args=(pdf_targets, generation),
                daemon=True,
                name="FastPrint-ProbeLoad",
            ).start()
        if should_preconvert:
            self._schedule_bg_preconvert()
        return state

    def save_queue_dialog(self) -> bool:
        win = self._get_window()
        if win is None:
            return False
        import webview

        res = win.create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename="hang_doi_in.fpqueue.json",
            file_types=("Danh sách FastPrint (*.fpqueue.json)", "JSON (*.json)"),
        )
        if not res:
            return False
        out = res[0] if isinstance(res, (list, tuple)) else res
        self.save_queue_to_file(Path(out))
        return True

    def load_queue_dialog(self) -> dict[str, Any]:
        win = self._get_window()
        if win is None:
            return self._build_state()
        import webview

        res = win.create_file_dialog(
            webview.OPEN_DIALOG,
            file_types=("Danh sách FastPrint (*.fpqueue.json;*.json)", "Tất cả (*.*)"),
        )
        if not res:
            return self._build_state()
        return self.load_queue_from_file(Path(res[0]))

    # ---------- Password Store (RAM Only) ----------

    def submit_pdf_password(self, password: str, apply_all: bool = True) -> dict[str, Any]:
        unlocked = 0
        with self._lock:
            locked = [it for it in self._items if it.password_required]
        for it in locked:
            try:
                pdf_path, pages = self.converter.convert_pdf_check(it.path, password=password)
                self.password_store.set_password(it.path, password, apply_all=False)
                with self._lock:
                    it.converted_pdf = pdf_path
                    it.source_page_count = pages
                    it.password_required = False
                    it.status = FileStatus.READY
                    it.error_message = ""
                unlocked += 1
            except PdfPasswordRequiredError:
                continue
            except Exception as exc:
                with self._lock:
                    it.status = FileStatus.ERROR
                    it.error_message = str(exc)
        if apply_all and unlocked > 0:
            self.password_store.set_global_password(password)
        self._emit_state()
        return {"unlocked": unlocked, "remaining": max(0, len(locked) - unlocked)}

    # ---------- Sheet Preview ----------

    def get_sheet_preview(self, item_id: str, page_index: int = 1, max_px: int = 420) -> dict[str, Any]:
        with self._lock:
            it = self._find_item(item_id)
            if not it:
                return {"error": "Không tìm thấy tài liệu."}
            if it.password_required:
                return {"password_required": True, "file_name": it.path.name}
            eff = resolve_effective_config(self.settings, it.override)
            conv_opts = self._conv_options_for_item(it)
            printer = self.settings.printer_name
            snapshot_path = it.path
            snapshot_type = it.file_type
            snapshot_pdf = it.converted_pdf
            placement = {
                "rotation": int(it.override.image_rotation) % 360,
                "offset_x": float(it.override.image_offset_x),
                "offset_y": float(it.override.image_offset_y),
                "scale": float(it.override.image_scale),
            }

        try:
            if snapshot_type == FileType.IMAGE:
                res = render_image_sheet_preview(
                    snapshot_path,
                    page_index=page_index,
                    paper_size=eff.hardware.paper_size,
                    orientation=eff.hardware.orientation,
                    scale_mode=eff.hardware.scale,
                    color_mode=eff.hardware.color,
                    printer_name=printer,
                    max_px=max_px,
                    image_rotation=placement["rotation"],
                    image_offset_x=placement["offset_x"],
                    image_offset_y=placement["offset_y"],
                    image_scale=placement["scale"],
                )
                res["file_name"] = snapshot_path.name
                res["placement"] = placement
                return res

            pdf_to_show = snapshot_pdf
            if pdf_to_show is None or not Path(pdf_to_show).is_file():
                conv = self.converter.convert(
                    snapshot_path,
                    snapshot_type,
                    conv_opts,
                    password_candidates=self.password_store.get_candidates(snapshot_path),
                )
                pdf_to_show = conv.pdf_path
                with self._lock:
                    live = self._find_item(item_id)
                    if live:
                        live.converted_pdf = conv.pdf_path
                        live.source_page_count = conv.page_count
                        live.password_required = False

            res = render_pdf_sheet_preview(
                Path(pdf_to_show),
                page_index=page_index,
                paper_size=eff.hardware.paper_size,
                orientation=eff.hardware.orientation,
                scale_mode=eff.hardware.scale,
                color_mode=eff.hardware.color,
                printer_name=printer,
                max_px=max_px,
            )
            res["file_name"] = snapshot_path.name
            if res.get("page_count", 1) > res.get("page_index", 1):
                prefetch_pdf_sheet_preview(
                    Path(pdf_to_show),
                    page_index=int(res["page_index"]) + 1,
                    paper_size=eff.hardware.paper_size,
                    orientation=eff.hardware.orientation,
                    scale_mode=eff.hardware.scale,
                    color_mode=eff.hardware.color,
                    printer_name=printer,
                    max_px=max_px,
                )
            return res
        except PdfPasswordRequiredError:
            with self._lock:
                live = self._find_item(item_id)
                if live:
                    live.password_required = True
            return {"password_required": True, "file_name": snapshot_path.name}
        except Exception as exc:
            logger.warning("Không dựng được bản xem trước cho '%s': %s", snapshot_path.name, exc)
            return {"error": str(exc), "file_name": snapshot_path.name}

    # ---------- Settings ----------

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        requeue = False
        with self._lock:
            old_settings = self.settings
            merged = self.settings.to_dict()
            if isinstance(patch, dict):
                merged.update(patch)
            self.settings = PrintSettings.from_dict(merged)
            save_settings(self.settings, self.paths.settings_file)
            self.converter.set_excel_workers(self.settings.excel_workers)

            excel_changed = (
                old_settings.excel_auto_fit != self.settings.excel_auto_fit
                or old_settings.excel_sheet_mode != self.settings.excel_sheet_mode
                or old_settings.excel_fast_export != self.settings.excel_fast_export
            )
            image_changed = (
                old_settings.paper_size != self.settings.paper_size
                or old_settings.orientation != self.settings.orientation
            )
            if not self._printing and (excel_changed or image_changed):
                for it in self._items:
                    if it.status == FileStatus.DONE:
                        continue
                    if excel_changed and it.file_type == FileType.EXCEL:
                        it.converted_pdf = None
                        it.status = FileStatus.PENDING
                        self._preconvert_failed_ids.discard(it.id)
                        requeue = True
                    elif image_changed and it.file_type == FileType.IMAGE:
                        it.converted_pdf = None
                        it.status = FileStatus.PENDING
                        self._preconvert_failed_ids.discard(it.id)
                        requeue = True
            result = self.settings.to_dict()
        if requeue:
            self._schedule_bg_preconvert()
        return result

    def reset_settings(self) -> dict[str, Any]:
        with self._lock:
            keep_printer = self.settings.printer_name
            self.settings = PrintSettings(printer_name=keep_printer)
            save_settings(self.settings, self.paths.settings_file)
            self.converter.set_excel_workers(self.settings.excel_workers)
            return self.settings.to_dict()

    def export_settings_dialog(self) -> bool:
        win = self._get_window()
        if win is None:
            return False
        import webview

        res = win.create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename="fastprint_settings.json",
            file_types=("JSON (*.json)",),
        )
        if not res:
            return False
        out = res[0] if isinstance(res, (list, tuple)) else res
        save_settings(self.settings, Path(out))
        return True

    def import_settings_dialog(self) -> dict[str, Any]:
        win = self._get_window()
        if win is None:
            return {}
        import webview

        res = win.create_file_dialog(
            webview.OPEN_DIALOG,
            file_types=("JSON (*.json)", "Tất cả (*.*)"),
        )
        if not res:
            return {}
        loaded = load_settings(Path(res[0]))
        with self._lock:
            self.settings = loaded
            save_settings(self.settings, self.paths.settings_file)
            self.converter.set_excel_workers(self.settings.excel_workers)
        return {"settings": loaded.to_dict()}

    # ---------- Logs, Diagnostics & Guide ----------

    def open_logs_dir(self) -> bool:
        self.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        return _open_path_with_shell(self.paths.logs_dir)

    def open_user_guide(self) -> bool:
        guide = locate_user_guide(self.paths)
        if guide is None:
            return False
        return _open_path_with_shell(guide)

    def export_diagnostic_zip(self) -> bool:
        win = self._get_window()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"FastPrint_Debug_{stamp}.zip"
        if win is None:
            return False
        import webview

        res = win.create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename=default_name,
            file_types=("ZIP (*.zip)",),
        )
        if not res:
            return False
        out = res[0] if isinstance(res, (list, tuple)) else res
        export_diagnostic_bundle(Path(out), self.paths, extra_info={"queue_size": len(self._items)})
        return True

    # ---------- Printing Pipeline ----------

    def start_print(self) -> bool:
        with self._lock:
            if self._printing:
                return False
            checked = [it for it in self._items if it.checked]
            if not checked:
                raise ValueError("Chưa chọn tài liệu nào để in.")
            if not self.settings.printer_name:
                raise ValueError("Chưa chọn máy in đích.")
            self._printing = True
            self._preconvert_pause.set()
            self._preconvert_generation += 1
            timer = self._preconvert_timer
            self._preconvert_timer = None
            self._pause_event.clear()
            self._cancel_event.clear()
        if timer is not None:
            timer.cancel()
        threading.Thread(target=self._run_print_job, daemon=True, name="FastPrint-Job").start()
        self._emit_state()
        return True

    def cancel_print(self) -> None:
        self._cancel_event.set()
        self._duplex_result = False
        self._duplex_event.set()
        with self._office_lock:
            sessions = list(self._active_office_sessions)
        for session in sessions:
            if hasattr(session, "abort"):
                try:
                    session.abort()
                except Exception:
                    pass
        try:
            self.converter.abort_warm_pool()
        except Exception:
            pass

    def toggle_pause(self) -> bool:
        if self._pause_event.is_set():
            self._pause_event.clear()
        else:
            self._pause_event.set()
        self._emit_state()
        return self._pause_event.is_set()

    def respond_manual_duplex(self, proceed: bool) -> None:
        self._duplex_result = bool(proceed)
        self._duplex_event.set()

    def respond_confirm(self, cid: str, ok: bool) -> None:
        with self._confirm_lock:
            pair = self._confirm_waiters.get(cid)
            if pair:
                ev, holder = pair
                holder[0] = bool(ok)
                ev.set()

    def _wait_if_paused(self) -> bool:
        while self._pause_event.is_set():
            if self._cancel_event.is_set():
                return True
            time.sleep(0.1)
        return self._cancel_event.is_set()

    def _run_print_job(self) -> None:
        failed_report: list[dict[str, str]] = []
        ready_items: list[QueueItem] = []
        success_count = 0
        total_pages = 0
        cancelled = False
        tmp_dir = Path(tempfile.mkdtemp(prefix="fp_batch_"))
        last_emit_ts = 0.0
        state_lock = self._lock

        def _maybe_emit_state(force: bool = False, item_ids: list[str] | None = None) -> None:
            nonlocal last_emit_ts
            now = time.monotonic()
            if force:
                last_emit_ts = now
                self._emit_state()
                return
            if (now - last_emit_ts) >= 0.12:
                last_emit_ts = now
                self._emit_status_patch(item_ids=item_ids, force=True)

        def _is_office_uncached(it: QueueItem, settings_obj: PrintSettings) -> bool:
            if it.file_type not in (FileType.EXCEL, FileType.WORD):
                return False
            try:
                opts = self._conv_options_for_item(it, for_print=True)
                if it.file_type == FileType.EXCEL:
                    opts = ConversionOptions(
                        excel_auto_fit=settings_obj.excel_auto_fit,
                        excel_sheet_mode=settings_obj.excel_sheet_mode,
                        excel_fast_export=settings_obj.excel_fast_export,
                        excel_page_from=opts.excel_page_from,
                        excel_page_to=opts.excel_page_to,
                        image_paper_size=opts.image_paper_size,
                        image_orientation=opts.image_orientation,
                        image_rotation=opts.image_rotation,
                        image_offset_x=opts.image_offset_x,
                        image_offset_y=opts.image_offset_y,
                        image_scale=opts.image_scale,
                    )
                cache_path = self.converter._compute_cache_path(it.path, it.file_type, opts)
                return not (cache_path.is_file() and cache_path.stat().st_size > 0)
            except Exception:
                return True

        def _mark_item_error(it: QueueItem, exc: Exception) -> None:
            if isinstance(exc, PdfPasswordRequiredError):
                with state_lock:
                    it.password_required = True
                    it.status = FileStatus.ERROR
                    it.error_message = str(exc)
                    failed_report.append({"id": it.id, "name": it.path.name, "error": str(exc)})
            else:
                logger.exception("Pre-flight lỗi '%s': %s", it.path.name, exc)
                with state_lock:
                    it.status = FileStatus.ERROR
                    it.error_message = str(exc)
                    failed_report.append({"id": it.id, "name": it.path.name, "error": str(exc)})

        try:
            with self._lock:
                targets = [it for it in self._items if it.checked]
                settings = PrintSettings.from_dict(self.settings.to_dict())

            total_targets = len(targets)
            use_pipeline = (
                bool(settings.pipeline_print)
                and not settings.manual_duplex
                and total_targets > 1
            )

            # Upfront page warning if already-probed PDFs already exceed threshold (avoids printing before asking)
            warned_large_batch = False
            if use_pipeline:
                known_ready_pages = 0
                for it in targets:
                    if _is_pdf_already_ready(it):
                        eff = resolve_effective_config(settings, it.override)
                        known_ready_pages += int(it.source_page_count or 0) * eff.copies
                if known_ready_pages > settings.page_warn_threshold:
                    ok = self._ask_confirm(
                        "Xác nhận số lượng trang lớn",
                        f"Lô in gồm ít nhất {known_ready_pages} trang từ các file PDF đã quét\n"
                        f"Máy in: {settings.printer_name}\n\nBạn có chắc chắn muốn bắt đầu in?",
                        "In ngay",
                    )
                    if not ok:
                        cancelled = True
                        return
                    warned_large_batch = True

            # Wait briefly for any in-flight background pre-convert threads so they finish writing cache cleanly
            with self._bg_lanes_lock:
                bg_threads = list(self._bg_active_threads)
            for bt in bg_threads:
                if bt.is_alive():
                    bt.join(timeout=1.5)

            # Partition uncached conversion work into 3 parallel lanes (non-Office pool + Excel COM + Word COM)
            parallel_futures: dict[str, Future] = {}
            max_workers = max(1, min(4, os.cpu_count() or 2))
            non_office_jobs: list[tuple[QueueItem, ConversionOptions, list[str]]] = []
            excel_jobs: list[tuple[QueueItem, ConversionOptions, list[str]]] = []
            word_jobs: list[tuple[QueueItem, ConversionOptions, list[str]]] = []
            for it in targets:
                if self._is_item_cache_ready(it, settings, for_print=True):
                    continue
                opts = self._conv_options_for_item(it, for_print=True, settings_obj=settings)
                pwds = self.password_store.get_candidates(it.path)
                if it.file_type == FileType.EXCEL:
                    excel_jobs.append((it, opts, pwds))
                elif it.file_type == FileType.WORD:
                    word_jobs.append((it, opts, pwds))
                else:
                    non_office_jobs.append((it, opts, pwds))

            pool: ThreadPoolExecutor | None = (
                ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="FastPrint-Conv")
                if non_office_jobs
                else None
            )
            office_ctx = self.converter.create_office_session() if (use_pipeline and (excel_jobs or word_jobs)) else None

            job_queue: queue.Queue[PrintSubJob | None] | None = None
            consumer_thread: threading.Thread | None = None
            jobs_enqueued = 0
            jobs_completed = 0
            jobs_count_lock = threading.Lock()
            pipeline_session: Any = None

            def _dispatch_subjob(backend: Any, sub_job: PrintSubJob, job_idx: int, total_jobs_hint: int) -> None:
                nonlocal success_count
                with self._lock:
                    for sid in sub_job.source_item_ids:
                        item = self._find_item(sid)
                        if item:
                            item.status = FileStatus.PRINTING
                self._emit("progress", {"stage": f"Đang in ({job_idx}/{max(job_idx, total_jobs_hint)}): {sub_job.label}", "done": job_idx - 1, "total": max(job_idx, total_jobs_hint)})
                _maybe_emit_state(item_ids=list(sub_job.source_item_ids))
                try:
                    if settings.manual_duplex:
                        def _wait_flip(label: str) -> bool:
                            self._duplex_event.clear()
                            self._duplex_result = False
                            self._emit("manualDuplexPrompt", {"label": label})
                            self._duplex_event.wait()
                            return self._duplex_result and not self._cancel_event.is_set()

                        print_subjob_manual_duplex(backend, sub_job, settings.printer_name, tmp_dir, _wait_flip)
                    else:
                        backend.print_subjob(sub_job, settings.printer_name)

                    with self._lock:
                        success_count += len(sub_job.source_item_ids)
                        for sid in sub_job.source_item_ids:
                            item = self._find_item(sid)
                            if item:
                                item.status = FileStatus.DONE
                except Exception as exc:
                    err = str(exc)
                    logger.exception("Lỗi in sub-job '%s': %s", sub_job.label, err)
                    with self._lock:
                        for sid in sub_job.source_item_ids:
                            item = self._find_item(sid)
                            if item:
                                item.status = FileStatus.ERROR
                                item.error_message = err
                                failed_report.append({"id": item.id, "name": item.path.name, "error": err})
                self._emit("progress", {"stage": f"Đã gửi ({job_idx}/{max(job_idx, total_jobs_hint)}): {sub_job.label}", "done": job_idx, "total": max(job_idx, total_jobs_hint)})

            try:
                if pool is not None:
                    for it, opts, pwds in non_office_jobs:
                        parallel_futures[it.id] = pool.submit(
                            self.converter.convert,
                            it.path,
                            it.file_type,
                            opts,
                            None,
                            None,
                            pwds,
                        )

                if use_pipeline:
                    pipeline_session = office_ctx.__enter__() if office_ctx is not None else None
                    if pipeline_session is not None:
                        self._register_office_session(pipeline_session)
                    backend = select_print_backend(self.paths, preferred=settings.print_engine)
                    job_queue = queue.Queue()

                    def _consumer() -> None:
                        nonlocal jobs_completed, cancelled
                        assert job_queue is not None
                        while True:
                            sub_job = job_queue.get()
                            if sub_job is None:
                                job_queue.task_done()
                                break
                            if self._wait_if_paused():
                                cancelled = True
                                job_queue.task_done()
                                continue
                            with jobs_count_lock:
                                jobs_completed += 1
                                j_idx = jobs_completed
                                j_total = jobs_enqueued
                            _dispatch_subjob(backend, sub_job, j_idx, j_total)
                            job_queue.task_done()

                    consumer_thread = threading.Thread(target=_consumer, daemon=True, name="FastPrint-Dispatch")
                    consumer_thread.start()

                    pending_run: list[QueueItem] = []
                    pending_pages = 0
                    chunk_idx = 0

                    def _flush_pending() -> bool:
                        nonlocal pending_run, pending_pages, chunk_idx, total_pages, warned_large_batch, jobs_enqueued, cancelled
                        if not pending_run:
                            return True
                        assert job_queue is not None
                        chunk_dir = tmp_dir / f"chunk_{chunk_idx:03d}"
                        chunk_idx += 1
                        chunk_plan = build_batch_plan(pending_run, settings, chunk_dir)
                        total_pages += chunk_plan.total_logical_pages
                        if not warned_large_batch and total_pages > settings.page_warn_threshold:
                            ok = self._ask_confirm(
                                "Xác nhận số lượng trang lớn",
                                f"Lô in đã vượt {total_pages} trang\n"
                                f"Máy in: {settings.printer_name}\n\nBạn có chắc chắn muốn tiếp tục in?",
                                "Tiếp tục in",
                            )
                            if not ok:
                                cancelled = True
                                return False
                            warned_large_batch = True
                        with jobs_count_lock:
                            jobs_enqueued += len(chunk_plan.sub_jobs)
                        for sj in chunk_plan.sub_jobs:
                            job_queue.put(sj)
                        pending_run = []
                        pending_pages = 0
                        return True

                    for idx, it in enumerate(targets, start=1):
                        if self._cancel_event.is_set():
                            cancelled = True
                            break

                        if self._is_item_cache_ready(it, settings, for_print=True):
                            with state_lock:
                                it.status = FileStatus.READY
                                it.error_message = ""
                            eff = resolve_effective_config(settings, it.override)
                            pending_run.append(it)
                            pending_pages += int(it.source_page_count or 0) * eff.copies
                        else:
                            with state_lock:
                                it.status = FileStatus.CONVERTING
                                it.error_message = ""
                            self._emit("progress", {"stage": f"Đang chuẩn bị ({idx}/{total_targets}): {it.path.name}", "done": idx - 1, "total": total_targets})
                            _maybe_emit_state()
                            try:
                                fut = parallel_futures.get(it.id)
                                if fut is not None:
                                    res = fut.result()
                                else:
                                    res = self.converter.convert(
                                        it.path,
                                        it.file_type,
                                        self._conv_options_for_item(it, for_print=True, settings_obj=settings),
                                        session=pipeline_session,
                                        password_candidates=self.password_store.get_candidates(it.path),
                                    )
                                with state_lock:
                                    it.converted_pdf = res.pdf_path
                                    it.source_page_count = res.page_count
                                    it.password_required = False
                                    it.status = FileStatus.READY
                                eff = resolve_effective_config(settings, it.override)
                                pending_run.append(it)
                                pending_pages += int(res.page_count or 0) * eff.copies
                            except Exception as exc:
                                _mark_item_error(it, exc)

                        if self._cancel_event.is_set():
                            cancelled = True
                            break

                        if pending_run:
                            is_last = idx == total_targets
                            should_flush = is_last or settings.dispatch_mode == DispatchMode.PER_FILE
                            if not should_flush and idx < total_targets:
                                next_it = targets[idx]
                                cur_hw = resolve_effective_config(settings, pending_run[0].override).hardware
                                next_hw = resolve_effective_config(settings, next_it.override).hardware
                                if (
                                    next_hw != cur_hw
                                    or len(pending_run) >= 12
                                    or pending_pages >= 25
                                ):
                                    should_flush = True
                            if should_flush and not _flush_pending():
                                break

                    if not cancelled and pending_run:
                        _flush_pending()

                    # Close consumer cleanly before deleting tmp_dir
                    if job_queue is not None:
                        job_queue.put(None)
                    if consumer_thread is not None:
                        consumer_thread.join()
                        consumer_thread = None
                    return

                # Atomic single-job flow (default): convert ALL uncached items in parallel across 3 lanes
                # (non-Office pool + dedicated Excel COM thread + dedicated Word COM thread), preserving order.
                conv_results: dict[str, tuple[Any, Exception | None]] = {}
                conv_results_lock = threading.Lock()
                conv_done_count = sum(1 for it in targets if self._is_item_cache_ready(it, settings, for_print=True))
                conv_progress_lock = threading.Lock()

                def _record_done(item_obj: QueueItem, res_obj: Any, err_obj: Exception | None) -> None:
                    nonlocal conv_done_count
                    with conv_results_lock:
                        conv_results[item_obj.id] = (res_obj, err_obj)
                    with conv_progress_lock:
                        conv_done_count += 1
                        done_now = conv_done_count
                    self._emit(
                        "progress",
                        {
                            "stage": f"Đang chuẩn bị ({done_now}/{total_targets}): {item_obj.path.name}",
                            "done": done_now,
                            "total": total_targets,
                        },
                    )
                    _maybe_emit_state(item_ids=[item_obj.id])

                def _run_print_office_lane(
                    jobs: list[tuple[QueueItem, ConversionOptions, list[str]]],
                    lane_kind: str,
                ) -> None:
                    if not jobs:
                        return
                    if getattr(self.converter, "has_warm_pool", False):
                        def _convert_one_warm(triple: tuple[QueueItem, ConversionOptions, list[str]]) -> None:
                            item_obj, opts_obj, pwds_obj = triple
                            if self._cancel_event.is_set():
                                return
                            with state_lock:
                                item_obj.status = FileStatus.CONVERTING
                                item_obj.error_message = ""
                            _maybe_emit_state()
                            try:
                                res_obj = self._call_convert(
                                    item_obj.path,
                                    item_obj.file_type,
                                    opts_obj,
                                    session=None,
                                    password_candidates=pwds_obj,
                                    priority=0,
                                )
                                _record_done(item_obj, res_obj, None)
                            except Exception as exc:
                                _record_done(item_obj, None, exc)

                        if lane_kind == "Excel" and len(jobs) > 1:
                            xl_workers = min(max(1, int(settings.excel_workers)), len(jobs))
                            with ThreadPoolExecutor(max_workers=xl_workers, thread_name_prefix="FastPrint-ConvXL") as xl_pool:
                                futs = [xl_pool.submit(_convert_one_warm, triple) for triple in jobs]
                                for fut in futs:
                                    fut.result()
                        else:
                            for triple in jobs:
                                if self._cancel_event.is_set():
                                    break
                                _convert_one_warm(triple)
                        return

                    lane_ctx = self.converter.create_office_session()
                    lane_session = None
                    try:
                        lane_session = lane_ctx.__enter__()
                        self._register_office_session(lane_session)
                        for item_obj, opts_obj, pwds_obj in jobs:
                            if self._cancel_event.is_set():
                                break
                            with state_lock:
                                item_obj.status = FileStatus.CONVERTING
                                item_obj.error_message = ""
                            _maybe_emit_state()
                            try:
                                res_obj = self._call_convert(
                                    item_obj.path,
                                    item_obj.file_type,
                                    opts_obj,
                                    session=lane_session,
                                    password_candidates=pwds_obj,
                                    priority=0,
                                )
                                _record_done(item_obj, res_obj, None)
                            except Exception as exc:
                                _record_done(item_obj, None, exc)
                    except Exception as exc:
                        for item_obj, _o, _p in jobs:
                            with conv_results_lock:
                                if item_obj.id not in conv_results:
                                    conv_results[item_obj.id] = (None, exc)
                    finally:
                        if lane_session is not None:
                            self._unregister_office_session(lane_session)
                        try:
                            lane_ctx.__exit__(None, None, None)
                        except Exception:
                            pass

                lane_threads: list[threading.Thread] = []
                if excel_jobs:
                    t_xl = threading.Thread(
                        target=_run_print_office_lane,
                        args=(excel_jobs, "Excel"),
                        daemon=True,
                        name="FastPrint-ConvExcel",
                    )
                    lane_threads.append(t_xl)
                    t_xl.start()
                if word_jobs:
                    t_wd = threading.Thread(
                        target=_run_print_office_lane,
                        args=(word_jobs, "Word"),
                        daemon=True,
                        name="FastPrint-ConvWord",
                    )
                    lane_threads.append(t_wd)
                    t_wd.start()

                for it, _opts, _pwds in non_office_jobs:
                    if self._cancel_event.is_set():
                        cancelled = True
                        break
                    with state_lock:
                        it.status = FileStatus.CONVERTING
                        it.error_message = ""
                    _maybe_emit_state()
                    fut = parallel_futures.get(it.id)
                    if fut is None:
                        continue
                    try:
                        res_obj = fut.result()
                        _record_done(it, res_obj, None)
                    except Exception as exc:
                        _record_done(it, None, exc)

                for lt in lane_threads:
                    lt.join()

                if self._cancel_event.is_set():
                    cancelled = True
                    return

                for it in targets:
                    if self._is_item_cache_ready(it, settings, for_print=True):
                        with state_lock:
                            it.status = FileStatus.READY
                            it.error_message = ""
                        ready_items.append(it)
                        continue
                    pair = conv_results.get(it.id)
                    if pair is None:
                        continue
                    res_obj, err_obj = pair
                    if err_obj is not None:
                        _mark_item_error(it, err_obj)
                    elif res_obj is not None:
                        with state_lock:
                            it.converted_pdf = res_obj.pdf_path
                            it.source_page_count = res_obj.page_count
                            it.password_required = False
                            it.status = FileStatus.READY
                            it.error_message = ""
                        ready_items.append(it)
            finally:
                if job_queue is not None and consumer_thread is not None:
                    job_queue.put(None)
                    consumer_thread.join()
                if pool is not None:
                    pool.shutdown(wait=False, cancel_futures=True)
                if pipeline_session is not None:
                    self._unregister_office_session(pipeline_session)
                if office_ctx is not None:
                    office_ctx.__exit__(None, None, None)

            if cancelled or not ready_items:
                return

            # Confirm if some files failed pre-flight
            if failed_report:
                sample = "\n".join(f"• {f['name']}: {f['error']}" for f in failed_report[:5])
                ok = self._ask_confirm(
                    f"Có {len(failed_report)} file lỗi trước khi in",
                    f"{sample}\n\nBạn có muốn tiếp tục in {len(ready_items)} file hợp lệ không?",
                    "In các file hợp lệ",
                )
                if not ok:
                    cancelled = True
                    return

            # Phase 2: Plan & Warn Threshold
            plan = build_batch_plan(ready_items, settings, tmp_dir)
            total_pages = plan.total_logical_pages
            if total_pages > settings.page_warn_threshold:
                ok = self._ask_confirm(
                    "Xác nhận số lượng trang lớn",
                    f"Lô in gồm {plan.total_files} file, {total_pages} trang (~{plan.estimated_physical_sheets} tờ giấy)\n"
                    f"Máy in: {settings.printer_name}\n\nBạn có chắc chắn muốn bắt đầu in?",
                    "In ngay",
                )
                if not ok:
                    cancelled = True
                    return

            if settings.dispatch_mode == DispatchMode.MERGED and len(plan.sub_jobs) > 1:
                warn_msg = (
                    f"Lô in tách thành {len(plan.sub_jobs)} lệnh riêng do có file ghi đè cài đặt khác nhau "
                    "— trên máy in dùng chung có thể bị chen lệnh."
                )
                logger.warning(warn_msg)
                self._emit("logLine", {"level": "WARNING", "message": warn_msg})
                self._emit("warnNotice", {"message": warn_msg})

            # Pre-print printer health gate (skip warning if healthy or virtual/unavailable)
            health = get_printer_health(settings.printer_name)
            if not health.ok and health.warning:
                ok = self._ask_confirm(
                    f"Cảnh báo máy in ({health.status_text})",
                    f"{health.warning}\nHàng đợi Windows hiện có {health.jobs_in_queue} lệnh.\n\nBạn vẫn muốn tiếp tục gửi lệnh in?",
                    "Vẫn gửi in",
                )
                if not ok:
                    cancelled = True
                    return

            # Wait for shared printer spooler queue to drain before dispatching our atomic merged job
            if settings.wait_printer_idle:
                wait_deadline = time.monotonic() + 120.0
                waited = False
                while True:
                    if self._wait_if_paused():
                        cancelled = True
                        return
                    h = get_printer_health(settings.printer_name)
                    if h.jobs_in_queue <= 0:
                        if waited:
                            logger.info("Hàng đợi máy in '%s' đã trống — bắt đầu gửi trọn lô.", settings.printer_name)
                        break
                    if time.monotonic() >= wait_deadline:
                        logger.warning(
                            "Hết thời gian chờ hàng đợi máy in '%s' (%d lệnh còn lại) — tiến hành gửi lô in.",
                            settings.printer_name,
                            h.jobs_in_queue,
                        )
                        break
                    waited = True
                    self._emit(
                        "progress",
                        {
                            "stage": f"Đang chờ máy in trống hàng đợi ({h.jobs_in_queue} lệnh đang in)...",
                            "done": 0,
                            "total": len(plan.sub_jobs),
                        },
                    )
                    for _ in range(5):
                        if self._cancel_event.is_set():
                            cancelled = True
                            return
                        time.sleep(0.2)

            # Phase 3: Dispatch to Print Engine
            backend = select_print_backend(
                self.paths,
                preferred=settings.print_engine,
                gdi_dpi=settings.gdi_dpi,
                collate=settings.collate,
            )
            total_jobs = len(plan.sub_jobs)
            for idx, sub_job in enumerate(plan.sub_jobs, start=1):
                if self._wait_if_paused():
                    cancelled = True
                    break
                _dispatch_subjob(backend, sub_job, idx, total_jobs)
        except Exception as exc:
            logger.exception("Lỗi tổng quát khi in: %s", exc)
            self._emit("logLine", {"level": "ERROR", "message": str(exc)})
        finally:
            _safe_rmtree(tmp_dir)
            with self._lock:
                self._printing = False
                self._preconvert_pause.clear()
                self._pause_event.clear()
            self._emit(
                "batchComplete",
                {
                    "success_count": success_count,
                    "failed_count": len(failed_report),
                    "total_pages": total_pages,
                    "failed_items": failed_report,
                    "cancelled": cancelled,
                },
            )
            _maybe_emit_state(force=True)

    # ---------- Watch Folder ----------

    def is_watch_active(self) -> bool:
        return self._watch_active

    def pick_watch_folder(self) -> str:
        win = self._get_window()
        if win is None:
            return ""
        import webview

        res = win.create_file_dialog(webview.FOLDER_DIALOG, directory=self.settings.watch_folder_path or "")
        return res[0] if res else ""

    def open_watch_subdir(self, base_dir: str, subdir: str) -> bool:
        if not base_dir:
            return False
        target = Path(base_dir) / subdir
        target.mkdir(parents=True, exist_ok=True)
        return _open_path_with_shell(target)

    def start_watch_folder(self, watch_dir: str, recursive: bool = False, debounce: float = 2.5) -> dict[str, Any]:
        target = Path(watch_dir)
        if not target.is_dir():
            raise ValueError(f"Thư mục Watch Folder không tồn tại: {watch_dir}")
        self.stop_watch_folder()
        with self._lock:
            self.settings.watch_folder_path = str(target.resolve())
            self.settings.watch_recursive = bool(recursive)
            self.settings.watch_debounce_seconds = max(0.5, min(60.0, float(debounce)))
            save_settings(self.settings, self.paths.settings_file)

        processor = WatchFolderProcessor(
            watch_dir=target,
            settings_provider=lambda: self.settings,
            converter=self.converter,
            backend_provider=lambda: select_print_backend(self.paths, preferred=self.settings.print_engine),
            recursive=bool(recursive),
            debounce_seconds=float(debounce),
        )
        self._watch_stop.clear()
        self._watch_active = True

        def _loop() -> None:
            logger.info("Bắt đầu Watch Folder: %s", target)
            while not self._watch_stop.is_set():
                try:
                    for ev in processor.poll_once():
                        lvl = "INFO" if ev.success else "WARNING"
                        self._emit("logLine", {"level": lvl, "message": f"[Watch] {ev.message}"})
                except Exception as exc:
                    logger.exception("Lỗi vòng lặp Watch Folder: %s", exc)
                self._watch_stop.wait(1.0)
            logger.info("Đã dừng Watch Folder: %s", target)

        self._watch_thread = threading.Thread(target=_loop, daemon=True, name="FastPrint-Watch")
        self._watch_thread.start()
        return self._emit_state()

    def stop_watch_folder(self) -> dict[str, Any]:
        self._watch_stop.set()
        self._watch_active = False
        if self._watch_thread is not None and self._watch_thread.is_alive():
            self._watch_thread.join(timeout=2.0)
        self._watch_thread = None
        return self._emit_state()
