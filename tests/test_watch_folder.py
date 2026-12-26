# -*- coding: utf-8 -*-
from pathlib import Path

from fastprint.converter import DocumentConverter
from fastprint.models import PrintSettings
from fastprint.print_engine import PrintEngineError, PrintJobResult
from fastprint.watch_folder import WATCH_DONE_DIR, WATCH_ERROR_DIR, WatchFolderProcessor, safe_move_file
from tests.conftest import make_pdf


class _FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class _FakeBackend:
    name = "FakeBackend"

    def __init__(self, fail_on_substring: str = ""):
        self.printed: list[str] = []
        self.fail_on_substring = fail_on_substring

    def print_subjob(self, sub_job, printer_name: str, timeout_sec: float = 300.0) -> PrintJobResult:
        if self.fail_on_substring and self.fail_on_substring in sub_job.label:
            raise PrintEngineError("Máy in giả lập bị lỗi")
        self.printed.append(f"{printer_name}:{sub_job.label}")
        return PrintJobResult(
            sub_job_index=sub_job.index,
            engine_name=self.name,
            success=True,
            elapsed_ms=10.0,
        )


def test_watch_folder_debounce_and_reset_on_change(tmp_path: Path):
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    clock = _FakeClock()
    backend = _FakeBackend()
    conv = DocumentConverter(tmp_path / "cache")
    settings = PrintSettings(printer_name="HP Office")

    proc = WatchFolderProcessor(
        watch_dir=watch_dir,
        settings_provider=lambda: settings,
        converter=conv,
        backend_provider=lambda: backend,
        recursive=True,
        debounce_seconds=2.5,
        clock=clock,
    )

    f = make_pdf(watch_dir / "order1.pdf", 1)
    assert proc.poll_once() == []  # t=0.0 detected
    clock.t = 1.5
    # Simulate file still being written by appending content
    f.write_bytes(f.read_bytes() + b"\n%grow\n")
    assert proc.poll_once() == []  # timer resets at t=1.5
    clock.t = 3.0  # only 1.5s since last change
    assert proc.poll_once() == []
    clock.t = 4.1  # 2.6s since last change -> ready!
    events = proc.poll_once()
    assert len(events) == 1
    assert events[0].success is True
    assert len(backend.printed) == 1
    assert (watch_dir / WATCH_DONE_DIR / "order1.pdf").is_file()
    assert not f.exists()

    # Subsequent recursive poll MUST NOT re-print Da_In/order1.pdf!
    clock.t = 20.0
    assert proc.poll_once() == []
    assert len(backend.printed) == 1


def test_watch_folder_collision_and_ignored_temp_files(tmp_path: Path):
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    (watch_dir / "~$temp.xlsx").write_bytes(b"lock")
    clock = _FakeClock()
    backend = _FakeBackend()
    conv = DocumentConverter(tmp_path / "cache")
    settings = PrintSettings(printer_name="HP Office")

    proc = WatchFolderProcessor(
        watch_dir=watch_dir,
        settings_provider=lambda: settings,
        converter=conv,
        backend_provider=lambda: backend,
        recursive=True,
        debounce_seconds=1.0,
        clock=clock,
    )

    # First copy
    make_pdf(watch_dir / "dup.pdf", 1)
    proc.poll_once()
    clock.t = 2.0
    proc.poll_once()

    # Second copy with identical filename
    make_pdf(watch_dir / "dup.pdf", 1)
    proc.poll_once()
    clock.t = 4.0
    events = proc.poll_once()
    assert len(events) == 1 and events[0].success is True

    done_files = sorted(p.name for p in (watch_dir / WATCH_DONE_DIR).iterdir())
    assert len(done_files) == 2
    assert "dup.pdf" in done_files


def test_watch_folder_routes_errors_to_loi_with_error_txt(tmp_path: Path):
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    bad = watch_dir / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    good = make_pdf(watch_dir / "good.pdf", 1)

    clock = _FakeClock()
    backend = _FakeBackend()
    conv = DocumentConverter(tmp_path / "cache")
    settings = PrintSettings(printer_name="HP Office")

    proc = WatchFolderProcessor(
        watch_dir=watch_dir,
        settings_provider=lambda: settings,
        converter=conv,
        backend_provider=lambda: backend,
        recursive=True,
        debounce_seconds=1.0,
        clock=clock,
    )

    proc.poll_once()
    clock.t = 2.0
    events = proc.poll_once()
    assert len(events) == 2
    assert any(not e.success for e in events)
    assert any(e.success for e in events)

    loi_dir = watch_dir / WATCH_ERROR_DIR
    assert (loi_dir / "bad.pdf").is_file()
    err_txts = list(loi_dir.glob("bad*.error.txt"))
    assert len(err_txts) == 1
    assert "PDF" in err_txts[0].read_text(encoding="utf-8")
    assert (watch_dir / WATCH_DONE_DIR / "good.pdf").is_file()


def test_safe_move_file_unique_suffix(tmp_path: Path):
    dest = tmp_path / "dest"
    s1 = tmp_path / "a.txt"
    s1.write_text("1", encoding="utf-8")
    m1 = safe_move_file(s1, dest)
    assert m1 == dest / "a.txt"

    s2 = tmp_path / "a.txt"
    s2.write_text("2", encoding="utf-8")
    m2 = safe_move_file(s2, dest)
    assert m2 != m1
    assert m2.exists() and m1.exists()


def test_watch_folder_batches_multiple_files_into_single_print_job(tmp_path: Path):
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    clock = _FakeClock()
    backend = _FakeBackend()
    conv = DocumentConverter(tmp_path / "cache")
    settings = PrintSettings(printer_name="Shared Office Printer")

    proc = WatchFolderProcessor(
        watch_dir=watch_dir,
        settings_provider=lambda: settings,
        converter=conv,
        backend_provider=lambda: backend,
        recursive=True,
        debounce_seconds=2.0,
        clock=clock,
    )

    make_pdf(watch_dir / "doc_b.pdf", 1)
    make_pdf(watch_dir / "doc_a.pdf", 2)
    assert proc.poll_once() == []

    # Staggered arrival before the first two finish stabilizing -> keep waiting for whole drop
    clock.t = 1.5
    make_pdf(watch_dir / "doc_c.pdf", 1)
    assert proc.poll_once() == []

    # At t=2.5, doc_a & doc_b are stable (2.5s), but doc_c is only 1.0s old -> wait for quiet window!
    clock.t = 2.5
    assert proc.poll_once() == []
    assert len(backend.printed) == 0

    # At t=3.6, doc_a, doc_b, and doc_c are all stable -> 1 merged print job!
    clock.t = 3.6
    events = proc.poll_once()
    assert len(events) == 3
    assert all(e.success for e in events)
    assert len(backend.printed) == 1
    assert "3 file" in backend.printed[0]
    done_names = sorted(p.name for p in (watch_dir / WATCH_DONE_DIR).iterdir())
    assert done_names == ["doc_a.pdf", "doc_b.pdf", "doc_c.pdf"]
    assert [e.source_path.name for e in events] == ["doc_a.pdf", "doc_b.pdf", "doc_c.pdf"]
