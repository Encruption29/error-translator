from __future__ import annotations

from pathlib import Path

from err_translate.context import collect_file_contexts


def test_file_context_window_around_error_line_and_redacts(tmp_path: Path) -> None:
    source = tmp_path / "app.py"
    lines = [f"line_{i} = {i}" for i in range(1, 31)]
    lines[11] = 'password = "hunter2"  # line 12'
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")
    error = f'  File "{source}", line 12, in <module>\nValueError: bad password'

    bundle = collect_file_contexts([str(source)], error)

    assert bundle.warnings == []
    snippet = bundle.contexts[str(source)]
    assert "7: line_7 = 7" in snippet
    assert "12: password = \"[REDACTED]\"" in snippet
    assert "17: line_17 = 17" in snippet
    assert "18:" not in snippet
    assert bundle.redactions == 1


def test_file_context_uses_basename_reference(tmp_path: Path) -> None:
    source = tmp_path / "index.js"
    source.write_text("\n".join(f"console.log({i})" for i in range(50)))
    error = "at Object.<anonymous> (index.js:42:5)"
    bundle = collect_file_contexts([str(source)], error)
    snippet = bundle.contexts[str(source)]
    assert "37: console.log(36)" in snippet
    assert "42: console.log(41)" in snippet
    assert "47: console.log(46)" in snippet


def test_file_context_without_line_reference(tmp_path: Path) -> None:
    small = tmp_path / "small.txt"
    small.write_text("a\nb\nc\n")
    bundle = collect_file_contexts([str(small)], "some error")
    assert "1: a" in bundle.contexts[str(small)]
    assert "3: c" in bundle.contexts[str(small)]

    big = tmp_path / "big.txt"
    big.write_text("\n".join(f"line {i}" for i in range(100)))
    bundle2 = collect_file_contexts([str(big)], "some error")
    snippet = bundle2.contexts[str(big)]
    assert "40: line 39" in snippet
    assert "41:" not in snippet


def test_file_context_missing_and_duplicate_and_budget(tmp_path: Path) -> None:
    source = tmp_path / "a.txt"
    source.write_text("x" * 500)
    missing = tmp_path / "nope.txt"

    bundle = collect_file_contexts(
        [str(missing), str(source), str(source)], "error", max_total_chars=50
    )
    assert any("tidak ditemukan" in warning for warning in bundle.warnings)
    assert len(bundle.contexts) == 1
    assert len(bundle.contexts[str(source)]) <= 50
    assert not any("duplikat" in warning for warning in bundle.warnings)


def test_file_context_budget_stops_extra_files(tmp_path: Path) -> None:
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("a" * 100)
    second.write_text("b" * 100)
    bundle = collect_file_contexts(
        [str(first), str(second)], "error", max_total_chars=20
    )
    assert list(bundle.contexts) == [str(first)]
    assert any("batas total" in warning for warning in bundle.warnings)


def test_file_context_directory_is_rejected(tmp_path: Path) -> None:
    bundle = collect_file_contexts([str(tmp_path)], "error")
    assert bundle.contexts == {}
    assert any("bukan file biasa" in warning for warning in bundle.warnings)
