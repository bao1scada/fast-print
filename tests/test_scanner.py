# -*- coding: utf-8 -*-
from pathlib import Path

from fastprint.models import FileType, QueueItem, SortMode
from fastprint.scanner import (
    detect_file_type,
    filter_queue_items,
    is_ignored_file,
    natural_sort_key,
    scan_inputs,
    sort_queue_items,
)


def test_detect_file_type_and_ignored_files():
    assert detect_file_type(Path("doc.PDF")) == FileType.PDF
    assert detect_file_type(Path("book.xlsx")) == FileType.EXCEL
    assert detect_file_type(Path("old.xls")) == FileType.EXCEL
    assert detect_file_type(Path("letter.docx")) == FileType.WORD
    assert detect_file_type(Path("legacy.doc")) == FileType.WORD
    assert detect_file_type(Path("scan.tiff")) == FileType.IMAGE
    assert detect_file_type(Path("pic.jpg")) == FileType.IMAGE
    assert detect_file_type(Path("archive.zip")) is None

    assert is_ignored_file(Path("~$BaoCao.xlsx")) is True
    assert is_ignored_file(Path("Thumbs.db")) is True
    assert is_ignored_file(Path(".DS_Store")) is True
    assert is_ignored_file(Path("desktop.ini")) is True
    assert is_ignored_file(Path(".hidden.pdf")) is True
    assert is_ignored_file(Path("BaoCao_1.xlsx")) is False


def test_natural_sort_order():
    names = ["TK_10.pdf", "TK_2.pdf", "TK_1.pdf", "tk_20.pdf", "TK_3.pdf"]
    ordered = sorted(names, key=natural_sort_key)
    assert ordered == ["TK_1.pdf", "TK_2.pdf", "TK_3.pdf", "TK_10.pdf", "tk_20.pdf"]


def test_scan_inputs_recursive_ignores_temp_and_excluded_dirs(tmp_path: Path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    (tmp_path / "~$temp.xlsx").write_bytes(b"lock")
    (tmp_path / "Thumbs.db").write_bytes(b"db")
    (tmp_path / "notes.txt").write_text("skip", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.xlsx").write_bytes(b"xls")
    done_dir = tmp_path / "Da_In"
    done_dir.mkdir()
    (done_dir / "already.pdf").write_bytes(b"%PDF")
    err_dir = sub / "Loi"
    err_dir.mkdir()
    (err_dir / "broken.pdf").write_bytes(b"%PDF")

    non_rec = scan_inputs([tmp_path], recursive=False)
    assert [p.name for p in non_rec] == ["a.pdf"]

    rec = scan_inputs([tmp_path], recursive=True, ignore_dir_names={"Da_In", "Loi"})
    assert [p.name for p in rec] == ["a.pdf", "b.xlsx"]

    deduped = scan_inputs([tmp_path / "a.pdf", tmp_path], recursive=True, existing_paths={tmp_path / "a.pdf"}, ignore_dir_names={"Da_In", "Loi"})
    assert [p.name for p in deduped] == ["b.xlsx"]


def test_sort_and_filter_queue_items(tmp_path: Path):
    f1 = tmp_path / "TK_10.pdf"
    f2 = tmp_path / "TK_2.pdf"
    f3 = tmp_path / "BangKe.xlsx"
    for f in (f1, f2, f3):
        f.write_bytes(b"x")

    items = [
        QueueItem(id="1", path=f1, file_type=FileType.PDF),
        QueueItem(id="2", path=f3, file_type=FileType.EXCEL),
        QueueItem(id="3", path=f2, file_type=FileType.PDF),
    ]
    by_name = sort_queue_items(items, SortMode.NATURAL_NAME)
    assert [i.path.name for i in by_name] == ["BangKe.xlsx", "TK_2.pdf", "TK_10.pdf"]

    assert [i.path.name for i in filter_queue_items(items, search_text="tk_2")] == ["TK_2.pdf"]
    assert [i.path.name for i in filter_queue_items(items, file_type=FileType.EXCEL)] == ["BangKe.xlsx"]


def test_scan_inputs_preserves_drag_order(tmp_path: Path):
    z = tmp_path / "z.pdf"
    a = tmp_path / "a.pdf"
    m = tmp_path / "m.pdf"
    for f in (z, a, m):
        f.write_bytes(b"%PDF")

    scanned = scan_inputs([z, a, m])
    assert [p.name for p in scanned] == ["z.pdf", "a.pdf", "m.pdf"]


def test_scan_inputs_mixed_folder_and_files_preserves_drop_order(tmp_path: Path):
    folder_z = tmp_path / "folder_z"
    folder_z.mkdir()
    (folder_z / "f10.pdf").write_bytes(b"%PDF")
    (folder_z / "f2.pdf").write_bytes(b"%PDF")

    file_a = tmp_path / "file_a.pdf"
    file_a.write_bytes(b"%PDF")

    scanned = scan_inputs([folder_z, file_a])
    assert [p.name for p in scanned] == ["f2.pdf", "f10.pdf", "file_a.pdf"]
