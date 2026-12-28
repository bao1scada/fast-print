# -*- coding: utf-8 -*-
"""Đọc và lưu cấu hình ứng dụng nguyên tử vào settings.json."""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

from fastprint.models import PrintSettings

logger = logging.getLogger("fastprint.settings")


CURRENT_SETTINGS_SCHEMA_VERSION = 2


def load_settings(path: Path) -> PrintSettings:
    """Đọc PrintSettings từ JSON. Nếu file hỏng, tự sao lưu *.corrupt.<ts> và trả về mặc định."""
    target = Path(path)
    if not target.is_file():
        logger.debug("Chưa có file cấu hình %s — dùng cấu hình mặc định.", target)
        return PrintSettings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        settings = PrintSettings.from_dict(raw)
        if isinstance(raw, dict):
            try:
                raw_schema = int(raw.get("settings_schema_version", 1))
            except (TypeError, ValueError):
                raw_schema = 1
            if raw_schema < CURRENT_SETTINGS_SCHEMA_VERSION:
                settings.settings_schema_version = CURRENT_SETTINGS_SCHEMA_VERSION
                if raw.get("pipeline_print") is True:
                    settings.pipeline_print = False
                    logger.info(
                        "Di chuyển cấu hình v2.0.x -> v2.1.0: tắt mặc định 'In gối đầu' để tránh chen lệnh trên máy in dùng chung."
                    )
                    save_settings(settings, target)
        logger.debug("Đã nạp cấu hình từ %s", target)
        return settings
    except Exception as exc:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = target.with_name(f"{target.name}.corrupt.{stamp}")
        try:
            os.replace(target, backup)
            logger.warning(
                "File cấu hình %s bị lỗi (%s). Đã sao lưu thành %s và dùng cấu hình mặc định.",
                target,
                exc,
                backup,
            )
        except OSError:
            logger.warning(
                "File cấu hình %s bị lỗi (%s), không thể sao lưu. Dùng cấu hình mặc định.",
                target,
                exc,
            )
        return PrintSettings()


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Ghi file text nguyên tử (file tạm + fsync + os.replace) tránh hỏng dữ liệu khi crash/mất điện."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.stem}_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_settings(settings: PrintSettings, path: Path) -> None:
    """Ghi PrintSettings nguyên tử (ghi file tạm rồi os.replace)."""
    target = Path(path)
    payload = json.dumps(settings.to_dict(), ensure_ascii=False, indent=2)
    atomic_write_text(target, payload, encoding="utf-8")
    logger.debug("Đã lưu cấu hình vào %s", target)
