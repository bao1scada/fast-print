# -*- coding: utf-8 -*-
"""Lập kế hoạch lô in: gộp PDF theo cụm phần cứng liên tiếp, chèn trang trắng 2 mặt và tách trang."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from pypdf import PdfReader, PdfWriter

from fastprint.cover_pages import render_batch_cover_pdf
from fastprint.models import (
    BatchPlan,
    DispatchMode,
    DuplexMode,
    EffectiveItemConfig,
    FileStatus,
    PrintSettings,
    PrintSubJob,
    QueueItem,
    resolve_effective_config,
)
from fastprint.page_ranges import PageRangeError, parse_page_range
from fastprint.pdf_fast import fast_pdf_info, fast_pdf_merge, fast_pdf_non_blank_indices

logger = logging.getLogger("fastprint.planner")


class BatchPlanError(ValueError):
    """Lỗi khi lập kế hoạch in cho lô tài liệu."""


@dataclass
class _ResolvedEntry:
    item: QueueItem
    effective: EffectiveItemConfig
    selected_pages: list[int]
    total_source_pages: int


def _read_page_count(pdf_path: Path) -> int:
    count, pwd_req = fast_pdf_info(pdf_path)
    if pwd_req:
        reader = PdfReader(str(pdf_path))
        reader.decrypt("")
        return len(reader.pages)
    return count


def _write_merged_run(
    entries: list[_ResolvedEntry],
    subjob_index: int,
    output_dir: Path,
    duplex_blank_padding: bool,
    cover_pdf: Path | None = None,
) -> PrintSubJob:
    hw = entries[0].effective.hardware

    # Zero-copy fast path: single full-page document that doesn't need inter-copy duplex blank padding or cover sheet
    if len(entries) == 1 and cover_pdf is None:
        entry = entries[0]
        is_full_identity = entry.selected_pages == list(range(entry.total_source_pages))
        needs_copy_padding = (
            entry.effective.copies > 1
            and hw.duplex != DuplexMode.SIMPLEX
            and duplex_blank_padding
            and (len(entry.selected_pages) % 2 == 1)
        )
        if is_full_identity and not needs_copy_padding:
            return PrintSubJob(
                index=subjob_index,
                pdf_path=Path(entry.item.converted_pdf),
                hardware=hw,
                engine_copies=entry.effective.copies,
                source_item_ids=[entry.item.id],
                total_pdf_pages=len(entry.selected_pages),
                blank_pages_added=0,
                label=entry.item.path.name,
            )

    # Flatten (entry, copy_idx) so we know precisely when another copy/document follows
    expanded: list[_ResolvedEntry] = []
    for entry in entries:
        for _ in range(entry.effective.copies):
            expanded.append(entry)

    ops: list[tuple[Path, list[int], bool]] = []
    if cover_pdf is not None:
        add_cover_blank = hw.duplex != DuplexMode.SIMPLEX and duplex_blank_padding
        ops.append((Path(cover_pdf), [0], add_cover_blank))
    for pos, entry in enumerate(expanded):
        is_last_copy = pos == len(expanded) - 1
        add_blank = (
            hw.duplex != DuplexMode.SIMPLEX
            and duplex_blank_padding
            and (len(entry.selected_pages) % 2 == 1)
            and not is_last_copy
        )
        ops.append((Path(entry.item.converted_pdf), entry.selected_pages, add_blank))

    out_pdf = Path(output_dir) / f"subjob_{subjob_index:03d}.pdf"
    total_pdf_pages, blank_pages_added = fast_pdf_merge(ops, out_pdf)

    source_ids = [e.item.id for e in entries]
    if len(entries) == 1:
        label = entries[0].item.path.name
    else:
        label = f"Cụm {subjob_index + 1} ({len(entries)} file)"

    return PrintSubJob(
        index=subjob_index,
        pdf_path=out_pdf,
        hardware=hw,
        engine_copies=1,  # Copies are already expanded inside merged PDF — NEVER multiply twice!
        source_item_ids=source_ids,
        total_pdf_pages=total_pdf_pages,
        blank_pages_added=blank_pages_added,
        label=label,
    )


def _write_single_entry(
    entry: _ResolvedEntry,
    subjob_index: int,
    output_dir: Path,
) -> PrintSubJob:
    src_pdf = Path(entry.item.converted_pdf)
    is_full_identity = entry.selected_pages == list(range(entry.total_source_pages))

    if is_full_identity:
        out_pdf = src_pdf
    else:
        out_pdf = Path(output_dir) / f"file_{subjob_index:03d}.pdf"
        fast_pdf_merge([(src_pdf, entry.selected_pages, False)], out_pdf)

    return PrintSubJob(
        index=subjob_index,
        pdf_path=out_pdf,
        hardware=entry.effective.hardware,
        engine_copies=entry.effective.copies,
        source_item_ids=[entry.item.id],
        total_pdf_pages=len(entry.selected_pages),
        blank_pages_added=0,
        label=entry.item.path.name,
    )


def estimate_item_logical_pages(item: QueueItem, global_settings: PrintSettings) -> int | None:
    """Ước tính nhanh số trang in thực tế của 1 dòng (để hiển thị trước khi bấm In)."""
    if not item.source_page_count or item.source_page_count <= 0:
        return None
    effective = resolve_effective_config(global_settings, item.override)
    try:
        pages = parse_page_range(
            effective.page_range_mode,
            effective.page_range_custom,
            item.source_page_count,
        )
    except PageRangeError:
        return None
    return len(pages) * effective.copies


def build_batch_plan(
    items: Sequence[QueueItem],
    global_settings: PrintSettings,
    output_dir: Path,
) -> BatchPlan:
    """Tạo BatchPlan hoàn chỉnh từ các item đã tick và sẵn sàng PDF."""
    eligible = [
        it for it in items
        if it.checked and it.converted_pdf is not None and it.status != FileStatus.ERROR
    ]
    if not eligible:
        raise BatchPlanError("Không có tài liệu hợp lệ nào được chọn để in.")

    entries: list[_ResolvedEntry] = []
    total_logical_pages = 0
    for it in eligible:
        src_pdf = Path(it.converted_pdf)
        if not src_pdf.is_file():
            raise BatchPlanError(f"Không tìm thấy PDF tạm của '{it.path.name}'.")
        total_src = it.source_page_count if (it.source_page_count and it.source_page_count > 0) else _read_page_count(src_pdf)
        effective = resolve_effective_config(global_settings, it.override)
        try:
            selected = parse_page_range(
                effective.page_range_mode,
                effective.page_range_custom,
                total_src,
                reverse=global_settings.reverse_order,
            )
        except PageRangeError as exc:
            raise BatchPlanError(f"Khoảng trang không hợp lệ ở '{it.path.name}': {exc}") from exc
        if global_settings.skip_blank_pages:
            selected = fast_pdf_non_blank_indices(src_pdf, selected)
        entries.append(
            _ResolvedEntry(
                item=it,
                effective=effective,
                selected_pages=selected,
                total_source_pages=total_src,
            )
        )
        total_logical_pages += len(selected) * effective.copies

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sub_jobs: list[PrintSubJob] = []

    if global_settings.dispatch_mode == DispatchMode.MERGED:
        # Partition consecutive runs with identical HardwarePrintProfile preserving exact order!
        max_per_job = max(0, int(getattr(global_settings, "max_pages_per_job", 0) or 0))
        runs: list[list[_ResolvedEntry]] = []
        run_pages: list[int] = []
        for entry in entries:
            entry_pages = len(entry.selected_pages) * entry.effective.copies
            same_hw = bool(runs and runs[-1][0].effective.hardware == entry.effective.hardware)
            exceeds_cap = bool(max_per_job > 0 and runs and (run_pages[-1] + entry_pages) > max_per_job)
            if same_hw and not exceeds_cap:
                runs[-1].append(entry)
                run_pages[-1] += entry_pages
            else:
                runs.append([entry])
                run_pages.append(entry_pages)

        cover_path: Path | None = None
        if getattr(global_settings, "cover_sheet", False) and runs:
            first_hw = runs[0][0].effective.hardware
            duplex_labels = {
                DuplexMode.SIMPLEX: "1 mặt",
                DuplexMode.DUPLEX_LONG: "2 mặt (lật cạnh dài)",
                DuplexMode.DUPLEX_SHORT: "2 mặt (lật cạnh ngắn)",
            }
            est_content_sheets = (
                math.ceil(total_logical_pages / 2)
                if first_hw.duplex != DuplexMode.SIMPLEX
                else total_logical_pages
            )
            cover_path = render_batch_cover_pdf(
                out_dir / "cover_sheet.pdf",
                paper_size=first_hw.paper_size,
                printer_name=global_settings.printer_name,
                file_names=[e.item.path.name for e in entries],
                total_logical_pages=total_logical_pages,
                estimated_sheets=est_content_sheets + 1,
                duplex_label=duplex_labels.get(first_hw.duplex, ""),
            )

        for idx, run in enumerate(runs):
            sub_jobs.append(
                _write_merged_run(
                    run,
                    subjob_index=idx,
                    output_dir=out_dir,
                    duplex_blank_padding=global_settings.duplex_blank_padding,
                    cover_pdf=(cover_path if idx == 0 else None),
                )
            )
    else:
        for idx, entry in enumerate(entries):
            sub_jobs.append(_write_single_entry(entry, subjob_index=idx, output_dir=out_dir))

    total_pdf_pages = sum(j.total_pdf_pages for j in sub_jobs)
    total_blank_pages = sum(j.blank_pages_added for j in sub_jobs)
    estimated_sheets = 0
    for j in sub_jobs:
        per_copy = (
            math.ceil(j.total_pdf_pages / 2)
            if j.hardware.duplex != DuplexMode.SIMPLEX
            else j.total_pdf_pages
        )
        estimated_sheets += per_copy * j.engine_copies

    plan = BatchPlan(
        sub_jobs=sub_jobs,
        total_files=len(entries),
        total_logical_pages=total_logical_pages,
        total_pdf_pages=total_pdf_pages,
        total_blank_pages=total_blank_pages,
        estimated_physical_sheets=estimated_sheets,
    )
    logger.info(
        "Lập kế hoạch in (%s): %d file -> %d lệnh in | %d trang nội dung | %d trang trắng chèn | ~%d tờ giấy",
        global_settings.dispatch_mode.value,
        plan.total_files,
        len(plan.sub_jobs),
        plan.total_logical_pages,
        plan.total_blank_pages,
        plan.estimated_physical_sheets,
    )
    return plan
