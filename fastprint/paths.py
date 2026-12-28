# -*- coding: utf-8 -*-
"""Quản lý đường dẫn ứng dụng, dữ liệu, thư viện ngoài (SumatraPDF) và HDSD."""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from fastprint import APP_SHORT_NAME


@dataclass(frozen=True)
class AppPaths:
    app_dir: Path
    bundle_dir: Path
    data_dir: Path
    logs_dir: Path
    cache_dir: Path
    settings_file: Path


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _fallback_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_SHORT_NAME
    return Path.home() / ".local" / "share" / APP_SHORT_NAME


def get_app_paths(override_data_dir: Path | None = None) -> AppPaths:
    """Xác định thư mục ứng dụng, bundle (PyInstaller _internal) và dữ liệu ghi được."""
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        bundle_dir = Path(getattr(sys, "_MEIPASS", app_dir)).resolve()
    else:
        app_dir = Path(__file__).resolve().parent.parent
        bundle_dir = app_dir

    if override_data_dir is not None:
        data_dir = Path(override_data_dir).resolve()
    elif _is_dir_writable(app_dir):
        data_dir = app_dir
    else:
        data_dir = _fallback_data_dir()

    logs_dir = data_dir / "logs"
    cache_dir = data_dir / "cache"
    logs_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    return AppPaths(
        app_dir=app_dir,
        bundle_dir=bundle_dir,
        data_dir=data_dir,
        logs_dir=logs_dir,
        cache_dir=cache_dir,
        settings_file=data_dir / "settings.json",
    )


def locate_sumatra_pdf(paths: AppPaths | None = None) -> Path | None:
    """Tìm SumatraPDF.exe theo thứ tự ưu tiên: bản nhúng -> cùng thư mục -> PATH -> Program Files."""
    resolved = paths or get_app_paths()
    candidates: list[Path] = [
        resolved.app_dir / "bin" / "SumatraPDF.exe",
        resolved.bundle_dir / "bin" / "SumatraPDF.exe",
        resolved.app_dir / "SumatraPDF.exe",
        resolved.bundle_dir / "SumatraPDF.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    found = shutil.which("SumatraPDF.exe")
    if found:
        return Path(found)

    if sys.platform.startswith("win"):
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key)
            if not base:
                continue
            p = Path(base) / "SumatraPDF" / "SumatraPDF.exe"
            if p.is_file():
                return p
    return None


def locate_user_guide(paths: AppPaths | None = None) -> Path | None:
    """Tìm tài liệu hướng dẫn sử dụng tiếng Việt đi kèm ứng dụng."""
    resolved = paths or get_app_paths()
    candidates: list[Path] = [
        resolved.app_dir / "HUONG_DAN_SU_DUNG.txt",
        resolved.bundle_dir / "HUONG_DAN_SU_DUNG.txt",
        resolved.app_dir / "HUONG_DAN_SU_DUNG.md",
        resolved.bundle_dir / "HUONG_DAN_SU_DUNG.md",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def unblock_zone_identifiers(roots: list[Path] | tuple[Path, ...]) -> int:
    """Gỡ luồng ADS `:Zone.Identifier` (Mark-of-the-Web) khỏi file .dll/.pyd/.exe trong các thư mục chỉ định."""
    target_exts = {".dll", ".pyd", ".exe"}
    seen: set[Path] = set()
    unblocked = 0
    for root in roots:
        try:
            resolved_root = Path(root).resolve()
        except OSError:
            continue
        if resolved_root in seen or not resolved_root.is_dir():
            continue
        seen.add(resolved_root)
        for dirpath, _dirnames, filenames in os.walk(resolved_root):
            for filename in filenames:
                if os.path.splitext(filename)[1].lower() not in target_exts:
                    continue
                full_path = os.path.join(dirpath, filename)
                try:
                    os.remove(f"{full_path}:Zone.Identifier")
                    unblocked += 1
                except OSError:
                    pass
    return unblocked


def to_long_path(path: Path | str) -> str:
    """Chuẩn hóa đường dẫn dài Windows (\\\\?\\ và \\\\?\\UNC\\) khi >= 240 ký tự."""
    raw = str(path)
    if not sys.platform.startswith("win") or not raw:
        return raw
    if raw.startswith("\\\\?\\"):
        return raw
    if len(raw) < 240:
        return raw
    abs_path = os.path.abspath(raw)
    if abs_path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_path[2:]
    return "\\\\?\\" + abs_path


def unblock_bundle_files(paths: AppPaths) -> int:
    """Tự động gỡ cờ chặn tải mạng trên Windows khi chạy bản đóng gói (có marker tránh quét lại mỗi lần mở)."""
    if not sys.platform.startswith("win") or not getattr(sys, "frozen", False):
        return 0
    from fastprint import __version__

    marker = paths.data_dir / f".zone_unblocked_{__version__}"
    if marker.is_file():
        return 0
    count = unblock_zone_identifiers((paths.bundle_dir, paths.app_dir))
    try:
        marker.write_text(str(count), encoding="utf-8")
    except OSError:
        pass
    return count
