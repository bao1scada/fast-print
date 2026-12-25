# -*- coding: utf-8 -*-
"""Điểm khởi chạy chính của FastPrint — In Tài Liệu Nhanh (WebView2 Edition)."""
from __future__ import annotations

import json
import sys

from fastprint import APP_NAME, __version__
from fastprint.logging_setup import setup_logging
from fastprint.paths import get_app_paths, locate_sumatra_pdf, locate_user_guide, unblock_bundle_files


def run_self_test() -> int:
    """Chế độ kiểm tra nhanh (dùng trong CI và sau khi đóng gói .exe)."""
    errors: list[str] = []
    paths = get_app_paths()
    log_file = setup_logging(paths.logs_dir)

    for mod_name in ("pypdf", "pypdfium2", "PIL", "webview", "pystray"):
        try:
            __import__(mod_name)
        except Exception as exc:
            errors.append(f"import {mod_name}: {exc}")

    if sys.platform.startswith("win"):
        unblock_bundle_files(paths)
        for win_mod in ("win32print", "win32ui", "win32gui", "win32con", "win32com.client", "pythoncom", "clr"):
            try:
                __import__(win_mod)
            except Exception as exc:
                errors.append(f"import {win_mod}: {exc}")

    try:
        from fastprint.webui.window import locate_web_index

        web_index = locate_web_index(paths)
    except Exception as exc:
        web_index = None
        errors.append(f"web_index: {exc}")

    sumatra = locate_sumatra_pdf(paths)
    guide = locate_user_guide(paths)
    report = {
        "app": APP_NAME,
        "version": __version__,
        "ui_engine": "WebView2",
        "platform": sys.platform,
        "frozen": bool(getattr(sys, "frozen", False)),
        "log_file": str(log_file),
        "web_index": str(web_index) if web_index else None,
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

    from fastprint.webui.window import run_app

    return int(run_app(paths=get_app_paths()))


if __name__ == "__main__":
    raise SystemExit(main())
