# -*- coding: utf-8 -*-
from pathlib import Path

from pypdf import PdfReader

from fastprint.batch_planner import build_batch_plan
from fastprint.models import (
    DispatchMode,
    DuplexMode,
    FileOverride,
    FileStatus,
    FileType,
    PageRangeMode,
    PaperSize,
    PrintSettings,
    QueueItem,
)
from tests.conftest import make_pdf


def _item(item_id: str, pdf_path: Path, pages: int, override: FileOverride | None = None) -> QueueItem:
    return QueueItem(
        id=item_id,
        path=pdf_path,
        file_type=FileType.PDF,
        checked=True,
        status=FileStatus.READY,
        converted_pdf=pdf_path,
        source_page_count=pages,
        override=override or FileOverride(),
    )


def test_merged_simplex_homogeneous(tmp_path: Path):
    f1 = make_pdf(tmp_path / "a.pdf", 2)
    f2 = make_pdf(tmp_path / "b.pdf", 3)
    plan = build_batch_plan(
        [_item("1", f1, 2), _item("2", f2, 3)],
        PrintSettings(dispatch_mode=DispatchMode.MERGED, duplex=DuplexMode.SIMPLEX, cover_sheet=False),
        tmp_path / "out",
    )
    assert len(plan.sub_jobs) == 1
    job = plan.sub_jobs[0]
    assert job.engine_copies == 1
    assert job.total_pdf_pages == 5
    assert job.blank_pages_added == 0
    assert plan.estimated_physical_sheets == 5
    assert len(PdfReader(str(job.pdf_path)).pages) == 5


def test_merged_duplex_pads_odd_pages_between_docs(tmp_path: Path):
    f1 = make_pdf(tmp_path / "d1.pdf", 3)
    f2 = make_pdf(tmp_path / "d2.pdf", 2)
    f3 = make_pdf(tmp_path / "d3.pdf", 1)
    plan = build_batch_plan(
        [_item("1", f1, 3), _item("2", f2, 2), _item("3", f3, 1)],
        PrintSettings(dispatch_mode=DispatchMode.MERGED, duplex=DuplexMode.DUPLEX_LONG, duplex_blank_padding=True, cover_sheet=False),
        tmp_path / "out",
    )
    assert len(plan.sub_jobs) == 1
    job = plan.sub_jobs[0]
    # 3 + BLANK + 2 + 1 = 7 pages (no trailing blank after last doc)
    assert job.total_pdf_pages == 7
    assert job.blank_pages_added == 1
    assert plan.total_logical_pages == 6
    assert plan.estimated_physical_sheets == 4  # ceil(7/2)


def test_merged_duplex_odd_page_multi_copy_no_bleed_no_double_multiply(tmp_path: Path):
    f1 = make_pdf(tmp_path / "odd3.pdf", 3)
    plan = build_batch_plan(
        [_item("1", f1, 3)],
        PrintSettings(
            dispatch_mode=DispatchMode.MERGED,
            duplex=DuplexMode.DUPLEX_LONG,
            copies=2,
            duplex_blank_padding=True,
            cover_sheet=False,
        ),
        tmp_path / "out",
    )
    assert len(plan.sub_jobs) == 1
    job = plan.sub_jobs[0]
    # [p1, p2, p3, BLANK, p1, p2, p3] = 7 pages, engine_copies MUST be 1!
    assert job.total_pdf_pages == 7
    assert job.blank_pages_added == 1
    assert job.engine_copies == 1
    assert plan.total_logical_pages == 6
    assert len(PdfReader(str(job.pdf_path)).pages) == 7


def test_merged_mixed_hardware_overrides_preserve_exact_order(tmp_path: Path):
    f1 = make_pdf(tmp_path / "1.pdf", 1)
    f2 = make_pdf(tmp_path / "2.pdf", 1)
    f3 = make_pdf(tmp_path / "3.pdf", 1)
    f4 = make_pdf(tmp_path / "4.pdf", 1)
    items = [
        _item("1", f1, 1),
        _item("2", f2, 1),
        _item("3", f3, 1, FileOverride(paper_size=PaperSize.A5)),
        _item("4", f4, 1),
    ]
    plan = build_batch_plan(items, PrintSettings(dispatch_mode=DispatchMode.MERGED, paper_size=PaperSize.A4, cover_sheet=False), tmp_path / "out")
    assert len(plan.sub_jobs) == 3
    assert plan.sub_jobs[0].source_item_ids == ["1", "2"]
    assert plan.sub_jobs[0].hardware.paper_size == PaperSize.A4
    assert plan.sub_jobs[1].source_item_ids == ["3"]
    assert plan.sub_jobs[1].hardware.paper_size == PaperSize.A5
    assert plan.sub_jobs[2].source_item_ids == ["4"]
    assert plan.sub_jobs[2].hardware.paper_size == PaperSize.A4


def test_merged_copies_and_range_override_stays_single_subjob(tmp_path: Path):
    f1 = make_pdf(tmp_path / "r1.pdf", 4)
    f2 = make_pdf(tmp_path / "r2.pdf", 2)
    items = [
        _item("1", f1, 4, FileOverride(page_range_mode=PageRangeMode.CUSTOM, page_range_custom="1, 3", copies=3)),
        _item("2", f2, 2),
    ]
    plan = build_batch_plan(items, PrintSettings(dispatch_mode=DispatchMode.MERGED, duplex=DuplexMode.SIMPLEX, cover_sheet=False), tmp_path / "out")
    assert len(plan.sub_jobs) == 1
    assert plan.sub_jobs[0].total_pdf_pages == 2 * 3 + 2  # 8
    assert plan.sub_jobs[0].engine_copies == 1


def test_per_file_mode_slices_and_uses_engine_copies(tmp_path: Path):
    f1 = make_pdf(tmp_path / "p1.pdf", 5)
    f2 = make_pdf(tmp_path / "p2.pdf", 2)
    items = [
        _item("1", f1, 5, FileOverride(page_range_mode=PageRangeMode.CUSTOM, page_range_custom="2-4", copies=3)),
        _item("2", f2, 2),
    ]
    plan = build_batch_plan(items, PrintSettings(dispatch_mode=DispatchMode.PER_FILE, duplex=DuplexMode.SIMPLEX, cover_sheet=False), tmp_path / "out")
    assert len(plan.sub_jobs) == 2
    assert plan.sub_jobs[0].total_pdf_pages == 3
    assert plan.sub_jobs[0].engine_copies == 3
    assert plan.sub_jobs[1].total_pdf_pages == 2
    assert plan.sub_jobs[1].engine_copies == 1
    assert plan.total_logical_pages == 11


def test_duplex_without_padding_inserts_no_blanks(tmp_path: Path):
    f1 = make_pdf(tmp_path / "x1.pdf", 3)
    f2 = make_pdf(tmp_path / "x2.pdf", 1)
    plan = build_batch_plan(
        [_item("1", f1, 3), _item("2", f2, 1)],
        PrintSettings(dispatch_mode=DispatchMode.MERGED, duplex=DuplexMode.DUPLEX_LONG, duplex_blank_padding=False, cover_sheet=False),
        tmp_path / "out",
    )
    assert plan.sub_jobs[0].blank_pages_added == 0
    assert plan.sub_jobs[0].total_pdf_pages == 4
