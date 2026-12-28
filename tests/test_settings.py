# -*- coding: utf-8 -*-
import json
from pathlib import Path

from fastprint.models import (
    ColorMode,
    DispatchMode,
    DuplexMode,
    ExcelSheetMode,
    FileOverride,
    OrientationMode,
    PageRangeMode,
    PaperSize,
    PrintSettings,
    SortMode,
    resolve_effective_config,
)
from fastprint.settings import load_settings, save_settings


def test_defaults_match_spec():
    s = PrintSettings()
    assert s.dispatch_mode == DispatchMode.MERGED
    assert s.paper_size == PaperSize.A4
    assert s.copies == 1
    assert s.duplex == DuplexMode.DUPLEX_SHORT
    assert s.orientation == OrientationMode.PORTRAIT
    assert s.excel_auto_fit is False
    assert s.excel_sheet_mode == ExcelSheetMode.ALL_VISIBLE
    assert s.excel_workers == 3
    assert s.cover_sheet is True
    assert s.wait_printer_idle is True
    assert s.print_engine == "pdf_direct"
    assert s.duplex_blank_padding is True
    assert s.pipeline_print is False
    assert s.settings_schema_version == 3
    assert s.page_warn_threshold == 100
    assert s.sort_mode == SortMode.MANUAL


def test_legacy_v20_settings_migrates_pipeline_print_to_false(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    legacy = {"printer_name": "HP Shared LAN", "pipeline_print": True}
    cfg_path.write_text(json.dumps(legacy), encoding="utf-8")

    migrated = load_settings(cfg_path)
    assert migrated.printer_name == "HP Shared LAN"
    assert migrated.pipeline_print is False
    assert migrated.settings_schema_version == 2

    persisted = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert persisted["pipeline_print"] is False
    assert persisted["settings_schema_version"] == 2

    # User explicitly re-enables pipeline_print on v2 schema -> must be respected!
    persisted["pipeline_print"] = True
    cfg_path.write_text(json.dumps(persisted), encoding="utf-8")
    reloaded = load_settings(cfg_path)
    assert reloaded.pipeline_print is True
    assert reloaded.settings_schema_version == 2


def test_settings_roundtrip_and_missing_file(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    assert load_settings(cfg_path) == PrintSettings()

    original = PrintSettings(
        printer_name="Canon LBP 2900",
        dispatch_mode=DispatchMode.PER_FILE,
        paper_size=PaperSize.A5,
        copies=3,
        duplex=DuplexMode.DUPLEX_LONG,
        orientation=OrientationMode.LANDSCAPE,
        color=ColorMode.COLOR,
        page_range_mode=PageRangeMode.CUSTOM,
        page_range_custom="1-2, 4",
        excel_auto_fit=True,
        excel_sheet_mode=ExcelSheetMode.FIRST_OR_ACTIVE,
        page_warn_threshold=250,
        watch_folder_path="D:/WatchIn",
        watch_recursive=True,
        watch_debounce_seconds=3.5,
    )
    save_settings(original, cfg_path)
    loaded = load_settings(cfg_path)
    assert loaded == original


def test_corrupt_settings_backed_up_and_returns_defaults(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text("{broken json!!!", encoding="utf-8")

    loaded = load_settings(cfg_path)
    assert loaded == PrintSettings()
    backups = list(tmp_path.glob("settings.json.corrupt.*"))
    assert len(backups) == 1


def test_from_dict_ignores_unknown_and_invalid_enums():
    data = {
        "printer_name": "HP M404",
        "paper_size": "INVALID_SIZE",
        "copies": "not_an_int",
        "unknown_future_key": 123,
    }
    s = PrintSettings.from_dict(data)
    assert s.printer_name == "HP M404"
    assert s.paper_size == PaperSize.A4
    assert s.copies == 1


def test_resolve_effective_config_and_override_summary():
    global_cfg = PrintSettings(paper_size=PaperSize.A4, copies=1, color=ColorMode.MONOCHROME)
    override = FileOverride(copies=3, paper_size=PaperSize.A5, color=ColorMode.COLOR)
    assert override.has_overrides() is True
    summary = override.summary_text()
    assert "3 bản" in summary
    assert "A5" in summary
    assert "Màu" in summary

    eff = resolve_effective_config(global_cfg, override)
    assert eff.copies == 3
    assert eff.hardware.paper_size == PaperSize.A5
    assert eff.hardware.color == ColorMode.COLOR
    assert eff.hardware.duplex == global_cfg.duplex

    override.reset()
    assert override.has_overrides() is False
    assert override.summary_text() == ""
