# -*- coding: utf-8 -*-
"""Kho lưu mật khẩu PDF chỉ giữ trong bộ nhớ RAM (không bao giờ ghi ra đĩa hay log)."""
from __future__ import annotations

import os
import threading
from pathlib import Path


def _norm_path(path: Path | str) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


class PasswordStore:
    """Lưu mật khẩu PDF theo đường dẫn file và mật khẩu dùng chung tùy chọn (chỉ trên RAM)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._per_file: dict[str, str] = {}
        self._global_password: str | None = None

    def set_password(self, path: Path | str, password: str, apply_all: bool = False) -> None:
        with self._lock:
            self._per_file[_norm_path(path)] = password
            if apply_all:
                self._global_password = password

    def set_global_password(self, password: str) -> None:
        with self._lock:
            self._global_password = password

    def get_password(self, path: Path | str) -> str | None:
        with self._lock:
            key = _norm_path(path)
            if key in self._per_file:
                return self._per_file[key]
            return self._global_password

    def get_candidates(self, path: Path | str) -> list[str]:
        """Trả về danh sách mật khẩu ứng viên theo thứ tự ưu tiên (riêng file -> dùng chung)."""
        with self._lock:
            candidates: list[str] = []
            key = _norm_path(path)
            if key in self._per_file:
                candidates.append(self._per_file[key])
            if self._global_password is not None and self._global_password not in candidates:
                candidates.append(self._global_password)
            return candidates

    def remove(self, path: Path | str) -> None:
        with self._lock:
            self._per_file.pop(_norm_path(path), None)

    def clear(self) -> None:
        with self._lock:
            self._per_file.clear()
            self._global_password = None
