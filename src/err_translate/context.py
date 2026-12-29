"""Muat potongan file sumber di sekitar baris error (opsional)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .clean import cap_long_lines, clean_text, scrub_home_paths, truncate_tail

MAX_CONTEXT_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_CONTEXT_CHARS = 6000
MAX_SNIPPET_CHARS = 3000
WINDOW_RADIUS = 5


@dataclass
class ContextBundle:
    contexts: dict[str, str] = field(default_factory=dict)
    redactions: int = 0
    warnings: list[str] = field(default_factory=list)


def _find_line_number(lines: list[str], error_text: str, path: Path, provided: str) -> int | None:
    candidates = []
    for name in dict.fromkeys((provided, str(path), path.name)):
        if not name:
            continue
        pattern = re.compile(
            rf"(?i){re.escape(name)}[^\n\d]{{0,12}}(\d+)"
        )
        for match in pattern.finditer(error_text):
            line_number = int(match.group(1))
            if 1 <= line_number <= len(lines):
                candidates.append(line_number)
                break
        if candidates:
            break
    return candidates[0] if candidates else None


def _snippet_for_file(
    path: Path, provided: str, error_text: str
) -> tuple[str | None, str | None, int]:
    """Kembalikan (snippet, pesan_error, jumlah_redaksi)."""
    try:
        if not path.exists():
            return None, f"file konteks tidak ditemukan: {provided}", 0
        if not path.is_file():
            return None, f"konteks bukan file biasa: {provided}", 0
        if path.stat().st_size > MAX_CONTEXT_FILE_BYTES:
            return None, f"file konteks terlalu besar (>2 MB): {provided}", 0
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, f"gagal membaca file konteks {provided}: {exc.strerror or exc}", 0

    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    line_number = _find_line_number(lines, error_text, path, provided)
    if line_number is not None:
        start = max(0, line_number - 1 - WINDOW_RADIUS)
        end = min(len(lines), line_number + WINDOW_RADIUS)
    elif len(lines) <= 80:
        start, end = 0, len(lines)
    else:
        start, end = 0, 40

    numbered = "\n".join(
        f"{index + 1:>4}: {lines[index]}" for index in range(start, end)
    )
    snippet, redactions = clean_text(numbered)
    snippet = cap_long_lines(snippet, 500).strip()
    snippet, _ = truncate_tail(snippet, MAX_SNIPPET_CHARS)
    return snippet, None, redactions


def collect_file_contexts(
    paths: list[str], error_text: str, *, max_total_chars: int = MAX_TOTAL_CONTEXT_CHARS
) -> ContextBundle:
    """Baca file konteks, ambil jendela di sekitar baris error, lalu sanitasi."""
    bundle = ContextBundle()
    remaining = max(0, max_total_chars)
    for provided in paths:
        path = Path(provided).expanduser()
        label = scrub_home_paths(provided)
        if label in bundle.contexts:
            continue
        if remaining <= 0:
            bundle.warnings.append("batas total konteks file tercapai; sisanya dilewati")
            break

        snippet, warning, redactions = _snippet_for_file(path, provided, error_text)
        if warning:
            bundle.warnings.append(warning)
            continue
        if not snippet:
            bundle.warnings.append(f"file konteks kosong: {provided}")
            continue

        snippet, _ = truncate_tail(snippet, min(MAX_SNIPPET_CHARS, remaining))
        bundle.contexts[label] = snippet
        bundle.redactions += redactions
        remaining -= len(snippet)
    return bundle
