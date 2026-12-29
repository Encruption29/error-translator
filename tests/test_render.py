from __future__ import annotations

import json

import pytest

from err_translate.prompts import Explanation
from err_translate.render import (
    ResponseFormatError,
    parse_explanation,
    render_json,
    render_text,
)


def sample() -> Explanation:
    return Explanation(
        summary="Modul tidak ditemukan.",
        cause="Nama file salah huruf besar.",
        steps=["Cek nama file.", "Ganti import."],
        example="import { x } from './Foo'",
    )


def test_parse_plain_and_fenced_json() -> None:
    payload = json.dumps(sample().model_dump())
    assert parse_explanation(payload) == sample()
    fenced = "```json\n" + payload + "\n```"
    assert parse_explanation(fenced) == sample()
    with_prose = "Berikut jawabannya:\n" + payload + "\nSemoga membantu."
    assert parse_explanation(with_prose) == sample()


def test_parse_normalizes_steps_string_and_bullets() -> None:
    payload = json.dumps(
        {
            "summary": "S",
            "cause": "C",
            "steps": "1. Langkah satu\n- Langkah dua\n\n3) Langkah tiga",
            "example": None,
        }
    )
    result = parse_explanation(payload)
    assert result.steps == ["Langkah satu", "Langkah dua", "Langkah tiga"]
    assert result.example == ""


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "bukan json",
        "[]",
        '{"summary": "S", "cause": "C", "steps": [] , "example": "E"}',
        '{"summary": "", "cause": "C", "steps": ["a"], "example": "E"}',
        '{"summary": "S", "cause": "C", "steps": [1], "example": "E"}',
        '{"summary": "S", "cause": "C", "steps": ["a"], "example": 12}',
        '{"summary": "S", "cause": "C", "steps": ["a"]}',
    ],
)
def test_parse_rejects_bad_payloads(raw: str) -> None:
    with pytest.raises(ResponseFormatError):
        parse_explanation(raw)


def test_render_text_indonesian_and_english() -> None:
    out = render_text(sample(), lang="id", color=False)
    assert "Ringkasan : Modul tidak ditemukan." in out
    assert "Penyebab  : Nama file salah huruf besar." in out
    assert "Perbaikan :" in out
    assert "  1. Cek nama file." in out
    assert "  2. Ganti import." in out
    assert "Contoh    :" in out
    assert "  import { x } from './Foo'" in out
    assert "\033[" not in out

    out_en = render_text(sample(), lang="en", color=False)
    assert "Summary : Modul tidak ditemukan." in out_en
    assert "Cause   : Nama file salah huruf besar." in out_en
    assert "Fix     :" in out_en
    assert "Example :" in out_en
    assert "\033[" not in out_en


def test_render_text_with_color_has_ansi() -> None:
    out = render_text(sample(), lang="id", color=True)
    assert "\033[" in out
    assert out.endswith("\033[0m") or "\033[0m" in out


def test_render_text_empty_example_shows_dash() -> None:
    exp = sample()
    exp.example = ""
    assert "  -" in render_text(exp, color=False)


def test_render_json_keys_and_stable_order() -> None:
    raw = render_json(sample())
    data = json.loads(raw)
    assert list(data) == ["summary", "cause", "steps", "example"]
    assert data["steps"] == ["Cek nama file.", "Ganti import."]
    assert "Modul tidak ditemukan." in raw
