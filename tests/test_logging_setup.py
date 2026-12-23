# -*- coding: utf-8 -*-
import json
import logging
import sys
import zipfile
from pathlib import Path

from fastprint.paths import AppPaths, locate_sumatra_pdf, locate_user_guide
from fastprint.logging_setup import (
    export_diagnostic_bundle,
    get_recent_logs,
    install_crash_hooks,
    log_environment_snapshot,
    setup_logging,
)


def _make_test_paths(tmp_path: Path) -> AppPaths:
    app_dir = tmp_path / "app"
    bundle_dir = tmp_path / "bundle"
    data_dir = tmp_path / "data"
    logs_dir = data_dir / "logs"
    cache_dir = data_dir / "cache"
    for d in (app_dir, bundle_dir, data_dir, logs_dir, cache_dir):
        d.mkdir(parents=True, exist_ok=True)
    return AppPaths(
        app_dir=app_dir,
        bundle_dir=bundle_dir,
        data_dir=data_dir,
        logs_dir=logs_dir,
        cache_dir=cache_dir,
        settings_file=data_dir / "settings.json",
    )


def test_setup_logging_writes_utf8_debug_and_filters_ui_callback(tmp_path: Path):
    paths = _make_test_paths(tmp_path)
    ui_events: list[tuple[str, str]] = []

    log_file = setup_logging(paths.logs_dir, ui_callback=lambda lvl, msg: ui_events.append((lvl, msg)))
    assert log_file.exists()
    assert log_file.name.startswith("fastprint_") and log_file.suffix == ".log"

    logger = logging.getLogger("fastprint.test_unit")
    logger.debug("Chi tiết gỡ lỗi tiếng Việt: tham số=42")
    logger.info("Đã nạp 3 tài liệu thành công")
    try:
        raise RuntimeError("Lỗi thử nghiệm có traceback")
    except RuntimeError:
        logger.exception("Bắt được lỗi khi chuyển đổi")

    content = log_file.read_text(encoding="utf-8")
    assert "Chi tiết gỡ lỗi tiếng Việt: tham số=42" in content
    assert "Đã nạp 3 tài liệu thành công" in content
    assert "RuntimeError: Lỗi thử nghiệm có traceback" in content
    assert "test_setup_logging_writes_utf8_debug_and_filters_ui_callback" in content

    ui_levels = [lvl for lvl, _ in ui_events]
    assert "DEBUG" not in ui_levels
    assert "INFO" in ui_levels
    assert "ERROR" in ui_levels

    recent = get_recent_logs()
    assert any("Đã nạp 3 tài liệu thành công" in line for line in recent)


def test_install_crash_hooks_writes_crash_file(tmp_path: Path):
    paths = _make_test_paths(tmp_path)
    setup_logging(paths.logs_dir)
    old_hook = sys.excepthook
    try:
        install_crash_hooks(paths.logs_dir)
        try:
            raise ValueError("Sự cố không bắt được giả lập")
        except ValueError:
            exc_type, exc_val, exc_tb = sys.exc_info()
            sys.excepthook(exc_type, exc_val, exc_tb)
    finally:
        sys.excepthook = old_hook

    crash_files = list(paths.logs_dir.glob("crash_*.log"))
    assert len(crash_files) == 1
    crash_text = crash_files[0].read_text(encoding="utf-8")
    assert "ValueError: Sự cố không bắt được giả lập" in crash_text


def test_export_diagnostic_bundle_without_settings_file(tmp_path: Path):
    paths = _make_test_paths(tmp_path)
    log_file = setup_logging(paths.logs_dir)
    logging.getLogger("fastprint.diag").info("Dòng log kiểm tra đóng gói")
    snapshot = log_environment_snapshot(paths, printers=["Printer A"], default_printer="Printer A")
    assert snapshot["default_printer"] == "Printer A"

    out_zip = tmp_path / "diag_out" / "FastPrint_Debug.zip"
    result = export_diagnostic_bundle(out_zip, paths, extra_info={"note": "test-run"})
    assert result == out_zip
    assert out_zip.is_file()

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert "environment_info.json" in names
        assert "recent_logs.txt" in names
        assert f"logs/{log_file.name}" in names
        env = json.loads(zf.read("environment_info.json").decode("utf-8"))
        assert env["extra"]["note"] == "test-run"
        assert "python_version" in env


def test_export_diagnostic_bundle_includes_settings_when_present(tmp_path: Path):
    paths = _make_test_paths(tmp_path)
    setup_logging(paths.logs_dir)
    paths.settings_file.write_text(json.dumps({"printer_name": "HP LAN"}), encoding="utf-8")

    out_zip = tmp_path / "diag_with_settings.zip"
    export_diagnostic_bundle(out_zip, paths)
    with zipfile.ZipFile(out_zip, "r") as zf:
        assert "settings.json" in zf.namelist()
        data = json.loads(zf.read("settings.json").decode("utf-8"))
        assert data["printer_name"] == "HP LAN"


def test_locate_sumatra_and_user_guide(tmp_path: Path):
    paths = _make_test_paths(tmp_path)
    assert locate_sumatra_pdf(paths) is None
    assert locate_user_guide(paths) is None

    sumatra_path = paths.bundle_dir / "bin" / "SumatraPDF.exe"
    sumatra_path.parent.mkdir(parents=True, exist_ok=True)
    sumatra_path.write_bytes(b"MZ")
    assert locate_sumatra_pdf(paths) == sumatra_path

    guide_path = paths.app_dir / "HUONG_DAN_SU_DUNG.txt"
    guide_path.write_text("Hướng dẫn", encoding="utf-8")
    assert locate_user_guide(paths) == guide_path
