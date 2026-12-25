# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from fastprint.paths import unblock_zone_identifiers


def test_unblock_zone_identifiers_clean_files(tmp_path: Path) -> None:
    (tmp_path / "sample.dll").write_bytes(b"mz")
    (tmp_path / "notes.txt").write_text("clean", encoding="utf-8")
    assert unblock_zone_identifiers([tmp_path]) == 0


def test_unblock_zone_identifiers_removes_motw_on_windows(tmp_path: Path) -> None:
    if not sys.platform.startswith("win"):
        pytest.skip("NTFS Zone.Identifier streams are Windows-only")

    dll = tmp_path / "sample.dll"
    dll.write_bytes(b"mz")
    ads_path = f"{dll}:Zone.Identifier"
    try:
        with open(ads_path, "w", encoding="utf-8") as fh:
            fh.write("[ZoneTransfer]\r\nZoneId=3\r\n")
    except OSError:
        pytest.skip("Filesystem does not support alternate data streams")

    assert os.path.exists(ads_path)
    assert unblock_zone_identifiers([tmp_path]) == 1
    assert not os.path.exists(ads_path)
