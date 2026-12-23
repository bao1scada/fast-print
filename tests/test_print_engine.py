# -*- coding: utf-8 -*-
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from fastprint.models import (
    ColorMode,
    DuplexMode,
    HardwarePrintProfile,
    OrientationMode,
    PaperSize,
    PrintSubJob,
    ScaleMode,
)
from fastprint.paths import AppPaths
from fastprint.print_engine import (
    PrintEngineError,
    SumatraPDFBackend,
    Win32GDIBackend,
    build_sumatra_print_settings,
    select_print_backend,
)


def _hw(
    paper=PaperSize.A4,
    duplex=DuplexMode.SIMPLEX,
    orientation=OrientationMode.AUTO,
    scale=ScaleMode.FIT,
    color=ColorMode.MONOCHROME,
) -> HardwarePrintProfile:
    return HardwarePrintProfile(
        paper_size=paper,
        duplex=duplex,
        orientation=orientation,
        scale=scale,
        color=color,
    )


def test_build_sumatra_print_settings_tokens():
    s1 = build_sumatra_print_settings(_hw(), copies=1)
    assert "fit" in s1.split(",")
    assert "simplex" in s1.split(",")
    assert "monochrome" in s1.split(",")
    assert "paper=A4" in s1.split(",")
    assert "portrait" not in s1 and "landscape" not in s1
    assert "1x" not in s1

    s2 = build_sumatra_print_settings(
        _hw(
            paper=PaperSize.A5,
            duplex=DuplexMode.DUPLEX_LONG,
            orientation=OrientationMode.LANDSCAPE,
            scale=ScaleMode.ACTUAL,
            color=ColorMode.COLOR,
        ),
        copies=3,
    )
    tokens = s2.split(",")
    assert "noscale" in tokens
    assert "duplexlong" in tokens
    assert "color" in tokens
    assert "paper=A5" in tokens
    assert "landscape" in tokens
    assert "3x" in tokens

    s3 = build_sumatra_print_settings(_hw(duplex=DuplexMode.DUPLEX_SHORT, orientation=OrientationMode.PORTRAIT), copies=1)
    assert "duplexshort" in s3.split(",")
    assert "portrait" in s3.split(",")


def test_sumatra_backend_argv_and_errors(tmp_path: Path):
    captured = {}

    def fake_ok(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    exe = tmp_path / "SumatraPDF.exe"
    pdf = tmp_path / "Tài liệu tiếng Việt.pdf"
    job = PrintSubJob(
        index=0,
        pdf_path=pdf,
        hardware=_hw(duplex=DuplexMode.DUPLEX_LONG),
        engine_copies=1,
        source_item_ids=["1"],
        total_pdf_pages=3,
        blank_pages_added=0,
        label="Lô 1",
    )
    backend = SumatraPDFBackend(exe, runner=fake_ok)
    res = backend.print_subjob(job, "HP LaserJet Pro LAN")
    assert res.success is True
    assert captured["cmd"][0] == str(exe)
    assert "-print-to" in captured["cmd"]
    assert "HP LaserJet Pro LAN" in captured["cmd"]
    assert "-silent" in captured["cmd"]
    assert "-exit-when-done" in captured["cmd"]
    assert str(pdf) == captured["cmd"][-1]
    assert captured["kwargs"].get("shell", False) is False

    def fake_fail(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="out", stderr="printer offline")

    with pytest.raises(PrintEngineError, match="SumatraPDF"):
        SumatraPDFBackend(exe, runner=fake_fail).print_subjob(job, "HP")

    def fake_timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=5)

    with pytest.raises(PrintEngineError, match="quá thời gian"):
        SumatraPDFBackend(exe, runner=fake_timeout).print_subjob(job, "HP", timeout_sec=5)


def test_select_print_backend_primary_and_fallback(tmp_path: Path):
    paths = AppPaths(
        app_dir=tmp_path / "app",
        bundle_dir=tmp_path / "bundle",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "data" / "logs",
        cache_dir=tmp_path / "data" / "cache",
        settings_file=tmp_path / "data" / "settings.json",
    )
    for d in (paths.app_dir, paths.bundle_dir, paths.data_dir, paths.logs_dir, paths.cache_dir):
        d.mkdir(parents=True, exist_ok=True)

    fallback = select_print_backend(paths)
    assert isinstance(fallback, Win32GDIBackend)

    sumatra = paths.bundle_dir / "bin" / "SumatraPDF.exe"
    sumatra.parent.mkdir(parents=True, exist_ok=True)
    sumatra.write_bytes(b"MZ")
    primary = select_print_backend(paths)
    assert isinstance(primary, SumatraPDFBackend)
