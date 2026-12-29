"""Smoke test live — hanya jalan jika RUN_LIVE_TESTS=1 dan API key tersedia."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from err_translate.gemini import explain_error


def test_live_gemini_smoke() -> None:
    if os.getenv("RUN_LIVE_TESTS") != "1":
        pytest.skip("set RUN_LIVE_TESTS=1 untuk menjalankan live test")
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    if not os.getenv("GEMINI_API_KEY"):
        pytest.skip("GEMINI_API_KEY tidak tersedia")

    result = explain_error(
        "ModuleNotFoundError: No module named 'contoh_modul'",
        lang="id",
    )
    assert result.summary.strip()
    assert result.cause.strip()
    assert len(result.steps) >= 1
    assert isinstance(result.example, str)
