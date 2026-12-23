# -*- coding: utf-8 -*-
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from fastprint.models import ColorMode, DuplexMode, FileType, PaperSize
from fastprint.paths import AppPaths
from fastprint.print_engine import PrintJobResult
from fastprint.printer_discovery import PrinterInfo
from fastprint.settings import load_settings
from tests.conftest import make_pdf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _StubBackend:
    name = "StubBackend"

    def __init__(self):
        self.calls = []

    def print_subjob(self, sub_job, printer_name: str, timeout_sec: float = 300.0) -> PrintJobResult:
        self.calls.append((sub_job.label, printer_name, sub_job.total_pdf_pages))
        return PrintJobResult(sub_job.index, self.name, True, 5.0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_paths(tmp_path: Path) -> AppPaths:
    data = tmp_path / "data"
    logs = data / "logs"
    cache = data / "cache"
    for d in (data, logs, cache):
        d.mkdir(parents=True, exist_ok=True)
    return AppPaths(
        app_dir=tmp_path,
        bundle_dir=tmp_path,
        data_dir=data,
        logs_dir=logs,
        cache_dir=cache,
        settings_file=data / "settings.json",
    )


def test_main_window_queue_preview_override_and_diag_zip(qapp, tmp_path: Path, sample_png_rgba: Path):
    from fastprint.ui.main_window import MainWindow

    paths = _make_paths(tmp_path)
    pdf_a = make_pdf(tmp_path / "TK_10.pdf", 3)
    pdf_b = make_pdf(tmp_path / "TK_2.pdf", 1)
    stub = _StubBackend()

    win = MainWindow(
        paths=paths,
        printer_lister=lambda: [PrinterInfo("Mock Printer LAN", is_default=True)],
        backend_provider=lambda: stub,
        enable_tray=False,
    )
    try:
        win.add_paths([pdf_a, pdf_b, sample_png_rgba], recursive=False)
        qapp.processEvents()

        # Natural sort puts TK_2.pdf before TK_10.pdf
        assert len(win.queue_items) == 3
        assert win.queue_items[0].path.name == "TK_2.pdf"
        assert win.queue_items[1].path.name == "TK_10.pdf"

        # Filter by search text
        win.queue_panel.search_edit.setText("tk_10")
        qapp.processEvents()
        assert win.queue_panel.table.rowCount() == 1
        win.queue_panel.search_edit.clear()
        qapp.processEvents()
        assert win.queue_panel.table.rowCount() == 3

        # Filter by FileType combo (verifies enum roundtrip through Qt UserRole)
        idx_pdf = win.queue_panel.type_filter.findData(FileType.PDF.value)
        win.queue_panel.type_filter.setCurrentIndex(idx_pdf)
        qapp.processEvents()
        assert win.queue_panel.table.rowCount() == 2
        idx_img = win.queue_panel.type_filter.findData(FileType.IMAGE.value)
        win.queue_panel.type_filter.setCurrentIndex(idx_img)
        qapp.processEvents()
        assert win.queue_panel.table.rowCount() == 1
        win.queue_panel.type_filter.setCurrentIndex(0)
        qapp.processEvents()
        assert win.queue_panel.table.rowCount() == 3

        # Select TK_10.pdf (3 pages) -> preview renders pixmap and page label
        win.queue_panel.table.selectRow(1)
        qapp.processEvents()
        assert "1 / 3" in win.preview_panel.page_label.text()
        assert win.preview_panel.image_label.pixmap() is not None
        assert not win.preview_panel.image_label.pixmap().isNull()

        # Apply per-file override (copies=3, paper=A5)
        win.preview_panel.ov_copies_spin.setValue(3)
        win.preview_panel.ov_paper_combo.setCurrentText("A5")
        qapp.processEvents()
        item_10 = win.queue_items[1]
        assert item_10.override.copies == 3
        assert item_10.override.paper_size == PaperSize.A5
        assert "3 bản" in win.queue_panel.table.item(1, 6).text()

        # Reset override clears badge
        win.preview_panel.reset_override_btn.click()
        qapp.processEvents()
        assert item_10.override.has_overrides() is False

        # SettingsPanel enum changes persist cleanly to settings.json
        win.settings_panel.paper_combo.setCurrentIndex(
            win.settings_panel.paper_combo.findData(PaperSize.A5.value)
        )
        win.settings_panel.duplex_combo.setCurrentIndex(
            win.settings_panel.duplex_combo.findData(DuplexMode.DUPLEX_LONG.value)
        )
        win.settings_panel.color_combo.setCurrentIndex(
            win.settings_panel.color_combo.findData(ColorMode.COLOR.value)
        )
        qapp.processEvents()
        saved = load_settings(paths.settings_file)
        assert saved.paper_size == PaperSize.A5
        assert saved.duplex == DuplexMode.DUPLEX_LONG
        assert saved.color == ColorMode.COLOR

        # Export diagnostic ZIP
        zip_path = tmp_path / "debug_bundle.zip"
        win.export_diagnostics_to(zip_path)
        assert zip_path.is_file()
        with zipfile.ZipFile(zip_path, "r") as zf:
            assert "environment_info.json" in zf.namelist()
    finally:
        win.force_close()


def test_main_self_test_cli():
    repo_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, str(repo_root / "main.py"), "--self-test"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    lines = proc.stdout.strip().splitlines()
    assert lines, f"Empty stdout from --self-test; stderr={proc.stderr}"
    report = json.loads(lines[-1])
    assert report["ok"] is True
    assert report["errors"] == []
