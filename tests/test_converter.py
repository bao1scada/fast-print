# -*- coding: utf-8 -*-
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from fastprint.converter import (
    ConversionError,
    ConversionOptions,
    DocumentConverter,
)
from fastprint.models import ExcelSheetMode, FileType, OrientationMode, PaperSize
from tests.conftest import make_pdf


def test_pdf_check_valid_encrypted_and_corrupt(tmp_path: Path, sample_pdf_3p: Path, encrypted_pdf: Path, corrupt_pdf: Path):
    conv = DocumentConverter(tmp_path / "cache")
    res = conv.convert(sample_pdf_3p, FileType.PDF, ConversionOptions())
    assert res.pdf_path == sample_pdf_3p.resolve()
    assert res.page_count == 3

    with pytest.raises(ConversionError, match="mật khẩu"):
        conv.convert(encrypted_pdf, FileType.PDF, ConversionOptions())

    with pytest.raises(ConversionError):
        conv.convert(corrupt_pdf, FileType.PDF, ConversionOptions())


def test_image_to_pdf_exif_multipage_and_paper_size(
    tmp_path: Path,
    sample_png_rgba: Path,
    sample_jpeg_exif_rotated: Path,
    sample_multipage_tiff: Path,
):
    conv = DocumentConverter(tmp_path / "cache")

    # Landscape RGBA PNG -> auto landscape A4 PDF
    res_png = conv.convert(
        sample_png_rgba,
        FileType.IMAGE,
        ConversionOptions(image_paper_size=PaperSize.A4, image_orientation=OrientationMode.AUTO),
    )
    assert res_png.page_count == 1
    reader_png = PdfReader(str(res_png.pdf_path))
    box = reader_png.pages[0].mediabox
    assert float(box.width) > float(box.height)

    # EXIF Orientation=6 (stored 800x400, displayed 400x800) -> portrait A5 PDF
    res_jpg = conv.convert(
        sample_jpeg_exif_rotated,
        FileType.IMAGE,
        ConversionOptions(image_paper_size=PaperSize.A5, image_orientation=OrientationMode.AUTO),
    )
    assert res_jpg.page_count == 1
    reader_jpg = PdfReader(str(res_jpg.pdf_path))
    jbox = reader_jpg.pages[0].mediabox
    assert float(jbox.height) > float(jbox.width)
    # A5 portrait width ~419.5 pt, height ~595.3 pt
    assert 410 <= float(jbox.width) <= 430
    assert 585 <= float(jbox.height) <= 605

    # Multi-page TIFF -> 2-page PDF
    res_tif = conv.convert(
        sample_multipage_tiff,
        FileType.IMAGE,
        ConversionOptions(image_paper_size=PaperSize.A4, image_orientation=OrientationMode.AUTO),
    )
    assert res_tif.page_count == 2
    reader_tif = PdfReader(str(res_tif.pdf_path))
    assert float(reader_tif.pages[0].mediabox.height) > float(reader_tif.pages[0].mediabox.width)
    assert float(reader_tif.pages[1].mediabox.width) > float(reader_tif.pages[1].mediabox.height)


def test_cache_hit_and_selective_invalidation(tmp_path: Path, sample_pdf_2p: Path, sample_png_rgba: Path):
    conv = DocumentConverter(tmp_path / "cache")
    opts_a = ConversionOptions(excel_auto_fit=False)
    opts_b = ConversionOptions(excel_auto_fit=True)

    r1 = conv.convert(sample_png_rgba, FileType.IMAGE, opts_a)
    assert r1.from_cache is False
    r2 = conv.convert(sample_png_rgba, FileType.IMAGE, opts_b)
    # Changing Excel option must NOT invalidate image cache!
    assert r2.from_cache is True

    # Mutating file mtime invalidates cache
    stat = sample_png_rgba.stat()
    os.utime(sample_png_rgba, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000))
    r3 = conv.convert(sample_png_rgba, FileType.IMAGE, opts_b)
    assert r3.from_cache is False

    # PDF options never create cache drift
    assert opts_a.cache_key_suffix(FileType.PDF) == opts_b.cache_key_suffix(FileType.PDF)
    assert opts_a.cache_key_suffix(FileType.EXCEL) != opts_b.cache_key_suffix(FileType.EXCEL)


class _FakePageSetup:
    def __init__(self):
        self.touched = False
        self._props = {}

    def __setattr__(self, name, value):
        if name in ("touched", "_props"):
            super().__setattr__(name, value)
        else:
            self._props[name] = value
            super().__setattr__("touched", True)

    def __getattr__(self, name):
        return self._props.get(name, None)


class _FakeSheet:
    def __init__(self, name: str, visible: int, rows: int, cols: int, width: float = 800, height: float = 400, shapes: int = 0):
        self.Name = name
        self.Visible = visible  # -1 = xlSheetVisible, 0 = xlSheetHidden
        self.PageSetup = _FakePageSetup()
        self.UsedRange = SimpleNamespace(
            Rows=SimpleNamespace(Count=rows),
            Columns=SimpleNamespace(Count=cols),
            Width=width,
            Height=height,
            Value2="data" if (rows > 1 or cols > 1) else None,
        )
        self.Shapes = SimpleNamespace(Count=shapes)
        self.selected_with = None

    def Select(self, Replace=True):
        pass


class _FakeWorkbook:
    def __init__(self, sheets, active_sheet):
        self.Worksheets = sheets
        self.ActiveSheet = active_sheet
        self.exported_path = None
        self.closed = False
        self.selected_names = []

    def ExportAsFixedFormat(self, fmt, out_path):
        self.exported_path = out_path
        make_pdf(Path(out_path), page_count=max(1, len(self.selected_names)))

    def Close(self, SaveChanges=False):
        self.closed = True


class _FakeOfficeSession:
    def __init__(self, sheets, active_index=0):
        self.sheets = sheets
        self.active_index = active_index
        self.open_calls = []
        self.word_open_calls = []
        self.workbooks = []
        self.exited = False
        self.entered = 0

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exited = True

    def convert_excel_to_pdf(self, src: Path, dest_pdf: Path, options: ConversionOptions) -> None:
        self.open_calls.append(src)
        wb = _FakeWorkbook(self.sheets, self.sheets[self.active_index])
        self.workbooks.append(wb)
        # Delegate through helper on actual OfficeSession logic via test hook
        from fastprint.converter import _apply_excel_sheet_selection_and_export

        try:
            _apply_excel_sheet_selection_and_export(wb, dest_pdf, options)
        finally:
            wb.Close(SaveChanges=False)

    def convert_word_to_pdf(self, src: Path, dest_pdf: Path) -> None:
        self.word_open_calls.append(src)
        make_pdf(dest_pdf, page_count=2)


def test_excel_preserves_page_setup_by_default_and_skips_hidden_empty(tmp_path: Path):
    src = tmp_path / "BaoCao.xlsx"
    src.write_bytes(b"fake xlsx")
    s_hidden = _FakeSheet("Hidden", visible=0, rows=5, cols=5)
    s_empty = _FakeSheet("Empty", visible=-1, rows=1, cols=1)
    s_data1 = _FakeSheet("Data1", visible=-1, rows=10, cols=8, width=900, height=300)
    s_data2 = _FakeSheet("Data2", visible=-1, rows=6, cols=4, width=300, height=600)
    fake_session = _FakeOfficeSession([s_hidden, s_empty, s_data1, s_data2], active_index=2)

    conv = DocumentConverter(tmp_path / "cache", office_session_factory=lambda: fake_session)
    with fake_session:
        res = conv.convert(
            src,
            FileType.EXCEL,
            ConversionOptions(excel_auto_fit=False, excel_sheet_mode=ExcelSheetMode.ALL_VISIBLE),
            session=fake_session,
        )
    assert res.page_count == 2
    assert s_data1.PageSetup.touched is False
    assert s_data2.PageSetup.touched is False
    assert fake_session.workbooks[0].selected_names == ["Data1", "Data2"]
    assert fake_session.workbooks[0].closed is True
    assert fake_session.exited is True


def test_excel_auto_fit_and_first_or_active_sheet(tmp_path: Path):
    src = tmp_path / "AutoFit.xlsx"
    src.write_bytes(b"fake xlsx 2")
    s_data1 = _FakeSheet("Sheet1", visible=-1, rows=10, cols=12, width=1000, height=400)
    s_data2 = _FakeSheet("Sheet2", visible=-1, rows=10, cols=5, width=300, height=600)
    fake_session = _FakeOfficeSession([s_data1, s_data2], active_index=0)

    conv = DocumentConverter(tmp_path / "cache", office_session_factory=lambda: fake_session)
    with fake_session:
        res = conv.convert(
            src,
            FileType.EXCEL,
            ConversionOptions(excel_auto_fit=True, excel_sheet_mode=ExcelSheetMode.FIRST_OR_ACTIVE),
            session=fake_session,
        )
    assert res.page_count == 1
    assert s_data1.PageSetup.touched is True
    assert s_data1.PageSetup.Zoom is False
    assert s_data1.PageSetup.FitToPagesWide == 1
    assert s_data1.PageSetup.Orientation == 2  # xlLandscape
    assert s_data2.PageSetup.touched is False
    assert fake_session.workbooks[0].selected_names == ["Sheet1"]


def test_excel_and_word_real_com_copy_temp_and_dummy_password(tmp_path: Path):
    """Ensure OfficeSession copies source to temp and passes dummy password to avoid hanging."""
    from fastprint.converter import OfficeSession

    src_xl = tmp_path / "locked_xl.xlsx"
    src_xl.write_bytes(b"xlbytes")
    src_doc = tmp_path / "locked_doc.docx"
    src_doc.write_bytes(b"docbytes")

    xl_calls = []
    doc_calls = []
    wb = _FakeWorkbook([_FakeSheet("S1", visible=-1, rows=4, cols=3)], active_sheet=None)
    wb.ActiveSheet = wb.Worksheets[0]

    class FakeExcelApp:
        def __init__(self):
            self.quit_called = 0
            self.Workbooks = self

        def Open(self, path, **kwargs):
            xl_calls.append((path, kwargs))
            return wb

        def Quit(self):
            self.quit_called += 1

    class FakeDoc:
        def ExportAsFixedFormat(self, OutputFileName, ExportFormat):
            assert ExportFormat == 17
            make_pdf(Path(OutputFileName), page_count=1)

        def Close(self, SaveChanges=0):
            pass

    class FakeWordApp:
        def __init__(self):
            self.quit_called = 0
            self.Documents = self

        def Open(self, path, **kwargs):
            doc_calls.append((path, kwargs))
            return FakeDoc()

        def Quit(self):
            self.quit_called += 1

    fake_xl = FakeExcelApp()
    fake_wd = FakeWordApp()
    session = OfficeSession(
        excel_factory=lambda: fake_xl,
        word_factory=lambda: fake_wd,
        com_init=lambda: None,
        com_uninit=lambda: None,
    )
    with session:
        session.convert_excel_to_pdf(src_xl, tmp_path / "xl_out.pdf", ConversionOptions())
        session.convert_excel_to_pdf(src_xl, tmp_path / "xl_out2.pdf", ConversionOptions())
        session.convert_word_to_pdf(src_doc, tmp_path / "wd_out.pdf")

    assert len(xl_calls) == 2
    assert Path(xl_calls[0][0]).resolve() != src_xl.resolve()  # copied to temp!
    assert "Password" in xl_calls[0][1]
    assert fake_xl.quit_called == 1  # single warm Excel instance reused!

    assert len(doc_calls) == 1
    assert Path(doc_calls[0][0]).resolve() != src_doc.resolve()  # copied to temp!
    assert "PasswordDocument" in doc_calls[0][1]
    assert fake_wd.quit_called == 1


def test_excel_skips_file_validation_before_every_open(tmp_path: Path):
    """Ensure FileValidation=1 (msoFileValidationSkip) is set before EVERY Open call."""
    from fastprint.converter import OfficeSession

    src1 = tmp_path / "a.xls"
    src2 = tmp_path / "b.xls"
    src1.write_bytes(b"xls1")
    src2.write_bytes(b"xls2")
    wb = _FakeWorkbook([_FakeSheet("S1", visible=-1, rows=2, cols=2)], active_sheet=None)
    wb.ActiveSheet = wb.Worksheets[0]
    seen_fv = []

    class FakeExcelApp:
        def __init__(self):
            self.FileValidation = 0
            self.Workbooks = self

        def Open(self, path, **kwargs):
            seen_fv.append(self.FileValidation)
            # Simulate Excel resetting FileValidation to default (0) after Open
            self.FileValidation = 0
            return wb

        def Quit(self):
            pass

    session = OfficeSession(excel_factory=FakeExcelApp, com_init=lambda: None, com_uninit=lambda: None)
    with session:
        session.convert_excel_to_pdf(src1, tmp_path / "o1.pdf", ConversionOptions())
        session.convert_excel_to_pdf(src2, tmp_path / "o2.pdf", ConversionOptions())

    assert seen_fv == [1, 1]


def test_excel_ofv_block_retries_repair_then_protected_view_and_friendly_error(tmp_path: Path):
    from fastprint.converter import OfficeSession

    ofv_msg = (
        "(-2147352567, 'Exception occurred.', "
        "(0, 'Microsoft Excel', 'Office has detected a problem with this file. "
        "To help protect your computer this file cannot be opened.', 'xlmain11.chm', 0, -2146827284), None)"
    )
    src = tmp_path / "7292799D.xls"
    src.write_bytes(b"legacy xls")
    wb = _FakeWorkbook([_FakeSheet("S1", visible=-1, rows=2, cols=2)], active_sheet=None)
    wb.ActiveSheet = wb.Worksheets[0]

    # Case 1: Normal Open raises OFV -> CorruptLoad=1 succeeds
    open_kwargs_seen = []

    class RepairSucceedsApp:
        def __init__(self):
            self.FileValidation = 0
            self.Workbooks = self

        def Open(self, path, **kwargs):
            open_kwargs_seen.append((self.FileValidation, kwargs.get("CorruptLoad")))
            if kwargs.get("CorruptLoad") == 1:
                return wb
            raise RuntimeError(ofv_msg)

        def Quit(self):
            pass

    with OfficeSession(excel_factory=RepairSucceedsApp, com_init=lambda: None, com_uninit=lambda: None) as s:
        s.convert_excel_to_pdf(src, tmp_path / "r1.pdf", ConversionOptions())
    assert open_kwargs_seen == [(1, None), (1, 1)]
    assert (tmp_path / "r1.pdf").is_file()

    # Case 2: Both Open and CorruptLoad=1 fail -> ProtectedViewWindows.Open().Edit() succeeds
    pvw_opened = []

    class _FakePVW:
        def Edit(self):
            return wb

        def Close(self):
            pass

    class _FakePVWColl:
        def Open(self, path):
            pvw_opened.append(path)
            return _FakePVW()

    class PVWSucceedsApp:
        def __init__(self):
            self.FileValidation = 0
            self.Workbooks = self
            self.ProtectedViewWindows = _FakePVWColl()

        def Open(self, path, **kwargs):
            raise RuntimeError(ofv_msg)

        def Quit(self):
            pass

    with OfficeSession(excel_factory=PVWSucceedsApp, com_init=lambda: None, com_uninit=lambda: None) as s:
        s.convert_excel_to_pdf(src, tmp_path / "r2.pdf", ConversionOptions())
    assert len(pvw_opened) == 1
    assert (tmp_path / "r2.pdf").is_file()

    # Case 3: All attempts fail -> friendly Vietnamese OFV error (NOT misclassified as password error)
    class AllFailApp:
        def __init__(self):
            self.FileValidation = 0
            self.Workbooks = self
            self.ProtectedViewWindows = None

        def Open(self, path, **kwargs):
            raise RuntimeError(ofv_msg)

        def Quit(self):
            pass

    with OfficeSession(excel_factory=AllFailApp, com_init=lambda: None, com_uninit=lambda: None) as s:
        with pytest.raises(ConversionError, match="Office File Validation") as exc_info:
            s.convert_excel_to_pdf(src, tmp_path / "r3.pdf", ConversionOptions())
        assert "mật khẩu" not in str(exc_info.value).lower()


def test_copy_unblocked_temp_strips_motw_on_windows(tmp_path: Path):
    import sys
    from fastprint.converter import _copy_unblocked_temp

    src = tmp_path / "erp.xls"
    src.write_bytes(b"fake xls bytes")
    dest = tmp_path / "temp_erp.xls"

    if sys.platform.startswith("win"):
        try:
            with open(f"{src}:Zone.Identifier", "w", encoding="utf-8") as fh:
                fh.write("[ZoneTransfer]\r\nZoneId=3\r\n")
        except OSError:
            pytest.skip("Filesystem does not support NTFS alternate data streams")

    _copy_unblocked_temp(src, dest)
    assert dest.read_bytes() == b"fake xls bytes"
    if sys.platform.startswith("win"):
        assert not os.path.exists(f"{dest}:Zone.Identifier")
