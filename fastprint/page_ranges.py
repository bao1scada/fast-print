# -*- coding: utf-8 -*-
"""Phân tích và kiểm tra hợp lệ khoảng trang in (vd: '1-3, 5, 8-')."""
from __future__ import annotations

from fastprint.models import PageRangeMode


class PageRangeError(ValueError):
    """Lỗi cú pháp hoặc phạm vi khoảng trang không hợp lệ."""


def parse_page_range(
    mode: PageRangeMode,
    custom: str,
    total_pages: int,
    reverse: bool = False,
) -> list[int]:
    """Trả về danh sách chỉ số trang 0-based giữ thứ tự xuất hiện đầu tiên và loại trùng."""
    if total_pages <= 0:
        raise PageRangeError("Tài liệu không có trang nào để in.")

    if mode == PageRangeMode.ALL:
        result = list(range(total_pages))
        return list(reversed(result)) if reverse else result

    if mode == PageRangeMode.FIRST:
        return [0]

    if mode == PageRangeMode.ODD:
        result = list(range(0, total_pages, 2))
        return list(reversed(result)) if reverse else result

    if mode == PageRangeMode.EVEN:
        result = list(range(1, total_pages, 2))
        if not result:
            raise PageRangeError("Tài liệu chỉ có 1 trang — không có trang chẵn nào để in.")
        return list(reversed(result)) if reverse else result

    raw = (custom or "").strip()
    if not raw:
        raise PageRangeError("Vui lòng nhập khoảng trang (ví dụ: 1-3, 5).")

    result: list[int] = []
    seen: set[int] = set()

    for token in raw.split(","):
        part = token.strip()
        if not part:
            raise PageRangeError(f"Khoảng trang không hợp lệ: '{raw}'.")

        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2:
                raise PageRangeError(f"Định dạng khoảng trang không hợp lệ: '{part}'.")
            start_str, end_str = bounds[0].strip(), bounds[1].strip()
            if not start_str and not end_str:
                raise PageRangeError(f"Định dạng khoảng trang không hợp lệ: '{part}'.")

            try:
                start = int(start_str) if start_str else 1
                end = int(end_str) if end_str else total_pages
            except ValueError as exc:
                raise PageRangeError(f"Số trang phải là số nguyên: '{part}'.") from exc

            if start < 1 or end < 1:
                raise PageRangeError(f"Số trang phải bắt đầu từ 1: '{part}'.")
            if start > end:
                raise PageRangeError(f"Trang bắt đầu lớn hơn trang kết thúc: '{part}'.")
            if end > total_pages:
                raise PageRangeError(
                    f"Trang {end} vượt quá tổng số trang của tài liệu ({total_pages} trang)."
                )
            for p in range(start, end + 1):
                idx = p - 1
                if idx not in seen:
                    seen.add(idx)
                    result.append(idx)
        else:
            try:
                page = int(part)
            except ValueError as exc:
                raise PageRangeError(f"Số trang phải là số nguyên: '{part}'.") from exc
            if page < 1:
                raise PageRangeError(f"Số trang phải bắt đầu từ 1: '{part}'.")
            if page > total_pages:
                raise PageRangeError(
                    f"Trang {page} vượt quá tổng số trang của tài liệu ({total_pages} trang)."
                )
            idx = page - 1
            if idx not in seen:
                seen.add(idx)
                result.append(idx)

    if not result:
        raise PageRangeError("Không có trang hợp lệ nào được chọn.")
    return list(reversed(result)) if reverse else result
