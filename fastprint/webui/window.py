# -*- coding: utf-8 -*-
"""Khởi chạy cửa sổ desktop Edge WebView2, kéo-thả file gốc và System Tray cho Watch Folder."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from fastprint import APP_NAME, __version__
from fastprint.logging_setup import install_crash_hooks, log_environment_snapshot, setup_logging
from fastprint.paths import AppPaths, get_app_paths, unblock_bundle_files
from fastprint.printer_discovery import get_default_printer_name, list_printers
from fastprint.webui.bridge import FastPrintApi

logger = logging.getLogger("fastprint.window")


def locate_web_index(paths: AppPaths) -> Path:
    candidates = [
        paths.bundle_dir / "fastprint" / "web" / "index.html",
        paths.app_dir / "fastprint" / "web" / "index.html",
        Path(__file__).resolve().parent.parent / "web" / "index.html",
    ]
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError("Không tìm thấy giao diện fastprint/web/index.html.")


def _load_tray_icon(paths: AppPaths):
    from PIL import Image, ImageDraw

    for candidate in (
        paths.bundle_dir / "assets" / "app_icon.ico",
        paths.bundle_dir / "assets" / "app_icon.png",
        paths.app_dir / "assets" / "app_icon.ico",
        paths.app_dir / "assets" / "app_icon.png",
    ):
        if candidate.is_file():
            try:
                return Image.open(candidate).convert("RGBA")
            except Exception:
                pass
    img = Image.new("RGBA", (64, 64), (37, 99, 235, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([16, 10, 48, 24], fill=(255, 255, 255, 255))
    d.rectangle([10, 24, 54, 46], fill=(255, 255, 255, 255))
    d.rectangle([18, 40, 46, 54], fill=(219, 234, 254, 255))
    return img


def run_app(paths: AppPaths | None = None) -> int:
    import webview

    resolved_paths = paths or get_app_paths()
    window_ref: list[Any] = [None]
    quitting = threading.Event()
    tray_holder: list[Any] = [None]

    def _emit_to_js(event_name: str, payload: Any) -> None:
        win = window_ref[0]
        if win is None or quitting.is_set():
            return
        try:
            name_json = json.dumps(event_name)
            data_json = json.dumps(payload, ensure_ascii=False)
            win.evaluate_js(f"window.__fpOnEvent && window.__fpOnEvent({name_json}, {data_json});")
        except Exception:
            pass

    setup_logging(
        resolved_paths.logs_dir,
        ui_callback=lambda lvl, msg: _emit_to_js("logLine", {"level": lvl, "message": msg}),
    )
    install_crash_hooks(resolved_paths.logs_dir)
    unblocked = unblock_bundle_files(resolved_paths)
    if unblocked > 0:
        logger.info("Đã gỡ cờ chặn tải mạng (Zone.Identifier) cho %d file DLL/EXE.", unblocked)

    api = FastPrintApi(
        paths=resolved_paths,
        emitter=_emit_to_js,
        window_getter=lambda: window_ref[0],
    )

    index_html = locate_web_index(resolved_paths)
    icon_path = None
    for cand in (resolved_paths.bundle_dir / "assets" / "app_icon.ico", resolved_paths.app_dir / "assets" / "app_icon.ico"):
        if cand.is_file():
            icon_path = str(cand)
            break

    win = webview.create_window(
        title=f"{APP_NAME} v{__version__} — In Tài Liệu Hàng Loạt",
        url=index_html.as_uri(),
        js_api=api,
        width=1260,
        height=800,
        min_size=(960, 620),
        background_color="#f3f5f9",
    )
    window_ref[0] = win

    def _log_env_async() -> None:
        try:
            printers = list_printers()
            log_environment_snapshot(
                resolved_paths,
                printers=[p.name for p in printers],
                default_printer=get_default_printer_name(),
            )
        except Exception as exc:
            logger.debug("Không ghi được thông tin môi trường nền: %s", exc)

    threading.Thread(target=_log_env_async, daemon=True, name="FastPrint-EnvLog").start()

    def _bind_drop_events() -> None:
        try:
            from webview.dom import DOMEventHandler

            def _on_drop(ev: dict[str, Any]) -> None:
                dt = ev.get("dataTransfer") or {}
                files = dt.get("files") or []
                paths_dropped = [
                    str(f.get("pywebviewFullPath"))
                    for f in files
                    if isinstance(f, dict) and f.get("pywebviewFullPath")
                ]
                if paths_dropped:
                    threading.Thread(
                        target=lambda: api.add_paths(paths_dropped, recursive=True),
                        daemon=True,
                        name="FastPrint-Drop",
                    ).start()

            win.dom.document.events.drop += DOMEventHandler(_on_drop, prevent_default=True)
            logger.debug("Đã gắn bộ bắt kéo-thả native WebView2 (pywebviewFullPath).")
        except Exception as exc:
            logger.warning("Không gắn được sự kiện drop native: %s", exc)

    def _ensure_tray() -> None:
        if tray_holder[0] is not None:
            return
        try:
            import pystray

            def _show_window(icon: Any, item: Any) -> None:
                try:
                    win.show()
                    win.restore()
                except Exception:
                    pass

            def _toggle_watch(icon: Any, item: Any) -> None:
                if api.is_watch_active():
                    api.stop_watch_folder()
                elif api.settings.watch_folder_path:
                    try:
                        api.start_watch_folder(
                            api.settings.watch_folder_path,
                            api.settings.watch_recursive,
                            api.settings.watch_debounce_seconds,
                        )
                    except Exception:
                        pass

            def _quit_app(icon: Any, item: Any) -> None:
                quitting.set()
                api.stop_watch_folder()
                api.shutdown()
                try:
                    icon.stop()
                except Exception:
                    pass
                try:
                    win.destroy()
                except Exception:
                    pass

            menu = pystray.Menu(
                pystray.MenuItem("Mở FastPrint", _show_window, default=True),
                pystray.MenuItem("Bật/Tắt Watch Folder", _toggle_watch),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Thoát hẳn", _quit_app),
            )
            tray = pystray.Icon("FastPrint", _load_tray_icon(resolved_paths), "FastPrint (Watch Folder)", menu)
            tray_holder[0] = tray
            threading.Thread(target=tray.run, daemon=True, name="FastPrint-Tray").start()
        except Exception as exc:
            logger.warning("Không khởi tạo được System Tray: %s", exc)

    def _on_closing() -> bool:
        if not quitting.is_set() and api.is_watch_active():
            _ensure_tray()
            try:
                win.hide()
            except Exception:
                pass
            return False  # Cancel close -> keep running in tray
        quitting.set()
        api.stop_watch_folder()
        api.shutdown()
        if tray_holder[0] is not None:
            try:
                tray_holder[0].stop()
            except Exception:
                pass
        return True

    win.events.loaded += _bind_drop_events
    win.events.closing += _on_closing

    start_kwargs: dict[str, Any] = {"gui": "edgechromium", "debug": False}
    if icon_path:
        start_kwargs["icon"] = icon_path
    webview.start(**start_kwargs)
    return 0
