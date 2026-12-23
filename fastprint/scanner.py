# -*- coding: utf-8 -*-
"""Quét file/thư mục, loại file tạm hệ thống, sắp xếp tên tự nhiên và lọc hàng đợi."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Sequence

from fastprint.models import FileType, QueueItem, SortMode

SUPPORTED_EXTENSIONS: dict[str, FileType] = {
    ".pdf": FileType.PDF,
    ".xlsx": FileType.EXCEL,
    ".xls": FileType.EXCEL,
    ".docx": FileType.WORD,
    ".doc": FileType.WORD,
    ".jpg": FileType.IMAGE,
    ".jpeg": FileType.IMAGE,
    ".png": FileType.IMAGE,
    ".tif": FileType.IMAGE,
    ".tiff": FileType.IMAGE,
    ".bmp": FileType.IMAGE,
}

_IGNORED_FILENAMES = {"thumbs.db", ".ds_store", "desktop.ini"}
_NATURAL_SPLIT_RE = re.compile(r"(\d+)")


def detect_file_type(path: Path) -> FileType | None:
    """Trả về FileType nếu định dạng được hỗ trợ, ngược lại None."""
    return SUPPORTED_EXTENSIONS.get(Path(path).suffix.lower())


def is_ignored_file(path: Path) -> bool:
    """Loại bỏ file khóa tạm của Office (~$*), file ẩn bắt đầu bằng '.', và file rác hệ thống."""
    name = Path(path).name
    lower = name.lower()
    if name.startswith("~$") or name.startswith("."):
        return True
    if lower in _IGNORED_FILENAMES:
        return True
    return False


def natural_sort_key(text: str) -> list[tuple[int, int | str]]:
    """Tạo khóa sắp xếp tự nhiên để 'TK_2.pdf' luôn đứng trước 'TK_10.pdf'."""
    parts = _NATURAL_SPLIT_RE.split(text.casefold())
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return key


def _norm_key(path: Path) -> str:
    resolved = str(Path(path).resolve())
    return os.path.normcase(resolved)


def scan_inputs(
    inputs: Sequence[Path],
    recursive: bool = True,
    allowed_types: set[FileType] | None = None,
    existing_paths: set[Path] | None = None,
    ignore_dir_names: set[str] | None = None,
) -> list[Path]:
    """Mở rộng danh sách file/thư mục lẫn lộn, khử trùng và sắp xếp tự nhiên."""
    seen: set[str] = {_norm_key(p) for p in (existing_paths or set())}
    ignored_dirs = {d.casefold() for d in (ignore_dir_names or set())}
    results: list[Path] = []

    def _consider_file(fpath: Path) -> None:
        if is_ignored_file(fpath):
            return
        ftype = detect_file_type(fpath)
        if ftype is None:
            return
        if allowed_types is not None and ftype not in allowed_types:
            return
        key = _norm_key(fpath)
        if key in seen:
            return
        seen.add(key)
        results.append(fpath.resolve())

    def _walk_dir(directory: Path) -> None:
        try:
            entries = sorted(directory.iterdir(), key=lambda p: natural_sort_key(p.name))
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                if not recursive:
                    continue
                if entry.name.casefold() in ignored_dirs:
                    continue
                if entry.name.startswith("."):
                    continue
                _walk_dir(entry)
            elif entry.is_file():
                _consider_file(entry)

    for raw in inputs:
        p = Path(raw)
        if not p.exists():
            continue
        if p.is_file():
            _consider_file(p)
        elif p.is_dir():
            _walk_dir(p)

    results.sort(key=lambda p: natural_sort_key(str(p)))
    return results


def sort_queue_items(items: list[QueueItem], mode: SortMode) -> list[QueueItem]:
    """Sắp xếp hàng đợi theo chế độ đã chọn (MANUAL giữ nguyên thứ tự hiện tại)."""
    if mode == SortMode.MANUAL:
        return list(items)
    if mode == SortMode.NATURAL_NAME:
        return sorted(items, key=lambda it: natural_sort_key(it.path.name))
    if mode == SortMode.FOLDER:
        return sorted(
            items,
            key=lambda it: (
                natural_sort_key(str(it.path.parent)),
                natural_sort_key(it.path.name),
            ),
        )
    if mode == SortMode.MODIFIED_DESC:
        def _mtime(it: QueueItem) -> float:
            try:
                return it.path.stat().st_mtime
            except OSError:
                return 0.0

        return sorted(items, key=_mtime, reverse=True)
    return list(items)


def filter_queue_items(
    items: list[QueueItem],
    search_text: str = "",
    file_type: FileType | None = None,
) -> list[QueueItem]:
    """Lọc danh sách theo từ khóa tên file và loại tài liệu."""
    needle = search_text.strip().casefold()
    out: list[QueueItem] = []
    for it in items:
        if file_type is not None and it.file_type != file_type:
            continue
        if needle and needle not in it.path.name.casefold() and needle not in str(it.path).casefold():
            continue
        out.append(it)
    return out
