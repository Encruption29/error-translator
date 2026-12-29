"""Parsing jawaban Gemini dan render output terminal/JSON."""

from __future__ import annotations

import json
import re
from typing import Any

from .prompts import Explanation

_LABELS = {
    "id": {
        "summary": "Ringkasan",
        "cause": "Penyebab",
        "steps": "Perbaikan",
        "example": "Contoh",
    },
    "en": {
        "summary": "Summary",
        "cause": "Cause",
        "steps": "Fix",
        "example": "Example",
    },
}

_RESET = "\033[0m"
_LABEL_COLOR = "\033[1;36m"  # bold cyan lembut
_STEP_COLOR = "\033[32m"  # hijau lembut
_CODE_COLOR = "\033[2m"  # redup


class ResponseFormatError(ValueError):
    """Jawaban Gemini bukan JSON yang sesuai skema."""


def _extract_json(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    if text.startswith("{") and text.endswith("}"):
        return text
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


def _normalize_steps(value: Any) -> list[str]:
    if isinstance(value, str):
        items = value.splitlines()
    elif isinstance(value, list):
        items = value
    else:
        raise ResponseFormatError("Field 'steps' harus berupa daftar string.")

    steps: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ResponseFormatError("Setiap langkah di 'steps' harus berupa string.")
        step = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", item).strip()
        if step:
            steps.append(step)
    if not steps:
        raise ResponseFormatError("Field 'steps' tidak boleh kosong.")
    return steps


def parse_explanation(raw: str) -> Explanation:
    """Parse JSON (termasuk yang dibungkus code fence) menjadi Explanation."""
    if not raw or not raw.strip():
        raise ResponseFormatError("Respons Gemini kosong.")
    try:
        data = json.loads(_extract_json(raw))
    except json.JSONDecodeError as exc:
        raise ResponseFormatError("Respons Gemini bukan JSON yang valid.") from exc
    if not isinstance(data, dict):
        raise ResponseFormatError("Respons Gemini harus berupa objek JSON.")

    required = ("summary", "cause", "steps", "example")
    missing = [key for key in required if key not in data]
    if missing:
        raise ResponseFormatError(
            f"Respons Gemini tidak memuat field: {', '.join(missing)}."
        )

    for key in ("summary", "cause"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise ResponseFormatError(f"Field '{key}' harus string yang tidak kosong.")

    example = data["example"]
    if example is None:
        example = ""
    if not isinstance(example, str):
        raise ResponseFormatError("Field 'example' harus berupa string.")

    return Explanation(
        summary=data["summary"].strip(),
        cause=data["cause"].strip(),
        steps=_normalize_steps(data["steps"]),
        example=example.strip(),
    )


def render_text(explanation: Explanation, *, lang: str = "id", color: bool = False) -> str:
    """Render penjelasan sebagai teks ramah terminal."""
    if lang not in _LABELS:
        raise ValueError(f"Bahasa tidak didukung: {lang}")
    labels = _LABELS[lang]

    def label(name: str, width: int) -> str:
        text = f"{labels[name]:<{width}}"
        if color:
            return f"{_LABEL_COLOR}{text}{_RESET} :"
        return f"{text} :"

    width = max(len(value) for value in labels.values())
    lines = [f"{label('summary', width)} {explanation.summary}"]
    lines.append(f"{label('cause', width)} {explanation.cause}")
    lines.append(f"{label('steps', width)}")
    for index, step in enumerate(explanation.steps, start=1):
        number = f"{index}."
        if color:
            number = f"{_STEP_COLOR}{number}{_RESET}"
        lines.append(f"  {number} {step}")
    lines.append(f"{label('example', width)}")
    example_lines = explanation.example.splitlines() or ["-"]
    for line in example_lines:
        rendered = f"  {line}"
        if color:
            rendered = f"{_CODE_COLOR}{rendered}{_RESET}"
        lines.append(rendered)
    return "\n".join(lines)


def render_json(explanation: Explanation) -> str:
    """Render JSON dengan urutan kunci yang stabil."""
    return json.dumps(explanation.model_dump(), ensure_ascii=False, indent=2)
