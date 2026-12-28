# -*- coding: utf-8 -*-
"""Unit tests for all 5 speed optimizations in FastPrint v2.0.3."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image
from pypdf import PdfReader

from fastprint.batch_planner import build_batch_plan
from fastprint.converter import (
    ConversionOptions,
    DocumentConverter,
    _apply_excel_sheet_selection_and_export,
)
from fastprint.models import (
    ColorMode,
    DispatchMode,
    DuplexMode,
    ExcelSheetMode,
    FileStatus,
    FileType,
    HardwarePrintProfile,
    OrientationMode,
    PageRangeMode,
    PaperSize,
    PrintSettings,
    PrintSubJob,
    QueueItem,
    ScaleMode,
)
from fastprint.paths import AppPaths, get_app_paths
from fastprint.print_engine import (
    PdfDirectRawBackend,
    PrintJobResult,
    build_pjl_pdf_payload,
    is_virtual_printer,
    select_print_backend,
)
from fastprint.webui.bridge import FastPrintApi, _bounded_excel_page_to
from tests.conftest import make_pdf


def test_excel_print_communication_and_fast_export_kwargs(tmp_path: Path):
    comm_history: list[bool] = []
    export_kwargs: list[dict] = []

    class _FakeApp:
        PrintCommunication = True

        def __setattr__(self, name, value):
            if name == "PrintCommunication":
                comm_history.append(bool(value))
            super().__setattr__(name, value)

    class _FakePageSetup:
        pass

    class _FakeSheet:
        def __init__(self, name: str):
            self.Name = name
            self.Visible = -1
            self.PageSetup = _FakePageSetup()
            self.UsedRange = SimpleNamespace(
                Rows=SimpleNamespace(Count=10),
                Columns=SimpleNamespace(Count=8),
                Width=900,
                Height=400,
                Value2="data",
            )
            self.Shapes = SimpleNamespace(Count=0)

        def Select(self, Replace=True):
            pass

        def ExportAsFixedFormat(self, **kwargs):
            export_kwargs.append(kwargs)
            make_pdf(Path(kwargs["Filename"]), page_count=1)

    class _FakeWorkbook:
        def __init__(self):
            self.Application = _FakeApp()
            self.Worksheets = [_FakeSheet("S1")]
            self.ActiveSheet = self.Worksheets[0]

    wb = _FakeWorkbook()
    out_pdf = tmp_path / "fast_xl.pdf"
    opts = ConversionOptions(
        excel_auto_fit=True,
        excel_sheet_mode=ExcelSheetMode.ALL_VISIBLE,
        excel_fast_export=True,
        excel_page_from=1,
        excel_page_to=2,
    )
    _apply_excel_sheet_selection_and_export(wb, out_pdf, opts)
    assert comm_history == [False, True]
    assert len(export_kwargs) == 1
    kw = export_kwargs[0]
    assert kw["Type"] == 0
    assert kw["Quality"] == 1
    assert kw["IncludeDocProperties"] is False
    assert kw["OpenAfterPublish"] is False
    assert kw["From"] == 1
    assert kw["To"] == 2
    assert out_pdf.is_file()


def test_excel_export_falls_back_to_two_arg_signature(tmp_path: Path):
    calls: list[tuple[int, str]] = []

    class _LegacyTarget:
        def ExportAsFixedFormat(self, fmt, out_path):
            calls.append((fmt, out_path))
            make_pdf(Path(out_path), page_count=1)

    class _LegacySheet:
        Name = "S1"
        Visible = -1
        UsedRange = SimpleNamespace(
            Rows=SimpleNamespace(Count=3),
            Columns=SimpleNamespace(Count=3),
            Width=300,
            Height=300,
            Value2="x",
        )
        Shapes = SimpleNamespace(Count=0)

        def Select(self, Replace=True):
            pass

    class _LegacyWb:
        def __init__(self):
            self.Worksheets = [_LegacySheet()]
            self.ActiveSheet = self.Worksheets[0]
            self._target = _LegacyTarget()

        def ExportAsFixedFormat(self, fmt, out_path):
            self._target.ExportAsFixedFormat(fmt, out_path)

    out_pdf = tmp_path / "legacy_xl.pdf"
    _apply_excel_sheet_selection_and_export(_LegacyWb(), out_pdf, ConversionOptions(excel_fast_export=True))
    assert len(calls) == 1
    assert calls[0][0] == 0
    assert out_pdf.is_file()


def test_image_200dpi_and_cache_keys(tmp_path: Path):
    img = tmp_path / "photo.png"
    Image.new("RGB", (800, 1200), (100, 150, 200)).save(img)
    conv = DocumentConverter(tmp_path / "cache")
    opts = ConversionOptions(image_paper_size=PaperSize.A4, image_orientation=OrientationMode.PORTRAIT)
    res = conv.convert(img, FileType.IMAGE, opts)
    assert res.page_count == 1
    reader = PdfReader(str(res.pdf_path))
    box = reader.pages[0].mediabox
    # 200 DPI A4 portrait -> 595.4 x 842.0 pt
    assert 590 <= float(box.width) <= 600
    assert 836 <= float(box.height) <= 848
    assert opts.cache_key_suffix(FileType.IMAGE).startswith("img2:")

    opts_fast = ConversionOptions(excel_fast_export=True, excel_page_from=1, excel_page_to=3)
    opts_std = ConversionOptions(excel_fast_export=False)
    assert opts_fast.cache_key_suffix(FileType.EXCEL) != opts_std.cache_key_suffix(FileType.EXCEL)
    assert ":p=1-3" in opts_fast.cache_key_suffix(FileType.EXCEL)


def test_batch_planner_zero_copy_fast_path_for_single_merged_file(tmp_path: Path):
    src = make_pdf(tmp_path / "single.pdf", page_count=4)
    item = QueueItem(
        id="i1",
        path=src,
        file_type=FileType.PDF,
        checked=True,
        status=FileStatus.READY,
        converted_pdf=src,
        source_page_count=4,
    )
    out_dir = tmp_path / "out"
    plan = build_batch_plan(
        [item],
        PrintSettings(dispatch_mode=DispatchMode.MERGED, copies=2, cover_sheet=False, duplex=DuplexMode.SIMPLEX),
        out_dir,
    )
    assert len(plan.sub_jobs) == 1
    sj = plan.sub_jobs[0]
    assert sj.pdf_path == src
    assert sj.engine_copies == 2
    assert list(out_dir.glob("subjob_*.pdf")) == []


def test_pdf_direct_raw_pjl_and_fallbacks(tmp_path: Path):
    assert is_virtual_printer("Microsoft Print to PDF", "PORTPROMPT:", "Microsoft Print To PDF") is True
    assert is_virtual_printer("Fax", "SHRFAX:", "Microsoft Shared Fax Driver") is True
    assert is_virtual_printer("Foxit PhantomPDF Printer", "FOXIT_PDF:", "Foxit Driver") is True
    assert is_virtual_printer("mayin-shipping", "10.4.6.251", "Canon Generic Plus PS3") is False

    hw = HardwarePrintProfile(
        paper_size=PaperSize.A4,
        duplex=DuplexMode.DUPLEX_LONG,
        orientation=OrientationMode.AUTO,
        scale=ScaleMode.FIT,
        color=ColorMode.MONOCHROME,
    )
    payload = build_pjl_pdf_payload(b"%PDF-1.4\n%%EOF", hw, copies=3, job_name='HD "01"\n')
    assert b"@PJL SET QTY=3" in payload
    assert b"@PJL SET DUPLEX=ON" in payload
    assert b"@PJL SET BINDING=LONGEDGE" in payload
    assert b"@PJL SET PAPER=A4" in payload
    assert b"@PJL SET RENDERMODE=GRAYSCALE" in payload
    assert b"@PJL ENTER LANGUAGE=PDF" in payload
    assert b"%PDF-1.4\n%%EOF" in payload
    assert b"@PJL EOJ" in payload

    pdf = make_pdf(tmp_path / "raw.pdf", page_count=1)
    sj = PrintSubJob(
        index=0,
        pdf_path=pdf,
        hardware=hw,
        engine_copies=2,
        source_item_ids=["1"],
        total_pdf_pages=1,
        blank_pages_added=0,
        label="raw.pdf",
    )

    fallback_calls: list[str] = []
    raw_calls: list[tuple[str, str, int]] = []

    class _FakeFallback:
        name = "SumatraPDF"

        def print_subjob(self, sub_job, printer_name, timeout_sec=300.0):
            fallback_calls.append(printer_name)
            return PrintJobResult(sub_job.index, self.name, True, 1.0)

    # 1. Real network printer -> RAW path
    b_raw = PdfDirectRawBackend(
        fallback_backend=_FakeFallback(),
        raw_sender=lambda p, d, data: raw_calls.append((p, d, len(data))),
        printer_meta_lookup=lambda p: ("10.4.6.251", "Canon Generic Plus PS3"),
    )
    res_raw = b_raw.print_subjob(sj, "mayin-shipping")
    assert res_raw.engine_name == "PDF-Direct-RAW"
    assert len(raw_calls) == 1
    assert len(fallback_calls) == 0

    # 2. Virtual printer -> fallback path
    b_virt = PdfDirectRawBackend(
        fallback_backend=_FakeFallback(),
        raw_sender=lambda p, d, data: raw_calls.append((p, d, len(data))),
        printer_meta_lookup=lambda p: ("PORTPROMPT:", "Microsoft Print To PDF"),
    )
    res_virt = b_virt.print_subjob(sj, "Microsoft Print to PDF")
    assert res_virt.engine_name == "SumatraPDF"
    assert len(fallback_calls) == 1

    # 3. RAW error -> fallback path
    def _boom(p, d, data):
        raise RuntimeError("RAW rejected")

    b_err = PdfDirectRawBackend(
        fallback_backend=_FakeFallback(),
        raw_sender=_boom,
        printer_meta_lookup=lambda p: ("10.4.6.251", "HP LaserJet"),
    )
    res_err = b_err.print_subjob(sj, "hp-lan")
    assert res_err.engine_name == "SumatraPDF"
    assert len(fallback_calls) == 2

    # 4. Factory selection
    paths = AppPaths(tmp_path / "a", tmp_path / "b", tmp_path / "d", tmp_path / "d/l", tmp_path / "d/c", tmp_path / "d/s.json")
    for d in (paths.app_dir, paths.bundle_dir, paths.data_dir, paths.logs_dir, paths.cache_dir):
        d.mkdir(parents=True, exist_ok=True)
    selected = select_print_backend(paths, preferred="pdf_direct")
    assert isinstance(selected, PdfDirectRawBackend)


def test_settings_and_bounded_excel_page_range():
    s = PrintSettings.from_dict({
        "excel_fast_export": False,
        "pipeline_print": False,
        "print_engine": "pdf_direct",
    })
    assert s.excel_fast_export is False
    assert s.pipeline_print is False
    assert s.print_engine == "pdf_direct"
    assert PrintSettings.from_dict({"print_engine": "invalid_xyz"}).print_engine == "auto"

    assert _bounded_excel_page_to(PageRangeMode.FIRST, "") == 1
    assert _bounded_excel_page_to(PageRangeMode.ALL, "") is None
    assert _bounded_excel_page_to(PageRangeMode.CUSTOM, "1-3, 5") == 5
    assert _bounded_excel_page_to(PageRangeMode.CUSTOM, "2-") is None
    assert _bounded_excel_page_to(PageRangeMode.CUSTOM, "bad") is None


def test_api_skips_reprobe_and_pipelines_in_order(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    done_event = threading.Event()
    events: list[tuple[str, dict]] = []

    def _emit(name, payload):
        events.append((name, payload))
        if name == "batchComplete":
            done_event.set()

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=False)
    p1 = make_pdf(tmp_path / "doc1.pdf", page_count=2)
    p2 = make_pdf(tmp_path / "doc2.pdf", page_count=3)

    api.add_paths([str(p1), str(p2)], recursive=False)
    # Wait briefly for background PDF probe
    deadline = time.time() + 5.0
    while time.time() < deadline:
        st = api.get_state()
        if all(x["source_page_count"] for x in st["items"]):
            break
        time.sleep(0.05)

    api.update_settings({
        "printer_name": "Fake Printer",
        "pipeline_print": True,
        "dispatch_mode": "per_file",
    })

    dispatched: list[str] = []

    class _MockBackend:
        name = "Mock"

        def print_subjob(self, sub_job, printer_name, timeout_sec=300.0):
            dispatched.append(sub_job.label)
            return PrintJobResult(sub_job.index, self.name, True, 1.0)

    with (
        patch("fastprint.webui.bridge.select_print_backend", return_value=_MockBackend()),
        patch.object(api.converter, "convert_pdf_check", side_effect=AssertionError("Should NOT re-probe already ready PDF!")),
    ):
        assert api.start_print() is True
        assert done_event.wait(timeout=5.0)

    assert dispatched == ["doc1.pdf", "doc2.pdf"]
    bc = [payload for name, payload in events if name == "batchComplete"][-1]
    assert bc["success_count"] == 2
    assert bc["failed_count"] == 0
    assert bc["cancelled"] is False


def test_default_print_dispatches_single_atomic_job_even_over_12_files_and_25_pages(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    done_event = threading.Event()
    events: list[tuple[str, dict]] = []

    def _emit(name, payload):
        events.append((name, payload))
        if name == "batchComplete":
            done_event.set()

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=False, enable_bg_preconvert=False)
    try:
        pdfs = [make_pdf(tmp_path / f"f_{i:02d}.pdf", page_count=2) for i in range(15)]
        api.add_paths([str(p) for p in pdfs], recursive=False)
        deadline = time.time() + 5.0
        while time.time() < deadline:
            st = api.get_state()
            if all(x["source_page_count"] == 2 for x in st["items"]):
                break
            time.sleep(0.05)

        api.update_settings({"printer_name": "Shared Office Printer", "page_warn_threshold": 500})
        assert api.settings.pipeline_print is False

        dispatched = []

        class _MockBackend:
            name = "Mock"

            def print_subjob(self, sub_job, printer_name, timeout_sec=300.0):
                dispatched.append(sub_job)
                return PrintJobResult(sub_job.index, self.name, True, 1.0)

        with patch("fastprint.webui.bridge.select_print_backend", return_value=_MockBackend()):
            assert api.start_print() is True
            assert done_event.wait(timeout=10.0)

        assert len(dispatched) == 1
        assert len(dispatched[0].source_item_ids) == 15
        # 1 cover sheet + 1 duplex blank padding + 30 content pages = 32
        assert dispatched[0].total_pdf_pages == 32
        assert dispatched[0].blank_pages_added == 1
        bc = [payload for name, payload in events if name == "batchComplete"][-1]
        assert bc["success_count"] == 15
        assert bc["failed_count"] == 0
    finally:
        api.shutdown()


def test_background_preconvert_reuses_cached_results_on_print(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    done_event = threading.Event()
    events: list[tuple[str, dict]] = []

    def _emit(name, payload):
        events.append((name, payload))
        if name == "batchComplete":
            done_event.set()

    api = FastPrintApi(
        paths=paths,
        emitter=_emit,
        defer_startup_probe=False,
        enable_bg_preconvert=True,
        preconvert_debounce_s=0.05,
    )
    try:
        img = tmp_path / "photo.png"
        Image.new("RGB", (200, 150), (240, 240, 250)).save(img)
        xl = tmp_path / "sheet.xlsx"
        xl.write_bytes(b"fake-xlsx")
        wd = tmp_path / "doc.docx"
        wd.write_bytes(b"fake-docx")

        convert_calls: list[str] = []
        calls_lock = threading.Lock()
        real_convert = api.converter.convert

        class _FakeOffice:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def abort(self):
                return None

        def _fake_convert(src, file_type, options, session=None, password=None, password_candidates=None):
            if file_type in (FileType.EXCEL, FileType.WORD):
                with calls_lock:
                    convert_calls.append(Path(src).name)
                cache_path = api.converter._compute_cache_path(Path(src), file_type, options)
                make_pdf(cache_path, page_count=1)
                from fastprint.converter import ConversionResult

                return ConversionResult(Path(src), cache_path, 1, from_cache=False, elapsed_ms=1.0)
            with calls_lock:
                convert_calls.append(Path(src).name)
            return real_convert(src, file_type, options, session=session, password=password, password_candidates=password_candidates)

        with (
            patch.object(api.converter, "create_office_session", return_value=_FakeOffice()),
            patch.object(api.converter, "convert", side_effect=_fake_convert),
        ):
            api.add_paths([str(img), str(xl), str(wd)], recursive=False)
            deadline = time.time() + 5.0
            while time.time() < deadline:
                st = api.get_state()
                if all(it["status"] == "ready" for it in st["items"]):
                    break
                time.sleep(0.05)

            assert all(it["status"] == "ready" for it in api.get_state()["items"])
            assert sorted(convert_calls) == ["doc.docx", "photo.png", "sheet.xlsx"]

            api.update_settings({"printer_name": "Shared LAN Printer"})
            convert_calls.clear()

            dispatched = []

            class _MockBackend:
                name = "Mock"

                def print_subjob(self, sub_job, printer_name, timeout_sec=300.0):
                    dispatched.append(sub_job)
                    return PrintJobResult(sub_job.index, self.name, True, 1.0)

            with patch("fastprint.webui.bridge.select_print_backend", return_value=_MockBackend()):
                assert api.start_print() is True
                assert done_event.wait(timeout=5.0)

            assert convert_calls == []
            assert len(dispatched) == 1
            assert len(dispatched[0].source_item_ids) == 3
    finally:
        api.shutdown()


def test_print_converts_excel_and_word_in_parallel(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    done_event = threading.Event()
    events: list[tuple[str, dict]] = []

    def _emit(name, payload):
        events.append((name, payload))
        if name == "batchComplete":
            done_event.set()

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=False, enable_bg_preconvert=False)
    try:
        xl = tmp_path / "a.xlsx"
        xl.write_bytes(b"fake-xlsx")
        wd = tmp_path / "b.docx"
        wd.write_bytes(b"fake-docx")
        api.add_paths([str(xl), str(wd)], recursive=False)
        api.update_settings({"printer_name": "Shared LAN Printer"})

        barrier = threading.Barrier(2, timeout=3.0)
        both_concurrent = False

        class _FakeOffice:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def abort(self):
                return None

        def _fake_convert(src, file_type, options, session=None, password=None, password_candidates=None):
            nonlocal both_concurrent
            # If Excel and Word ran sequentially, this barrier would time out!
            barrier.wait()
            both_concurrent = True
            cache_path = api.converter._compute_cache_path(Path(src), file_type, options)
            make_pdf(cache_path, page_count=1)
            from fastprint.converter import ConversionResult

            return ConversionResult(Path(src), cache_path, 1, from_cache=False, elapsed_ms=1.0)

        dispatched = []

        class _MockBackend:
            name = "Mock"

            def print_subjob(self, sub_job, printer_name, timeout_sec=300.0):
                dispatched.append(sub_job)
                return PrintJobResult(sub_job.index, self.name, True, 1.0)

        with (
            patch.object(api.converter, "create_office_session", return_value=_FakeOffice()),
            patch.object(api.converter, "convert", side_effect=_fake_convert),
            patch("fastprint.webui.bridge.select_print_backend", return_value=_MockBackend()),
        ):
            assert api.start_print() is True
            assert done_event.wait(timeout=5.0)

        assert both_concurrent is True
        assert len(dispatched) == 1
        assert len(dispatched[0].source_item_ids) == 2
    finally:
        api.shutdown()
