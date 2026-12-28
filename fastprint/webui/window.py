# -*- coding: utf-8 -*-
"""Khởi chạy cửa sổ desktop Edge WebView2, UiEventBus gộp sự kiện 60 FPS, Single-Instance Mutex & System Tray."""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

from fastprint import APP_NAME, __version__
from fastprint.logging_setup import install_crash_hooks, log_environment_snapshot, setup_logging
from fastprint.paths import AppPaths, get_app_paths, unblock_bundle_files
from fastprint.printer_discovery import get_default_printer_name, list_printers
from fastprint.webui.bridge import FastPrintApi

logger = logging.getLogger("fastprint.window")

_COALESCE_LATEST_EVENTS = frozenset({"state", "progress", "scanProgress"})
_SINGLE_INSTANCE_MUTEX_NAME = "Global\\FastPrint_SingleInstance_v2"
_ERROR_ALREADY_EXISTS = 183


class UiEventBus:
    """Bộ đẩy sự kiện Python -> JS bất đồng bộ, gộp (coalesce) state/progress/logBatch để UI luôn mượt 60 FPS."""

    def __init__(
        self,
        dispatch: Callable[[str, Any], None],
        flush_interval_s: float = 0.05,
        max_log_batch: int = 60,
        max_log_buffer: int = 500,
    ) -> None:
        self._dispatch = dispatch
        self._flush_interval_s = max(0.01, float(flush_interval_s))
        self._max_log_batch = max(1, int(max_log_batch))
        self._max_log_buffer = max(self._max_log_batch, int(max_log_buffer))
        self._cond = threading.Condition()
        self._closed = False

        self._latest: dict[str, Any] = {}
        self._status_items: dict[str, dict[str, Any]] = {}
        self._status_meta: dict[str, Any] = {}
        self._status_dirty = False
        self._logs: deque[dict[str, Any]] = deque(maxlen=self._max_log_buffer)
        self._critical: deque[tuple[str, Any]] = deque()

        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="FastPrint-JsEmit",
        )
        self._thread.start()

    def emit(self, event_name: str, payload: Any) -> None:
        with self._cond:
            if self._closed:
                return
            if event_name == "logLine":
                if isinstance(payload, dict):
                    self._logs.append(payload)
                else:
                    self._logs.append({"level": "INFO", "message": str(payload)})
            elif event_name == "statusPatched" and isinstance(payload, dict):
                for item in payload.get("items") or ():
                    if isinstance(item, dict) and "id" in item:
                        iid = str(item["id"])
                        merged = dict(self._status_items.get(iid, {}))
                        merged.update(item)
                        self._status_items[iid] = merged
                for k, v in payload.items():
                    if k != "items":
                        self._status_meta[k] = v
                self._status_dirty = True
            elif event_name in _COALESCE_LATEST_EVENTS:
                self._latest[event_name] = payload
            else:
                self._critical.append((event_name, payload))
            self._cond.notify()

    def _drain_batch(self) -> list[tuple[str, Any]]:
        out: list[tuple[str, Any]] = []
        # Critical events first, strictly in FIFO order
        while self._critical:
            out.append(self._critical.popleft())
        # Coalesced status deltas
        if self._status_dirty:
            patch = dict(self._status_meta)
            patch["items"] = list(self._status_items.values())
            self._status_items.clear()
            self._status_meta.clear()
            self._status_dirty = False
            out.append(("statusPatched", patch))
        # Coalesced latest snapshots
        if self._latest:
            for k in ("state", "progress", "scanProgress"):
                if k in self._latest:
                    out.append((k, self._latest.pop(k)))
            for k, v in list(self._latest.items()):
                out.append((k, self._latest.pop(k)))
        # Batched logs
        if self._logs:
            batch: list[dict[str, Any]] = []
            while self._logs and len(batch) < self._max_log_batch:
                batch.append(self._logs.popleft())
            out.append(("logBatch", batch))
        return out

    def _has_pending(self) -> bool:
        return bool(self._critical or self._status_dirty or self._latest or self._logs)

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._closed and not self._has_pending():
                    self._cond.wait(timeout=0.25)
                if self._closed and not self._has_pending():
                    return
                # Small coalescing window if only logs/progress/status arrived
                if not self._critical and not self._closed:
                    self._cond.wait(timeout=self._flush_interval_s)
                batch = self._drain_batch()

            for name, payload in batch:
                try:
                    self._dispatch(name, payload)
                except Exception:
                    pass

    def flush(self, timeout_s: float = 1.0) -> None:
        deadline = time.monotonic() + max(0.05, timeout_s)
        while time.monotonic() < deadline:
            with self._cond:
                if not self._has_pending():
                    return
            time.sleep(0.01)

    def close(self, timeout_s: float = 1.0) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout_s)


def _acquire_single_instance_mutex(window_title_prefix: str = APP_NAME) -> Any | None:
    """Giữ Windows Named Mutex tránh chạy 2 cửa sổ Watch Folder in trùng. Trả handle hoặc None nếu đã mở."""
    if not sys.platform.startswith("win"):
        return object()
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        handle = kernel32.CreateMutexW(None, False, _SINGLE_INSTANCE_MUTEX_NAME)
        if not handle:
            return object()
        if kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
            # Best-effort focus existing window
            try:
                found: list[int] = []

                @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
                def _enum_cb(hwnd, _lp):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                        if window_title_prefix in buf.value:
                            found.append(int(hwnd))
                            return False
                    return True

                user32.EnumWindows(_enum_cb, 0)
                if found:
                    hwnd = found[0]
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            kernel32.CloseHandle(handle)
            return None
        return handle
    except Exception:
        return object()


def _release_mutex(handle: Any | None) -> None:
    if handle is None or not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        if isinstance(handle, int):
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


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


def run_app(paths: AppPaths | None = None, enforce_single_instance: bool = True) -> int:
    import webview

    resolved_paths = paths or get_app_paths()
    mutex_handle = None
    if enforce_single_instance and paths is None:
        mutex_handle = _acquire_single_instance_mutex(APP_NAME)
        if mutex_handle is None:
            return 0

    window_ref: list[Any] = [None]
    quitting = threading.Event()
    tray_holder: list[Any] = [None]

    def _raw_eval_js(event_name: str, payload: Any) -> None:
        win = window_ref[0]
        if win is None or quitting.is_set():
            return
        try:
            name_json = json.dumps(event_name)
            data_json = json.dumps(payload, ensure_ascii=False)
            win.evaluate_js(f"window.__fpOnEvent && window.__fpOnEvent({name_json}, {data_json});")
        except Exception:
            pass

    event_bus = UiEventBus(dispatch=_raw_eval_js)

    def _emit_to_js(event_name: str, payload: Any) -> None:
        event_bus.emit(event_name, payload)

    setup_logging(
        resolved_paths.logs_dir,
        ui_callback=lambda lvl, msg: _emit_to_js("logLine", {"level": lvl, "message": msg}),
    )
    install_crash_hooks(resolved_paths.logs_dir)

    # Run bundle MOTW unblock asynchronously so window opens immediately
    def _unblock_async() -> None:
        try:
            unblocked = unblock_bundle_files(resolved_paths)
            if unblocked > 0:
                logger.info("Đã gỡ cờ chặn tải mạng (Zone.Identifier) cho %d file DLL/EXE.", unblocked)
        except Exception as exc:
            logger.debug("Bỏ qua unblock nền: %s", exc)

    threading.Thread(target=_unblock_async, daemon=True, name="FastPrint-Unblock").start()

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
                event_bus.close()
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
            return False
        quitting.set()
        api.stop_watch_folder()
        api.shutdown()
        event_bus.close()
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
    try:
        webview.start(**start_kwargs)
    finally:
        event_bus.close()
        _release_mutex(mutex_handle)
    return 0
