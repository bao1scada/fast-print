# -*- coding: utf-8 -*-
"""Tests cho luồng kéo-thả bất đồng bộ (two-phase add_paths + itemsPatched) và khởi động trì hoãn."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from pypdf import PdfWriter

from fastprint.paths import get_app_paths
from fastprint.webui.bridge import FastPrintApi


def _make_pdf(path: Path, pages: int = 1, password: str | None = None) -> Path:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=595, height=842)
    if password:
        w.encrypt(password)
    with open(path, "wb") as f:
        w.write(f)
    return path


def test_add_paths_20_pdfs_async_patch_and_manual_order(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    cond = threading.Condition()
    events: list[tuple[str, Any]] = []

    def _emit(name: str, payload: Any) -> None:
        with cond:
            events.append((name, payload))
            cond.notify_all()

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=True)
    try:
        api.update_settings({"sort_mode": "manual"})

        # Build 20 PDFs in strictly reversed alphabetical order
        pdf_paths: list[Path] = []
        expected_pages: dict[str, int] = {}
        for i in range(20):
            letter = chr(ord("t") - i)
            name = f"{letter}_{i:02d}.pdf"
            pages = (i % 5) + 1
            p = _make_pdf(tmp_path / name, pages=pages)
            pdf_paths.append(p)
            expected_pages[name] = pages

        state = api.add_paths([str(p) for p in pdf_paths], recursive=False)
        assert state["total_items"] == 20
        assert [it["name"] for it in state["items"]] == [p.name for p in pdf_paths]

        deadline = time.monotonic() + 10.0
        with cond:
            while time.monotonic() < deadline:
                cur_items = api.get_state()["items"]
                if all(it["source_page_count"] == expected_pages[it["name"]] for it in cur_items):
                    break
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    cond.wait(timeout=min(remaining, 0.25))

        final_state = api.get_state()
        assert [it["name"] for it in final_state["items"]] == [p.name for p in pdf_paths]
        for it in final_state["items"]:
            assert it["source_page_count"] == expected_pages[it["name"]]
            assert it["password_required"] is False
            assert it["status"] == "pending"

        expected_total = sum(expected_pages.values())
        assert final_state["known_pages"] == expected_total
        assert final_state["locked_count"] == 0

        with cond:
            patches = [payload for name, payload in events if name == "itemsPatched"]
        assert len(patches) >= 1
        for patch in patches:
            assert set(patch.keys()) == {"items", "known_pages", "locked_count"}
            assert isinstance(patch["items"], list) and len(patch["items"]) >= 1
            for pit in patch["items"]:
                assert set(pit.keys()) == {
                    "id",
                    "source_page_count",
                    "password_required",
                    "status",
                    "error_message",
                }
        assert patches[-1]["known_pages"] == expected_total
        assert patches[-1]["locked_count"] == 0
    finally:
        api.shutdown()


def test_add_paths_password_protected_pdf_patched(tmp_path: Path):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    cond = threading.Condition()
    patches: list[dict[str, Any]] = []

    def _emit(name: str, payload: Any) -> None:
        if name == "itemsPatched":
            with cond:
                patches.append(payload)
                cond.notify_all()

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=True)
    try:
        enc_pdf = _make_pdf(tmp_path / "secret.pdf", pages=2, password="password123")
        state = api.add_paths([str(enc_pdf)], recursive=False)
        assert state["total_items"] == 1

        deadline = time.monotonic() + 10.0
        with cond:
            while not patches and time.monotonic() < deadline:
                cond.wait(timeout=min(deadline - time.monotonic(), 0.25))

        assert len(patches) >= 1
        patch = patches[-1]
        assert set(patch.keys()) == {"items", "known_pages", "locked_count"}
        assert patch["locked_count"] == 1
        assert patch["known_pages"] == 0
        pit = patch["items"][0]
        assert set(pit.keys()) == {
            "id",
            "source_page_count",
            "password_required",
            "status",
            "error_message",
        }
        assert pit["password_required"] is True
        assert pit["source_page_count"] is None
        assert pit["error_message"]

        final_state = api.get_state()
        assert final_state["locked_count"] == 1
        assert final_state["items"][0]["password_required"] is True
    finally:
        api.shutdown()


def test_deferred_startup_probe_non_blocking(tmp_path: Path, monkeypatch):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    cond = threading.Condition()
    state_events: list[dict[str, Any]] = []

    def _slow_list_printers():
        time.sleep(0.35)
        return []

    def _emit(name: str, payload: Any) -> None:
        if name == "state":
            with cond:
                state_events.append(payload)
                cond.notify_all()

    monkeypatch.setattr("fastprint.webui.bridge.list_printers", _slow_list_printers)
    monkeypatch.setattr("fastprint.webui.bridge.is_office_available", lambda: False)

    t0 = time.monotonic()
    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=True)
    elapsed = time.monotonic() - t0
    try:
        assert elapsed < 0.25, f"__init__ blocked for {elapsed:.3f}s"
        assert api.office_available is True
        assert api._init_done.wait(timeout=3.0)
        assert api.office_available is False

        deadline = time.monotonic() + 2.0
        with cond:
            while not state_events and time.monotonic() < deadline:
                cond.wait(timeout=min(deadline - time.monotonic(), 0.1))
        assert len(state_events) >= 1
        assert state_events[-1]["office_available"] is False
    finally:
        api.shutdown()


def test_clear_queue_invalidates_pending_probe(tmp_path: Path, monkeypatch):
    paths = get_app_paths(override_data_dir=tmp_path / "data")
    started = threading.Event()
    release = threading.Event()
    patches: list[dict[str, Any]] = []

    def _emit(name: str, payload: Any) -> None:
        if name == "itemsPatched":
            patches.append(payload)

    api = FastPrintApi(paths=paths, emitter=_emit, defer_startup_probe=True)
    try:
        pdf = _make_pdf(tmp_path / "slow.pdf", pages=4)
        real_check = api.converter.convert_pdf_check

        def _gated_check(fpath: Path, password=None, password_candidates=None):
            started.set()
            release.wait(timeout=5.0)
            return real_check(fpath, password=password, password_candidates=password_candidates)

        monkeypatch.setattr(api.converter, "convert_pdf_check", _gated_check)

        state = api.add_paths([str(pdf)], recursive=False)
        assert state["total_items"] == 1
        assert state["items"][0]["source_page_count"] is None
        assert started.wait(timeout=3.0)

        api.clear_queue()
        assert api.get_state()["total_items"] == 0
        release.set()
        time.sleep(0.25)

        assert patches == []
        assert api.get_state()["total_items"] == 0
    finally:
        release.set()
        api.shutdown()
