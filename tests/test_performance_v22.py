# -*- coding: utf-8 -*-
"""Bộ kiểm thử toàn diện cho các nâng cấp hiệu năng & độ mượt FastPrint v2.2.0."""
from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter

from fastprint.batch_planner import build_batch_plan
from fastprint.converter import ConversionOptions, DocumentConverter, WarmOfficePool
from fastprint.models import (
    ColorMode,
    DispatchMode,
    DuplexMode,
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
from fastprint.page_ranges import PageRangeError, parse_page_range
from fastprint.paths import get_app_paths, to_long_path
from fastprint.pdf_fast import (
    PdfFastPasswordError,
    fast_pdf_decrypt_to_file,
    fast_pdf_info,
    fast_pdf_merge,
    fast_pdf_non_blank_indices,
    fast_pdf_split_odd_even,
)
from fastprint.print_engine import (
    PdfDirectRawBackend,
    PrintJobResult,
    build_pjl_pdf_payload,
    build_sumatra_print_settings,
    select_print_backend,
)
from fastprint.settings import atomic_write_text
from fastprint.sheet_preview import (
    clear_preview_cache,
    prefetch_pdf_sheet_preview,
    render_image_sheet_preview,
    render_pdf_sheet_preview,
)
from fastprint.webui.bridge import FastPrintApi
from fastprint.webui.window import UiEventBus


def _make_pdf(path: Path, pages: int = 3, password: str | None = None, size: tuple[float, float] = (595.28, 841.89)) -> Path:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=size[0], height=size[1])
    if password:
        w.encrypt(password)
    with open(path, "wb") as f:
        w.write(f)
    return path


def _make_content_plus_blank_pdf(path: Path) -> Path:
    """Trang 1 có hình vẽ đen (không trắng), trang 2 trắng hoàn toàn, trang 3 có chữ/khối đen."""
    p1 = Image.new("RGB", (400, 560), (255, 255, 255))
    d1 = ImageDraw.Draw(p1)
    d1.rectangle([40, 40, 360, 220], fill=(10, 10, 10))

    p2 = Image.new("RGB", (400, 560), (255, 255, 255))

    p3 = Image.new("RGB", (400, 560), (255, 255, 255))
    d3 = ImageDraw.Draw(p3)
    d3.ellipse([100, 100, 300, 300], fill=(0, 0, 0))

    p1.save(path, format="PDF", save_all=True, append_images=[p2, p3])
    return path


def test_pdf_fast_info_merge_split_decrypt_and_threads(tmp_path: Path):
    p1 = _make_pdf(tmp_path / "a.pdf", pages=3)
    p2 = _make_pdf(tmp_path / "b.pdf", pages=2)
    enc = _make_pdf(tmp_path / "enc.pdf", pages=2, password="pw42")

    assert fast_pdf_info(p1) == (3, False)
    assert fast_pdf_info(enc) == (0, True)
    assert fast_pdf_info(enc, password="pw42") == (2, False)

    # Decrypt
    dec_out = tmp_path / "dec.pdf"
    with pytest.raises(PdfFastPasswordError):
        fast_pdf_decrypt_to_file(enc, "wrong", dec_out)
    assert fast_pdf_decrypt_to_file(enc, "pw42", dec_out) == 2
    assert fast_pdf_info(dec_out) == (2, False)

    # Merge with duplex blank pad
    merged = tmp_path / "merged.pdf"
    total_pg, blanks = fast_pdf_merge([(p1, [0, 1, 2], True), (p2, [0, 1], False)], merged)
    assert (total_pg, blanks) == (6, 1)
    assert len(PdfReader(str(merged)).pages) == 6

    # Odd/even split (even reversed)
    odd_p, even_p = fast_pdf_split_odd_even(merged, tmp_path / "split")
    assert len(PdfReader(str(odd_p)).pages) == 3
    assert even_p is not None and len(PdfReader(str(even_p)).pages) == 3

    # Thread-safety stress test across concurrent PDFium readers
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(fast_pdf_info, p1) for _ in range(30)]
        assert all(f.result() == (3, False) for f in futs)


def test_pdf_fast_skip_blank_pages(tmp_path: Path):
    mixed = _make_content_plus_blank_pdf(tmp_path / "mixed.pdf")
    kept = fast_pdf_non_blank_indices(mixed, [0, 1, 2])
    assert kept == [0, 2]

    all_blank = _make_pdf(tmp_path / "all_blank.pdf", pages=3)
    assert fast_pdf_non_blank_indices(all_blank, [0, 1, 2]) == [0]

    item = QueueItem(
        id="m1",
        path=mixed,
        file_type=FileType.PDF,
        checked=True,
        status=FileStatus.READY,
        converted_pdf=mixed,
        source_page_count=3,
    )
    plan = build_batch_plan(
        [item],
        PrintSettings(dispatch_mode=DispatchMode.MERGED, skip_blank_pages=True, cover_sheet=False),
        tmp_path / "out",
    )
    assert plan.sub_jobs[0].total_pdf_pages == 2


def test_decrypted_pdf_never_persisted_in_cache_dir(tmp_path: Path):
    enc = _make_pdf(tmp_path / "payroll.pdf", pages=2, password="secret")
    cache_dir = tmp_path / "cache"
    conv = DocumentConverter(cache_dir, use_warm_pool=False)
    unlocked_path, count = conv.convert_pdf_check(enc, password="secret")
    assert count == 2
    assert unlocked_path.is_file()
    assert cache_dir not in unlocked_path.parents
    assert list(cache_dir.glob("*.pdf")) == []

    conv.cleanup_session_unlocks()
    assert not unlocked_path.exists()


def test_warm_office_pool_priority_reuse_and_auto_heal(tmp_path: Path):
    created = 0
    order: list[str] = []
    first_call_gate = threading.Event()
    release_gate = threading.Event()
    priorities_seen: list[bool] = []

    class _FakeOffice:
        def __init__(self):
            nonlocal created
            created += 1
            self.idx = created
            self.closed = False
            self.aborted = False

        def set_priority(self, below_normal: bool) -> None:
            priorities_seen.append(below_normal)

        def convert_excel_to_pdf(self, src: Path, dest_pdf: Path, options: ConversionOptions) -> None:
            name = src.name
            order.append(name)
            if name == "bg1.xlsx":
                first_call_gate.set()
                release_gate.wait(timeout=3.0)
            if name == "boom.xlsx" and self.idx == 1:
                raise RuntimeError("RPC server is unavailable (0x800706BA)")
            _make_pdf(dest_pdf, pages=1)

        def convert_word_to_pdf(self, src: Path, dest_pdf: Path) -> None:
            _make_pdf(dest_pdf, pages=1)

        def abort(self) -> None:
            self.aborted = True

        def close(self) -> None:
            self.closed = True

    pool = WarmOfficePool(session_factory=_FakeOffice, idle_timeout_s=30.0, max_jobs=10)
    try:
        bg1 = tmp_path / "bg1.xlsx"
        bg2 = tmp_path / "bg2.xlsx"
        urgent = tmp_path / "urgent.xlsx"
        boom = tmp_path / "boom.xlsx"
        for p in (bg1, bg2, urgent, boom):
            p.write_bytes(b"x")

        t_bg1 = threading.Thread(target=pool.convert_excel, args=(bg1, tmp_path / "o1.pdf", ConversionOptions(), 10))
        t_bg1.start()
        assert first_call_gate.wait(timeout=2.0)

        t_bg2 = threading.Thread(target=pool.convert_excel, args=(bg2, tmp_path / "o2.pdf", ConversionOptions(), 10))
        t_urg = threading.Thread(target=pool.convert_excel, args=(urgent, tmp_path / "o3.pdf", ConversionOptions(), 0))
        t_bg2.start()
        time.sleep(0.05)
        t_urg.start()
        time.sleep(0.05)
        release_gate.set()

        t_bg1.join(timeout=3.0)
        t_bg2.join(timeout=3.0)
        t_urg.join(timeout=3.0)

        # Priority 0 (urgent) must preempt Priority 10 (bg2)
        assert order[0] == "bg1.xlsx"
        assert order[1] == "urgent.xlsx"
        assert order[2] == "bg2.xlsx"
        assert created == 1  # Reused same warm session!
        assert True in priorities_seen and False in priorities_seen

        # Auto-heal on RPC disconnect
        pool.convert_excel(boom, tmp_path / "o4.pdf", ConversionOptions(), priority=0)
        assert created == 2
        assert (tmp_path / "o4.pdf").is_file()
    finally:
        pool.shutdown()


def test_converter_inflight_dedup(tmp_path: Path):
    img = tmp_path / "huge.png"
    Image.new("RGB", (300, 300), (100, 120, 140)).save(img)
    conv = DocumentConverter(tmp_path / "cache", use_warm_pool=False)
    calls = 0
    real_fn = conv.convert_image_to_pdf

    def _counting_img(*args, **kwargs):
        nonlocal calls
        calls += 1
        time.sleep(0.15)
        return real_fn(*args, **kwargs)

    conv.convert_image_to_pdf = _counting_img  # type: ignore[method-assign]
    opts = ConversionOptions()
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(conv.convert, img, FileType.IMAGE, opts) for _ in range(4)]
        results = [f.result() for f in futs]
    assert calls == 1
    assert all(r.page_count == 1 for r in results)


def test_sheet_preview_adaptive_format_image_lru_and_tiff_seek(tmp_path: Path):
    clear_preview_cache()
    pdf = _make_pdf(tmp_path / "multi.pdf", pages=4)

    # Thumbnail <=600 uses fast PNG
    thumb = render_pdf_sheet_preview(pdf, page_index=1, max_px=380)
    assert thumb["data_url"].startswith("data:image/png;base64,")

    # High-res modal >600 uses fast compact JPEG
    modal = render_pdf_sheet_preview(pdf, page_index=1, max_px=1200)
    assert modal["data_url"].startswith("data:image/jpeg;base64,")

    # Prefetch next page
    prefetch_pdf_sheet_preview(pdf, page_index=2, max_px=380)
    time.sleep(0.15)
    t0 = time.perf_counter()
    p2 = render_pdf_sheet_preview(pdf, page_index=2, max_px=380)
    assert p2["page_index"] == 2
    assert (time.perf_counter() - t0) < 0.05

    # Multi-page TIFF seek + LRU cache
    tiff = tmp_path / "scan.tiff"
    frames = [Image.new("RGB", (200, 300), (c, 50, 50)) for c in (20, 120, 220)]
    frames[0].save(tiff, save_all=True, append_images=frames[1:])
    r1 = render_image_sheet_preview(tiff, page_index=3, paper_size=PaperSize.A3, scale_mode=ScaleMode.SHRINK, max_px=320)
    assert r1["page_count"] == 3 and r1["page_index"] == 3 and r1["width_mm"] == 297.0
    r2 = render_image_sheet_preview(tiff, page_index=3, paper_size=PaperSize.A3, scale_mode=ScaleMode.SHRINK, max_px=320)
    assert r2["data_url"] == r1["data_url"]


def test_page_ranges_odd_even_reverse_and_max_pages_per_job(tmp_path: Path):
    assert parse_page_range(PageRangeMode.ODD, "", 5) == [0, 2, 4]
    assert parse_page_range(PageRangeMode.EVEN, "", 5) == [1, 3]
    assert parse_page_range(PageRangeMode.ALL, "", 4, reverse=True) == [3, 2, 1, 0]
    assert parse_page_range(PageRangeMode.CUSTOM, "1-3", 5, reverse=True) == [2, 1, 0]
    with pytest.raises(PageRangeError):
        parse_page_range(PageRangeMode.EVEN, "", 1)

    f1 = _make_pdf(tmp_path / "d1.pdf", pages=4)
    f2 = _make_pdf(tmp_path / "d2.pdf", pages=4)
    f3 = _make_pdf(tmp_path / "d3.pdf", pages=3)
    items = [
        QueueItem(id=str(i), path=p, file_type=FileType.PDF, checked=True, status=FileStatus.READY, converted_pdf=p, source_page_count=n)
        for i, (p, n) in enumerate([(f1, 4), (f2, 4), (f3, 3)])
    ]
    plan = build_batch_plan(
        items,
        PrintSettings(dispatch_mode=DispatchMode.MERGED, max_pages_per_job=6, cover_sheet=False, duplex=DuplexMode.SIMPLEX),
        tmp_path / "out",
    )
    assert len(plan.sub_jobs) == 3  # 4, 4, 3 split because 4+4 > 6 and 4+3 > 6
    assert plan.total_pdf_pages == 11


def test_sumatra_and_pjl_new_options():
    hw = HardwarePrintProfile(
        paper_size=PaperSize.A3,
        duplex=DuplexMode.SIMPLEX,
        orientation=OrientationMode.AUTO,
        scale=ScaleMode.SHRINK,
        color=ColorMode.MONOCHROME,
        paper_bin="Tray 2",
    )
    tokens = build_sumatra_print_settings(hw, copies=2).split(",")
    assert "shrink" in tokens
    assert "paper=A3" in tokens
    assert "bin=Tray 2" in tokens
    assert "2x" in tokens

    payload = build_pjl_pdf_payload(b"%PDF", hw, copies=1, job_name="A3Job")
    assert b"@PJL SET PAPER=A3" in payload
    assert b'@PJL SET MEDIATRAY="Tray 2"' in payload

    hw_l = HardwarePrintProfile(PaperSize.LETTER, DuplexMode.SIMPLEX, OrientationMode.AUTO, ScaleMode.FIT, ColorMode.COLOR)
    assert "paper=letter" in build_sumatra_print_settings(hw_l, copies=1).split(",")


def test_ui_event_bus_coalescing_batching_and_ordering():
    received: list[tuple[str, object]] = []
    bus = UiEventBus(dispatch=lambda name, payload: received.append((name, payload)), flush_interval_s=0.04, max_log_batch=20)
    try:
        for i in range(100):
            bus.emit("state", {"seq": i})
            bus.emit("progress", {"done": i})
            bus.emit("logLine", {"level": "INFO", "message": f"log-{i}"})
        bus.emit("statusPatched", {"items": [{"id": "a", "status": "converting"}], "preconverting_count": 2})
        bus.emit("statusPatched", {"items": [{"id": "a", "status": "ready", "source_page_count": 5}], "preconverting_count": 0})
        bus.emit("batchComplete", {"ok": True})
        bus.flush(timeout_s=2.0)

        states = [p for n, p in received if n == "state"]
        progs = [p for n, p in received if n == "progress"]
        batches = [p for n, p in received if n == "logBatch"]
        status_p = [p for n, p in received if n == "statusPatched"]
        assert len(states) <= 3 and states[-1] == {"seq": 99}
        assert len(progs) <= 3 and progs[-1] == {"done": 99}
        assert len(batches) >= 1 and all(isinstance(b, list) for b in batches)
        assert len(status_p) == 1 and status_p[0]["items"][0]["status"] == "ready"
        assert status_p[0]["items"][0]["source_page_count"] == 5
        assert any(n == "batchComplete" for n, _ in received)
    finally:
        bus.close()


def test_atomic_write_and_long_path_and_async_queue_load(tmp_path: Path):
    target = tmp_path / "atomic.json"
    atomic_write_text(target, '{"ok": true}')
    assert target.read_text(encoding="utf-8") == '{"ok": true}'

    short = to_long_path(r"C:\a\b.pdf")
    assert short == r"C:\a\b.pdf"
    long_local = r"C:\\" + ("a" * 260) + r"\doc.pdf"
    long_unc = r"\\server\share\\" + ("b" * 260) + r"\doc.pdf"
    if sys.platform.startswith("win"):
        assert to_long_path(long_local).startswith("\\\\?\\")
        assert to_long_path(long_unc).startswith("\\\\?\\UNC\\")
    else:
        assert to_long_path(long_local) == long_local

    paths = get_app_paths(override_data_dir=tmp_path / "data")
    api = FastPrintApi(paths=paths, defer_startup_probe=True, enable_bg_preconvert=False)
    try:
        p = _make_pdf(tmp_path / "q.pdf", pages=5)
        api.add_paths([str(p)], recursive=False)
        qf = tmp_path / "list.fpqueue.json"
        api.save_queue_to_file(qf)
        api.clear_queue()
        st = api.load_queue_from_file(qf)
        assert st["total_items"] == 1
        # Async probe completes shortly after
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            cur = api.get_state()["items"][0]
            if cur["source_page_count"] == 5:
                break
            time.sleep(0.05)
        assert api.get_state()["items"][0]["source_page_count"] == 5
    finally:
        api.shutdown()


def test_warm_office_pool_parallel_excel_workers(tmp_path: Path):
    created = 0
    created_lock = threading.Lock()
    barrier = threading.Barrier(3, timeout=3.0)
    sessions_seen: list[object] = []

    class _FakeParallelOffice:
        def __init__(self) -> None:
            nonlocal created
            with created_lock:
                created += 1
                self.idx = created
                sessions_seen.append(self)
            self.aborted = False
            self.closed = False

        def set_priority(self, below_normal: bool) -> None:
            pass

        def convert_excel_to_pdf(self, src: Path, dest_pdf: Path, options: ConversionOptions) -> None:
            if src.name.startswith("p1_"):
                barrier.wait()
            _make_pdf(dest_pdf, pages=1)

        def convert_word_to_pdf(self, src: Path, dest_pdf: Path) -> None:
            _make_pdf(dest_pdf, pages=1)

        def abort(self) -> None:
            self.aborted = True

        def close(self) -> None:
            self.closed = True

    pool = WarmOfficePool(
        session_factory=_FakeParallelOffice,
        idle_timeout_s=30.0,
        max_jobs=10,
        excel_workers=3,
    )
    try:
        wave1 = []
        for i in range(3):
            p = tmp_path / f"p1_{i}.xlsx"
            p.write_bytes(b"x")
            wave1.append(p)

        threads = [
            threading.Thread(
                target=pool.convert_excel,
                args=(p, tmp_path / f"o1_{i}.pdf", ConversionOptions(), 0),
            )
            for i, p in enumerate(wave1)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        assert created == 3
        assert all((tmp_path / f"o1_{i}.pdf").is_file() for i in range(3))

        # Subsequent call reuses one of the warm sessions (no new spawn)
        p2 = tmp_path / "p2_reuse.xlsx"
        p2.write_bytes(b"x")
        pool.convert_excel(p2, tmp_path / "o2.pdf", ConversionOptions(), priority=0)
        assert created == 3
        assert (tmp_path / "o2.pdf").is_file()

        pool.abort_all()
        assert any(s.aborted for s in sessions_seen)
    finally:
        pool.shutdown()
    assert all(s.closed for s in sessions_seen)


def test_excel_export_disables_print_communication(tmp_path: Path):
    from fastprint.converter import _apply_excel_sheet_selection_and_export

    states: list[tuple[str, bool]] = []

    class _FakeApp:
        def __init__(self) -> None:
            self._pc = True

        @property
        def PrintCommunication(self) -> bool:
            return self._pc

        @PrintCommunication.setter
        def PrintCommunication(self, value: bool) -> None:
            self._pc = bool(value)
            states.append(("pc", self._pc))

    class _FakeSheet:
        Visible = -1
        Name = "Sheet1"

        class UsedRange:
            class Rows:
                Count = 5

            class Columns:
                Count = 3

        def Select(self, Replace: bool = True) -> None:
            pass

    class _FakeWorksheets(list):
        @property
        def Count(self) -> int:
            return len(self)

    class _FakeWB:
        def __init__(self, app: _FakeApp) -> None:
            self.Application = app
            self.Worksheets = _FakeWorksheets([_FakeSheet()])

        def ExportAsFixedFormat(self, **kwargs) -> None:
            states.append(("export", self.Application.PrintCommunication))
            Path(kwargs["Filename"]).write_bytes(b"%PDF-1.4")

    app = _FakeApp()
    wb = _FakeWB(app)
    out = tmp_path / "xl_out.pdf"
    _apply_excel_sheet_selection_and_export(wb, out, ConversionOptions(excel_auto_fit=False))
    assert ("pc", False) in states
    assert ("export", False) in states
    assert states[-1] == ("pc", True)


def test_cover_sheet_prepended_inside_single_merged_job_with_duplex_padding(tmp_path: Path):
    f1 = _make_pdf(tmp_path / "bao_cao_1.pdf", pages=3)
    f2 = _make_pdf(tmp_path / "bao_cao_2.pdf", pages=2)
    items = [
        QueueItem(
            id="c1",
            path=f1,
            file_type=FileType.PDF,
            checked=True,
            status=FileStatus.READY,
            converted_pdf=f1,
            source_page_count=3,
        ),
        QueueItem(
            id="c2",
            path=f2,
            file_type=FileType.PDF,
            checked=True,
            status=FileStatus.READY,
            converted_pdf=f2,
            source_page_count=2,
        ),
    ]
    settings = PrintSettings(
        printer_name="Canon Shared LAN",
        dispatch_mode=DispatchMode.MERGED,
        duplex=DuplexMode.DUPLEX_LONG,
        duplex_blank_padding=True,
        cover_sheet=True,
    )
    plan = build_batch_plan(items, settings, tmp_path / "out")
    assert len(plan.sub_jobs) == 1
    sj = plan.sub_jobs[0]
    # [cover(1)] + [blank(1)] + [doc1(3)] + [blank(1)] + [doc2(2)] = 8 pages
    assert sj.total_pdf_pages == 8
    assert sj.blank_pages_added == 2
    assert len(PdfReader(str(sj.pdf_path)).pages) == 8


def test_wait_printer_idle_waits_for_spooler_clear(tmp_path: Path):
    from unittest.mock import patch

    from fastprint.print_engine import PrintJobResult
    from fastprint.printer_discovery import PrinterHealth

    paths = get_app_paths(override_data_dir=tmp_path / "data")
    done_ev = threading.Event()

    def _emit(name, payload):
        if name == "batchComplete":
            done_ev.set()

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=False, enable_bg_preconvert=False)
    try:
        pdf = _make_pdf(tmp_path / "doc.pdf", pages=1)
        api.add_paths([str(pdf)], recursive=False)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if api.get_state()["items"][0]["status"] == "ready":
                break
            time.sleep(0.05)

        api.update_settings({"printer_name": "Shared LAN", "wait_printer_idle": True})
        health_calls = 0

        def _fake_health(_name: str) -> PrinterHealth:
            nonlocal health_calls
            health_calls += 1
            if health_calls <= 2:
                return PrinterHealth(ok=True, status=0, status_text="Đang bận", jobs_in_queue=2, warning="")
            return PrinterHealth(ok=True, status=0, status_text="Sẵn sàng", jobs_in_queue=0, warning="")

        printed_at_call = []

        class _MockBackend:
            name = "Mock"

            def print_subjob(self, sub_job, printer_name, timeout_sec=300.0):
                printed_at_call.append(health_calls)
                return PrintJobResult(sub_job.index, self.name, True, 1.0)

        with (
            patch("fastprint.webui.bridge.get_printer_health", side_effect=_fake_health),
            patch("fastprint.webui.bridge.select_print_backend", return_value=_MockBackend()),
        ):
            assert api.start_print() is True
            assert done_ev.wait(timeout=10.0)

        assert health_calls >= 3
        assert printed_at_call and printed_at_call[0] >= 3
    finally:
        api.shutdown()


def test_settings_excel_workers_cover_sheet_wait_idle_roundtrip(tmp_path: Path):
    from fastprint.settings import load_settings, save_settings

    cfg = tmp_path / "settings.json"
    s = PrintSettings(excel_workers=4, cover_sheet=True, wait_printer_idle=True)
    save_settings(s, cfg)
    reloaded = load_settings(cfg)
    assert reloaded.excel_workers == 4
    assert reloaded.cover_sheet is True
    assert reloaded.wait_printer_idle is True

    assert PrintSettings.from_dict({"excel_workers": 99}).excel_workers == 4
    assert PrintSettings.from_dict({"excel_workers": 0}).excel_workers == 1
