# -*- coding: utf-8 -*-
"""Điểm khởi chạy chính của FastPrint — In Tài Liệu Nhanh."""
from __future__ import annotations

import json
import sys

from fastprint import APP_NAME, __version__
from fastprint.logging_setup import install_crash_hooks, log_environment_snapshot, setup_logging
from fastprint.paths import get_app_paths, locate_sumatra_pdf, locate_user_guide


def run_self_test() -> int:
    """Chế độ kiểm tra nhanh (dùng trong CI Windows sau khi đóng gói .exe)."""
    errors: list[str] = []
    paths = get_app_paths()
    log_file = setup_logging(paths.logs_dir)

    for mod_name in ("pypdf", "pypdfium2", "PIL", "PySide6.QtWidgets"):
        try:
            __import__(mod_name)
        except Exception as exc:
            errors.append(f"import {mod_name}: {exc}")

    if sys.platform.startswith("win"):
        for win_mod in ("win32print", "win32ui", "win32gui", "win32con", "win32com.client", "pythoncom"):
            try:
                __import__(win_mod)
            except Exception as exc:
                errors.append(f"import {win_mod}: {exc}")

    sumatra = locate_sumatra_pdf(paths)
    guide = locate_user_guide(paths)
    report = {
        "app": APP_NAME,
        "version": __version__,
        "platform": sys.platform,
        "frozen": bool(getattr(sys, "frozen", False)),
        "log_file": str(log_file),
        "sumatra_pdf": str(sumatra) if sumatra else None,
        "user_guide": str(guide) if guide else None,
        "errors": errors,
        "ok": len(errors) == 0,
    }
    report_text = json.dumps(report, ensure_ascii=False)
    try:
        (paths.logs_dir / "self_test.json").write_text(report_text, encoding="utf-8")
    except OSError:
        pass
    if sys.stdout is not None:
        try:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            print(json.dumps(report, ensure_ascii=True), flush=True)
        except Exception:
            pass
    return 0 if not errors else 1


def main() -> int:
    if "--self-test" in sys.argv[1:]:
        return run_self_test()

    from PySide6.QtWidgets import QApplication

    from fastprint.printer_discovery import get_default_printer_name, list_printers
    from fastprint.ui.main_window import MainWindow

    paths = get_app_paths()
    setup_logging(paths.logs_dir)
    install_crash_hooks(paths.logs_dir)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    window = MainWindow(paths=paths, configure_logging=True)
    printers = list_printers()
    log_environment_snapshot(
        paths,
        printers=[p.name for p in printers],
        default_printer=get_default_printer_name(),
    )
    window.show()
    exit_code = app.exec()
    return int(exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
