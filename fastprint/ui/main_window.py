# -*- coding: utf-8 -*-
"""Cửa sổ chính của FastPrint — kết nối 3 vùng UI, workers chạy nền, System Tray & Log chẩn đoán."""
from __future__ import annotations

import logging
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QSystemTrayIcon,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from fastprint import APP_NAME, __version__
from fastprint.batch_planner import BatchPlanError, build_batch_plan, estimate_item_logical_pages
from fastprint.converter import ConversionOptions, DocumentConverter
from fastprint.logging_setup import export_diagnostic_bundle, setup_logging
from fastprint.models import (
    FileStatus,
    FileType,
    PrintSettings,
    QueueItem,
    SortMode,
)
from fastprint.paths import AppPaths, locate_user_guide
from fastprint.print_engine import PrintBackend, select_print_backend
from fastprint.printer_discovery import PrinterInfo, list_printers
from fastprint.scanner import SUPPORTED_EXTENSIONS, detect_file_type, filter_queue_items, scan_inputs, sort_queue_items
from fastprint.settings import load_settings, save_settings
from fastprint.ui.preview_panel import PreviewPanel
from fastprint.ui.queue_table import QueuePanel
from fastprint.ui.settings_panel import SettingsPanel
from fastprint.ui.theme import APP_QSS, build_app_icon
from fastprint.ui.watch_dialog import WatchFolderDialog
from fastprint.watch_folder import WatchEvent, WatchFolderProcessor
from fastprint.worker import (
    PreflightConvertWorker,
    PrintDispatchWorker,
    SinglePreviewWorker,
    WatchFolderThread,
)

logger = logging.getLogger("fastprint.ui")


class MainWindow(QMainWindow):
    _log_line_signal = Signal(str)

    def __init__(
        self,
        paths: AppPaths,
        printer_lister: Callable[[], list[PrinterInfo]] | None = None,
        backend_provider: Callable[[], PrintBackend] | None = None,
        enable_tray: bool = True,
        configure_logging: bool = True,
    ) -> None:
        super().__init__()
        self.paths = paths
        self._printer_lister = printer_lister or list_printers
        self._backend_provider = backend_provider or (lambda: select_print_backend(self.paths))
        self._enable_tray = enable_tray
        self._force_quit = False

        self._log_line_signal.connect(self._append_log_line)
        if configure_logging:
            setup_logging(
                self.paths.logs_dir,
                ui_callback=lambda _lvl, line: self._log_line_signal.emit(line),
            )

        self.settings: PrintSettings = load_settings(self.paths.settings_file)
        self.converter = DocumentConverter(self.paths.cache_dir)
        self.queue_items: list[QueueItem] = []

        self._pause_event = threading.Event()
        self._cancel_event = threading.Event()
        self._preflight_worker: PreflightConvertWorker | None = None
        self._print_worker: PrintDispatchWorker | None = None
        self._preview_worker: SinglePreviewWorker | None = None
        self._pending_preview_item_id: str | None = None
        self._watch_thread: WatchFolderThread | None = None
        self._is_busy = False
        self._shutdown_done = False
        self._tray: QSystemTrayIcon | None = None
        self._settings_lock = threading.Lock()
        self._settings_snapshot: PrintSettings = PrintSettings.from_dict(self.settings.to_dict())

        self._app_icon = build_app_icon()
        self.setWindowTitle(f"{APP_NAME} v{__version__}")
        self.setWindowIcon(self._app_icon)
        self.resize(1340, 820)
        self.setMinimumSize(1024, 640)
        self.setStyleSheet(APP_QSS)

        self._build_ui()
        self._setup_shortcuts()
        self._setup_tray()
        self.refresh_printers()
        self.settings_panel.load_settings(self.settings)
        self.queue_panel.set_sort_mode_ui(self.settings.sort_mode)
        self._update_summary()

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # Top toolbar card
        toolbar = QFrame()
        toolbar.setObjectName("card")
        tb = QHBoxLayout(toolbar)
        tb.setContentsMargins(12, 8, 12, 8)
        tb.setSpacing(8)

        brand = QLabel("FastPrint")
        brand.setStyleSheet("font-size: 12.5pt; font-weight: 800; color: #1D4ED8; margin-right: 8px;")
        tb.addWidget(brand)

        self.add_files_btn = QPushButton("+ Thêm file")
        self.add_files_btn.clicked.connect(self._on_add_files)
        self.add_folder_btn = QPushButton("+ Chọn thư mục")
        self.add_folder_btn.clicked.connect(self._on_add_folder)
        self.watch_btn = QPushButton("👁 Watch Folder: TẮT")
        self.watch_btn.clicked.connect(self._on_open_watch_dialog)
        tb.addWidget(self.add_files_btn)
        tb.addWidget(self.add_folder_btn)
        tb.addWidget(self.watch_btn)
        tb.addStretch()

        self.open_logs_btn = QPushButton("📋 Mở thư mục Log")
        self.open_logs_btn.setToolTip("Mở thư mục logs/ chứa file nhật ký chi tiết")
        self.open_logs_btn.clicked.connect(self._on_open_logs_dir)
        self.diag_zip_btn = QPushButton("🐞 Xuất gói lỗi ZIP")
        self.diag_zip_btn.setToolTip("Đóng gói log, cấu hình & thông tin máy thành file ZIP để gửi fix bug")
        self.diag_zip_btn.clicked.connect(self._on_export_diag_zip)
        self.help_btn = QPushButton("❓ Hướng dẫn")
        self.help_btn.clicked.connect(self._on_open_help)
        tb.addWidget(self.open_logs_btn)
        tb.addWidget(self.diag_zip_btn)
        tb.addWidget(self.help_btn)
        root.addWidget(toolbar)

        # Main 3-pane splitter
        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.setChildrenCollapsible(False)

        self.queue_panel = QueuePanel(self)
        self.preview_panel = PreviewPanel(self)
        self.settings_panel = SettingsPanel(self)

        main_splitter.addWidget(self.queue_panel)
        main_splitter.addWidget(self.preview_panel)
        main_splitter.addWidget(self.settings_panel)
        main_splitter.setStretchFactor(0, 5)
        main_splitter.setStretchFactor(1, 3)
        main_splitter.setStretchFactor(2, 3)
        main_splitter.setSizes([580, 360, 360])

        # Vertical splitter with collapsible live log
        vert_splitter = QSplitter(Qt.Orientation.Vertical)
        vert_splitter.addWidget(main_splitter)

        log_frame = QFrame()
        log_frame.setObjectName("card")
        lf_layout = QVBoxLayout(log_frame)
        lf_layout.setContentsMargins(10, 6, 10, 8)
        lf_layout.setSpacing(4)
        log_hdr = QHBoxLayout()
        lbl_log = QLabel("Nhật ký hoạt động (Log trực tiếp)")
        lbl_log.setStyleSheet("font-weight: 600; font-size: 9pt; color: #334155;")
        log_hdr.addWidget(lbl_log)
        log_hdr.addStretch()
        clr_log_btn = QPushButton("Xóa màn hình log")
        clr_log_btn.setStyleSheet("padding: 2px 8px; font-size: 8.5pt;")
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        clr_log_btn.clicked.connect(self.log_view.clear)
        log_hdr.addWidget(clr_log_btn)
        lf_layout.addLayout(log_hdr)
        lf_layout.addWidget(self.log_view)
        vert_splitter.addWidget(log_frame)
        vert_splitter.setStretchFactor(0, 5)
        vert_splitter.setStretchFactor(1, 1)
        vert_splitter.setSizes([590, 120])

        root.addWidget(vert_splitter, stretch=1)

        # Bottom action/progress bar
        bottom = QFrame()
        bottom.setObjectName("card")
        bl = QHBoxLayout(bottom)
        bl.setContentsMargins(12, 8, 12, 8)
        bl.setSpacing(10)

        self.summary_label = QLabel("Tổng: 0 file đã chọn")
        self.summary_label.setStyleSheet("font-weight: 600; color: #1E293B; min-width: 240px;")
        bl.addWidget(self.summary_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Sẵn sàng")
        bl.addWidget(self.progress_bar, stretch=1)

        self.pause_btn = QPushButton("⏸ Tạm dừng")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._on_toggle_pause)
        self.cancel_btn = QPushButton("✖ Hủy")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.print_btn = QPushButton("🖨 BẮT ĐẦU IN")
        self.print_btn.setObjectName("primaryBtn")
        self.print_btn.setMinimumWidth(160)
        self.print_btn.clicked.connect(self._on_start_print)

        bl.addWidget(self.pause_btn)
        bl.addWidget(self.cancel_btn)
        bl.addWidget(self.print_btn)
        root.addWidget(bottom)

        self.setCentralWidget(central)

        # Wire signals
        self.queue_panel.files_dropped.connect(lambda ps: self.add_paths(ps, recursive=True))
        self.queue_panel.filter_changed.connect(self._refresh_queue_table)
        self.queue_panel.sort_changed.connect(self._on_sort_changed)
        self.queue_panel.selection_item_changed.connect(self._on_item_selected)
        self.queue_panel.check_toggled.connect(self._on_check_toggled)
        self.queue_panel.move_requested.connect(self._on_move_item)
        self.queue_panel.row_drag_reordered.connect(self._on_row_drag_reordered)
        self.queue_panel.select_all_requested.connect(lambda: self._set_all_checked(True))
        self.queue_panel.unselect_all_requested.connect(lambda: self._set_all_checked(False))
        self.queue_panel.remove_selected_requested.connect(self._on_remove_selected)
        self.queue_panel.clear_all_requested.connect(self._on_clear_all)
        self.queue_panel.retry_failed_requested.connect(self._on_retry_failed)

        self.preview_panel.override_changed.connect(self._on_override_changed)
        self.settings_panel.settings_changed.connect(self._on_settings_changed)
        self.settings_panel.refresh_printers_requested.connect(self.refresh_printers)

    def _setup_shortcuts(self) -> None:
        quit_sc = QShortcut(QKeySequence("Ctrl+Q"), self)
        quit_sc.activated.connect(self.force_close)

    def _setup_tray(self) -> None:
        if not self._enable_tray or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self._app_icon, self)
        tray.setToolTip(APP_NAME)
        menu = QMenu(self)

        act_show = QAction("Mở FastPrint", self)
        act_show.triggered.connect(self._restore_from_tray)
        act_watch = QAction("Cấu hình / Bật-Tắt Watch Folder", self)
        act_watch.triggered.connect(self._on_open_watch_dialog)
        act_logs = QAction("Mở thư mục Log", self)
        act_logs.triggered.connect(self._on_open_logs_dir)
        act_quit = QAction("Thoát hẳn", self)
        act_quit.triggered.connect(self.force_close)

        menu.addAction(act_show)
        menu.addAction(act_watch)
        menu.addAction(act_logs)
        menu.addSeparator()
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        tray.show()
        self._tray = tray

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _append_log_line(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _current_conv_options(self, s: PrintSettings | None = None) -> ConversionOptions:
        cfg = s or self.settings
        return ConversionOptions(
            excel_auto_fit=cfg.excel_auto_fit,
            excel_sheet_mode=cfg.excel_sheet_mode,
            image_paper_size=cfg.paper_size,
            image_orientation=cfg.orientation,
        )

    def _find_item(self, item_id: str) -> QueueItem | None:
        return next((it for it in self.queue_items if it.id == item_id), None)

    def refresh_printers(self) -> None:
        printers = self._printer_lister()
        preferred = self.settings.printer_name
        self.settings_panel.set_printers(printers, preferred_name=preferred)
        self.settings_panel.apply_to_settings(self.settings)
        self._sync_settings_snapshot()

    def _sync_settings_snapshot(self) -> None:
        with self._settings_lock:
            self._settings_snapshot = PrintSettings.from_dict(self.settings.to_dict())

    def _get_settings_snapshot(self) -> PrintSettings:
        with self._settings_lock:
            return PrintSettings.from_dict(self._settings_snapshot.to_dict())

    def _on_settings_changed(self) -> None:
        old_xl_fit = self.settings.excel_auto_fit
        old_xl_sheet = self.settings.excel_sheet_mode
        old_paper = self.settings.paper_size
        old_orient = self.settings.orientation

        self.settings_panel.apply_to_settings(self.settings)
        self._sync_settings_snapshot()
        save_settings(self.settings, self.paths.settings_file)

        # Invalidate in-memory converted PDFs only for impacted file types
        xl_changed = (old_xl_fit != self.settings.excel_auto_fit) or (old_xl_sheet != self.settings.excel_sheet_mode)
        img_changed = (old_paper != self.settings.paper_size) or (old_orient != self.settings.orientation)
        if xl_changed or img_changed:
            for it in self.queue_items:
                if (xl_changed and it.file_type == FileType.EXCEL) or (img_changed and it.file_type == FileType.IMAGE):
                    it.converted_pdf = None
                    if it.status != FileStatus.ERROR:
                        it.status = FileStatus.PENDING
            self._refresh_queue_table()
        self._update_summary()

    def add_paths(self, inputs: list[Path], recursive: bool = True) -> int:
        existing = {it.path for it in self.queue_items}
        discovered = scan_inputs(inputs, recursive=recursive, existing_paths=existing)
        if not discovered:
            return 0

        added = 0
        for p in discovered:
            ftype = detect_file_type(p)
            if ftype is None:
                continue
            item = QueueItem(id=uuid.uuid4().hex[:10], path=p, file_type=ftype)
            # Lightweight PDF check so preview & page totals feel instant
            if ftype == FileType.PDF:
                try:
                    pdf_path, pages = self.converter.convert_pdf_check(p)
                    item.converted_pdf = pdf_path
                    item.source_page_count = pages
                    item.status = FileStatus.READY
                except Exception as exc:
                    item.status = FileStatus.ERROR
                    item.error_message = str(exc)
            self.queue_items.append(item)
            added += 1

        if added > 0 and self.settings.sort_mode != SortMode.MANUAL:
            self.queue_items = sort_queue_items(self.queue_items, self.settings.sort_mode)

        logger.info("Đã thêm %d file vào hàng đợi (tổng: %d file).", added, len(self.queue_items))
        self._refresh_queue_table()
        self._update_summary()
        return added

    def _on_add_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS.keys()))
        start_dir = self.settings.last_browse_dir or str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn tài liệu cần in",
            start_dir,
            f"Tài liệu hỗ trợ ({exts});;Tất cả file (*.*)",
        )
        if files:
            self.settings.last_browse_dir = str(Path(files[0]).parent)
            save_settings(self.settings, self.paths.settings_file)
            self.add_paths([Path(f) for f in files], recursive=False)

    def _on_add_folder(self) -> None:
        start_dir = self.settings.last_browse_dir or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa tài liệu", start_dir)
        if not folder:
            return

        # Quick prompt with recursive option
        dlg = QDialog(self)
        dlg.setWindowTitle("Tùy chọn quét thư mục")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(f"Thư mục: {folder}"))
        rec_chk = QCheckBox("Quét luôn các thư mục con bên trong")
        rec_chk.setChecked(True)
        lay.addWidget(rec_chk)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        self.settings.last_browse_dir = folder
        save_settings(self.settings, self.paths.settings_file)
        added = self.add_paths([Path(folder)], recursive=rec_chk.isChecked())
        if added == 0:
            QMessageBox.information(self, "Không có file mới", "Không tìm thấy tài liệu hỗ trợ mới nào trong thư mục này.")

    def _refresh_queue_table(self, keep_selected_id: str = "") -> None:
        search, ftype = self.queue_panel.get_filter()
        visible = filter_queue_items(self.queue_items, search_text=search, file_type=ftype)
        self.queue_panel.populate(visible, len(self.queue_items), self.settings, keep_selected_id=keep_selected_id)

    def _update_summary(self) -> None:
        checked = [it for it in self.queue_items if it.checked]
        known_pages = 0
        unknown_count = 0
        for it in checked:
            est = estimate_item_logical_pages(it, self.settings)
            if est is not None:
                known_pages += est
            else:
                unknown_count += 1
        if not checked:
            self.summary_label.setText("Tổng: 0 file đã chọn")
        elif unknown_count > 0:
            self.summary_label.setText(
                f"Tổng: {len(checked)} file · {known_pages} tr. đã biết (+{unknown_count} chưa chuyển PDF)"
            )
        else:
            self.summary_label.setText(f"Tổng: {len(checked)} file · {known_pages} trang in")

    def _on_sort_changed(self, mode_val: str) -> None:
        try:
            mode = SortMode(mode_val)
        except ValueError:
            return
        self.settings.sort_mode = mode
        save_settings(self.settings, self.paths.settings_file)
        self.queue_items = sort_queue_items(self.queue_items, mode)
        self._refresh_queue_table()

    def _on_move_item(self, item_id: str, delta: int) -> None:
        idx = next((i for i, it in enumerate(self.queue_items) if it.id == item_id), -1)
        if idx < 0:
            return
        target = idx + delta
        if not (0 <= target < len(self.queue_items)):
            return
        self.queue_items[idx], self.queue_items[target] = self.queue_items[target], self.queue_items[idx]
        self.settings.sort_mode = SortMode.MANUAL
        self.queue_panel.set_sort_mode_ui(SortMode.MANUAL)
        save_settings(self.settings, self.paths.settings_file)
        self._refresh_queue_table(keep_selected_id=item_id)

    def _on_row_drag_reordered(self, src_id: str, target_id: str) -> None:
        src_idx = next((i for i, it in enumerate(self.queue_items) if it.id == src_id), -1)
        tgt_idx = next((i for i, it in enumerate(self.queue_items) if it.id == target_id), -1)
        if src_idx < 0 or tgt_idx < 0 or src_idx == tgt_idx:
            return
        moved = self.queue_items.pop(src_idx)
        self.queue_items.insert(tgt_idx, moved)
        self.settings.sort_mode = SortMode.MANUAL
        self.queue_panel.set_sort_mode_ui(SortMode.MANUAL)
        save_settings(self.settings, self.paths.settings_file)
        self._refresh_queue_table(keep_selected_id=src_id)

    def _on_check_toggled(self, item_id: str, checked: bool) -> None:
        it = self._find_item(item_id)
        if it is not None:
            it.checked = checked
            self._update_summary()

    def _set_all_checked(self, checked: bool) -> None:
        for it in self.queue_items:
            it.checked = checked
        self._refresh_queue_table()
        self._update_summary()

    def _on_remove_selected(self) -> None:
        ids = set(self.queue_panel.selected_item_ids())
        if not ids:
            return
        self.queue_items = [it for it in self.queue_items if it.id not in ids]
        self.preview_panel.bind_item(None)
        self._refresh_queue_table()
        self._update_summary()

    def _on_clear_all(self) -> None:
        if not self.queue_items:
            return
        if QMessageBox.question(self, "Xác nhận xóa", "Xóa toàn bộ file khỏi hàng đợi?") != QMessageBox.StandardButton.Yes:
            return
        self.queue_items.clear()
        self.preview_panel.bind_item(None)
        self._refresh_queue_table()
        self._update_summary()

    def _on_override_changed(self, item_id: str) -> None:
        self._refresh_queue_table(keep_selected_id=item_id)
        self._update_summary()

    def _on_item_selected(self, item_id: str) -> None:
        item = self._find_item(item_id)
        self.preview_panel.bind_item(item)
        if item is None:
            return
        if item.status == FileStatus.ERROR and item.error_message:
            self.preview_panel.show_message(f"Không thể xem trước:\n{item.error_message}")
            return
        if item.converted_pdf is not None and Path(item.converted_pdf).is_file():
            self.preview_panel.load_pdf(item.converted_pdf)
            return

        # Convert Excel/Word/Image in background and reuse cache for printing later
        if self._preview_worker is not None and self._preview_worker.isRunning():
            self._pending_preview_item_id = item.id
            self.preview_panel.show_loading("Đang chờ chuyển đổi bản xem trước…")
            return
        self._start_preview_worker(item)

    def _start_preview_worker(self, item: QueueItem) -> None:
        self._pending_preview_item_id = None
        self.preview_panel.show_loading("Đang chuyển đổi nền để xem trước…")
        worker = SinglePreviewWorker(item, self.converter, self._current_conv_options())
        worker.preview_ready.connect(self._on_preview_ready)
        worker.preview_failed.connect(self._on_preview_failed)
        self._preview_worker = worker
        worker.start()

    def _run_pending_preview_if_needed(self) -> None:
        pending_id = self._pending_preview_item_id
        self._pending_preview_item_id = None
        if not pending_id or pending_id != self.queue_panel.current_item_id():
            return
        pending_item = self._find_item(pending_id)
        if pending_item is None:
            return
        if pending_item.converted_pdf is not None and Path(pending_item.converted_pdf).is_file():
            self.preview_panel.load_pdf(pending_item.converted_pdf)
            return
        self._start_preview_worker(pending_item)

    def _on_preview_ready(self, item_id: str, pdf_path: str, pages: int) -> None:
        item = self._find_item(item_id)
        if item is not None:
            item.converted_pdf = Path(pdf_path)
            item.source_page_count = pages
            if item.status in (FileStatus.PENDING, FileStatus.CONVERTING):
                item.status = FileStatus.READY
            self._refresh_queue_table(keep_selected_id=self.queue_panel.current_item_id())
            self._update_summary()
        if self.queue_panel.current_item_id() == item_id:
            self.preview_panel.load_pdf(Path(pdf_path))
        self._run_pending_preview_if_needed()

    def _on_preview_failed(self, item_id: str, err_msg: str) -> None:
        if self.queue_panel.current_item_id() == item_id:
            self.preview_panel.show_message(f"Không tạo được xem trước:\n{err_msg}")
        self._run_pending_preview_if_needed()

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        self.print_btn.setEnabled(not busy)
        self.add_files_btn.setEnabled(not busy)
        self.add_folder_btn.setEnabled(not busy)
        self.pause_btn.setEnabled(busy)
        self.cancel_btn.setEnabled(busy)
        if not busy:
            self._pause_event.clear()
            self.pause_btn.setText("⏸ Tạm dừng")

    def _on_toggle_pause(self) -> None:
        if not self._is_busy:
            return
        if self._pause_event.is_set():
            self._pause_event.clear()
            self.pause_btn.setText("⏸ Tạm dừng")
            logger.info("Đã tiếp tục tiến trình in.")
        else:
            self._pause_event.set()
            self.pause_btn.setText("▶ Tiếp tục")
            logger.info("Đã tạm dừng tiến trình in.")

    def _on_cancel(self) -> None:
        if not self._is_busy:
            return
        self._cancel_event.set()
        self._pause_event.clear()
        logger.warning("Người dùng đã bấm Hủy tiến trình in.")

    def _on_retry_failed(self) -> None:
        failed = [it for it in self.queue_items if it.status == FileStatus.ERROR]
        if not failed:
            return
        for it in self.queue_items:
            it.checked = it.status == FileStatus.ERROR
            if it.checked:
                it.status = FileStatus.PENDING
                it.error_message = ""
                it.converted_pdf = None
        self._refresh_queue_table()
        self._update_summary()
        self._on_start_print()

    def _on_start_print(self) -> None:
        if self._is_busy:
            return
        self.settings_panel.apply_to_settings(self.settings)
        self._sync_settings_snapshot()
        save_settings(self.settings, self.paths.settings_file)

        if not self.settings.printer_name:
            QMessageBox.warning(self, "Chưa chọn máy in", "Vui lòng chọn máy in đích ở cột Cấu hình bên phải.")
            return

        checked = [it for it in self.queue_items if it.checked]
        if not checked:
            QMessageBox.warning(self, "Chưa chọn file", "Vui lòng tick chọn ít nhất 1 file để in.")
            return

        self._cancel_event.clear()
        self._pause_event.clear()
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Đang kiểm tra trước (pre-flight)…")

        worker = PreflightConvertWorker(
            checked,
            self.converter,
            self._current_conv_options(),
            self._cancel_event,
        )
        worker.item_status_changed.connect(self._on_preflight_item_status)
        worker.progress_changed.connect(self._on_worker_progress)
        worker.finished_preflight.connect(self._on_preflight_finished)
        self._preflight_worker = worker
        worker.start()

    def _on_preflight_item_status(self, item_id: str, status_val: str, pages: int, pdf_path: str, err: str) -> None:
        it = self._find_item(item_id)
        if it is None:
            return
        it.status = FileStatus(status_val)
        if pages > 0:
            it.source_page_count = pages
        if pdf_path:
            it.converted_pdf = Path(pdf_path)
        it.error_message = err
        self._refresh_queue_table(keep_selected_id=self.queue_panel.current_item_id())

    def _on_worker_progress(self, current: int, total: int, text: str) -> None:
        pct = int(round((current / max(1, total)) * 100))
        self.progress_bar.setValue(pct)
        self.progress_bar.setFormat(f"{pct}% — {text}")

    def _on_preflight_finished(self, ready_ids: list, failed_ids: list, cancelled: bool) -> None:
        self._update_summary()
        if cancelled:
            self._set_busy(False)
            self.progress_bar.setFormat("Đã hủy ở bước kiểm tra")
            return

        if not ready_ids:
            self._set_busy(False)
            self.progress_bar.setFormat("Không có file hợp lệ")
            QMessageBox.critical(
                self,
                "Không thể in",
                "Tất cả file đã chọn đều bị lỗi chuyển đổi/kiểm tra. Hãy rê chuột vào trạng thái 'Lỗi' để xem lý do.",
            )
            return

        if failed_ids:
            failed_lines = []
            for fid in failed_ids[:8]:
                it = self._find_item(fid)
                if it:
                    failed_lines.append(f"• {it.path.name}: {it.error_message}")
            if len(failed_ids) > 8:
                failed_lines.append(f"… và {len(failed_ids) - 8} file lỗi khác.")
            msg = (
                f"Phát hiện {len(failed_ids)} file bị lỗi:\n\n"
                + "\n".join(failed_lines)
                + f"\n\nBạn có muốn IN {len(ready_ids)} file hợp lệ (bỏ qua file lỗi) hay Hủy để kiểm tra?"
            )
            reply = QMessageBox.question(
                self,
                "Có file lỗi trước khi in",
                msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self._set_busy(False)
                self.progress_bar.setFormat("Đã hủy để kiểm tra file lỗi")
                return

        ready_items = [it for it in self.queue_items if it.id in set(ready_ids)]
        try:
            with tempfile.TemporaryDirectory(prefix="fp_est_") as tmp_dir:
                plan = build_batch_plan(ready_items, self.settings, Path(tmp_dir))
        except BatchPlanError as exc:
            self._set_busy(False)
            QMessageBox.warning(self, "Thông số trang không hợp lệ", str(exc))
            self.progress_bar.setFormat("Lỗi thông số trang")
            return

        if plan.total_logical_pages > self.settings.page_warn_threshold:
            confirm = QMessageBox.question(
                self,
                "Xác nhận in số lượng lớn",
                f"Tổng cộng {plan.total_files} file với {plan.total_logical_pages} trang nội dung\n"
                f"(ước tính ~{plan.estimated_physical_sheets} tờ giấy, {plan.total_blank_pages} trang trắng chèn 2 mặt)\n"
                f"sẽ được gửi tới máy in:\n\n    {self.settings.printer_name}\n\n"
                "Bạn có chắc chắn muốn bắt đầu in?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                self._set_busy(False)
                self.progress_bar.setFormat("Đã hủy xác nhận in")
                return

        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Đang gửi lệnh ra máy in…")
        worker = PrintDispatchWorker(
            ready_items,
            self._get_settings_snapshot(),
            self._backend_provider,
            self._pause_event,
            self._cancel_event,
        )
        worker.subjob_progress.connect(self._on_worker_progress)
        worker.items_printing.connect(self._on_items_printing)
        worker.items_done.connect(self._on_items_done)
        worker.items_failed.connect(self._on_items_failed)
        worker.finished_print.connect(self._on_print_finished)
        self._print_worker = worker
        worker.start()

    def _on_items_printing(self, item_ids: list) -> None:
        id_set = set(item_ids)
        for it in self.queue_items:
            if it.id in id_set:
                it.status = FileStatus.PRINTING
        self._refresh_queue_table(keep_selected_id=self.queue_panel.current_item_id())

    def _on_items_done(self, item_ids: list) -> None:
        id_set = set(item_ids)
        for it in self.queue_items:
            if it.id in id_set:
                it.status = FileStatus.DONE
        self._refresh_queue_table(keep_selected_id=self.queue_panel.current_item_id())

    def _on_items_failed(self, item_ids: list, err: str) -> None:
        id_set = set(item_ids)
        for it in self.queue_items:
            if it.id in id_set:
                it.status = FileStatus.ERROR
                it.error_message = err
        self._refresh_queue_table(keep_selected_id=self.queue_panel.current_item_id())

    def _on_print_finished(self, ok_count: int, fail_count: int, cancelled: bool) -> None:
        self._set_busy(False)
        if cancelled:
            self.progress_bar.setFormat(f"Đã hủy (đã gửi {ok_count} file)")
        elif fail_count == 0:
            self.progress_bar.setValue(100)
            self.progress_bar.setFormat(f"Hoàn tất! Đã gửi in {ok_count} file")
        else:
            self.progress_bar.setFormat(f"Xong: {ok_count} thành công, {fail_count} lỗi")
            QMessageBox.warning(
                self,
                "Hoàn tất có lỗi",
                f"Đã gửi in thành công {ok_count} file, nhưng có {fail_count} file bị lỗi.\n"
                "Bạn có thể bấm '↻ In lại file lỗi' hoặc '🐞 Xuất gói lỗi ZIP' để kiểm tra.",
            )

    def _on_open_watch_dialog(self) -> None:
        is_running = self._watch_thread is not None and self._watch_thread.isRunning()
        dlg = WatchFolderDialog(
            folder_path=self.settings.watch_folder_path,
            recursive=self.settings.watch_recursive,
            debounce_seconds=self.settings.watch_debounce_seconds,
            is_running=is_running,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.action_result == "stop":
            self.stop_watch_folder()
            return
        folder, rec, debounce = dlg.values()
        self.settings.watch_folder_path = folder
        self.settings.watch_recursive = rec
        self.settings.watch_debounce_seconds = debounce
        self._sync_settings_snapshot()
        save_settings(self.settings, self.paths.settings_file)
        self.start_watch_folder(Path(folder), recursive=rec, debounce_seconds=debounce)

    def start_watch_folder(self, watch_dir: Path, recursive: bool = False, debounce_seconds: float = 2.5) -> None:
        self.stop_watch_folder()
        processor = WatchFolderProcessor(
            watch_dir=watch_dir,
            settings_provider=self._get_settings_snapshot,
            converter=self.converter,
            backend_provider=self._backend_provider,
            recursive=recursive,
            debounce_seconds=debounce_seconds,
        )
        thread = WatchFolderThread(processor)
        thread.watch_event.connect(self._on_watch_event)
        self._watch_thread = thread
        thread.start()
        self.watch_btn.setText("👁 Watch Folder: BẬT")
        self.watch_btn.setObjectName("watchActiveBtn")
        self.watch_btn.style().unpolish(self.watch_btn)
        self.watch_btn.style().polish(self.watch_btn)

    def stop_watch_folder(self) -> None:
        if self._watch_thread is not None:
            self._watch_thread.stop()
            self._watch_thread.wait(3000)
            self._watch_thread = None
        self.watch_btn.setText("👁 Watch Folder: TẮT")
        self.watch_btn.setObjectName("")
        self.watch_btn.style().unpolish(self.watch_btn)
        self.watch_btn.style().polish(self.watch_btn)

    def _on_watch_event(self, ev: WatchEvent) -> None:
        if self._tray is not None:
            icon = QSystemTrayIcon.MessageIcon.Information if ev.success else QSystemTrayIcon.MessageIcon.Warning
            title = "FastPrint Watch Folder — Đã in" if ev.success else "FastPrint Watch Folder — Lỗi"
            self._tray.showMessage(title, ev.message, icon, 4000)

    def _on_open_logs_dir(self) -> None:
        self.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.paths.logs_dir)))

    def export_diagnostics_to(self, output_zip: Path) -> Path:
        extra = {
            "queue_count": len(self.queue_items),
            "watch_running": bool(self._watch_thread is not None and self._watch_thread.isRunning()),
        }
        return export_diagnostic_bundle(output_zip, self.paths, extra_info=extra)

    def _on_export_diag_zip(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = str(self.paths.data_dir / f"FastPrint_Debug_{stamp}.zip")
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu gói chẩn đoán lỗi (ZIP)",
            default_name,
            "ZIP Archive (*.zip)",
        )
        if not target:
            return
        try:
            out = self.export_diagnostics_to(Path(target))
            QMessageBox.information(
                self,
                "Đã xuất gói chẩn đoán lỗi",
                f"Đã lưu file:\n{out}\n\nHãy gửi file ZIP này kèm mô tả lỗi để kỹ thuật viên kiểm tra và fix bug nhanh nhất.",
            )
        except Exception as exc:
            logger.exception("Không xuất được gói lỗi ZIP: %s", exc)
            QMessageBox.critical(self, "Lỗi xuất ZIP", f"Không thể xuất gói chẩn đoán:\n{exc}")

    def _on_open_help(self) -> None:
        guide = locate_user_guide(self.paths)
        if guide is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide)))
        else:
            QMessageBox.information(
                self,
                "Hướng dẫn sử dụng",
                "Không tìm thấy file HUONG_DAN_SU_DUNG.txt bên cạnh ứng dụng.",
            )

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            not self._force_quit
            and self._watch_thread is not None
            and self._watch_thread.isRunning()
            and self._tray is not None
        ):
            event.ignore()
            self.hide()
            self._tray.showMessage(
                APP_NAME,
                "Watch Folder vẫn đang chạy nền. Nhấn đúp biểu tượng ở khay hệ thống để mở lại hoặc chọn 'Thoát hẳn'.",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
            return
        self._shutdown()
        event.accept()
        app = QApplication.instance()
        if app is not None and not self._enable_tray:
            pass
        elif app is not None:
            app.quit()

    def force_close(self) -> None:
        self._force_quit = True
        self._shutdown()
        self.close()
        app = QApplication.instance()
        if app is not None and self._enable_tray:
            app.quit()

    def _shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._cancel_event.set()
        self._pause_event.clear()
        self.stop_watch_folder()
        for w in (self._preview_worker, self._preflight_worker, self._print_worker):
            if w is not None and w.isRunning():
                w.wait(2000)
        self.preview_panel.cleanup()
        save_settings(self.settings, self.paths.settings_file)
        if self._tray is not None:
            self._tray.hide()
