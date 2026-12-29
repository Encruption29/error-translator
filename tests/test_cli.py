from __future__ import annotations

import io
import json
import sys
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from err_translate import cli
from err_translate.gemini import MissingAPIKeyError, QuotaExceededError, TranslationError
from err_translate.prompts import Explanation

_ORIGINAL_LOAD_ENV = cli._load_env


class FakeStdin(io.StringIO):
    def __init__(self, text: str = "", tty: bool = False) -> None:
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def sample() -> Explanation:
    return Explanation(
        summary="Ringkasan error.",
        cause="Penyebab error.",
        steps=["Langkah satu.", "Langkah dua."],
        example="perbaiki()",
    )


@pytest.fixture(autouse=True)
def _no_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_load_env", lambda: None)


def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    stdin_text: str = "",
    *,
    tty: bool = False,
) -> int:
    monkeypatch.setattr(sys, "stdin", FakeStdin(stdin_text, tty=tty))
    return cli.main(argv)


def install_fake_explain(
    monkeypatch: pytest.MonkeyPatch, result: Explanation | None = None
) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake(text: str, **kwargs: Any) -> Explanation:
        captured["text"] = text
        captured.update(kwargs)
        return result or sample()

    monkeypatch.setattr(cli, "explain_error", fake)
    return captured


def test_help_and_version_work_without_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(SystemExit) as info:
        cli.main(["--help"])
    assert info.value.code == 0
    out = capsys.readouterr().out
    assert "--max-chars" in out
    assert "--file-context" in out
    assert "GEMINI_API_KEY" in out

    with pytest.raises(SystemExit) as info2:
        cli.main(["--version"])
    assert info2.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_stdin_text_output_and_warnings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captured = install_fake_explain(monkeypatch)
    code = run_cli(monkeypatch, [], "TypeError: x is not a function\n")
    assert code == 0
    assert "TypeError: x is not a function" in captured["text"]
    assert captured["lang"] == "id"
    assert captured["model"] == "gemini-3.5-flash-lite"
    assert captured["command"] is None
    assert captured["file_contexts"] is None

    out, err = capsys.readouterr()
    assert "Ringkasan : Ringkasan error." in out
    assert "1. Langkah satu." in out
    assert "\033[" not in out
    assert "Free tier Gemini" in err


def test_json_output_is_clean_and_keys_ordered(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install_fake_explain(monkeypatch)
    code = run_cli(monkeypatch, ["--json"], "ValueError: bad")
    assert code == 0
    out, err = capsys.readouterr()
    data = json.loads(out)
    assert list(data) == ["summary", "cause", "steps", "example"]
    assert data["summary"] == "Ringkasan error."
    assert "\033[" not in out
    assert "Free tier Gemini" in err


def test_quiet_suppresses_info_but_not_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install_fake_explain(monkeypatch)
    assert run_cli(monkeypatch, ["--quiet"], "ValueError: bad") == 0
    out, err = capsys.readouterr()
    assert out.strip()
    assert err == ""

    def fail(*args: Any, **kwargs: Any) -> Explanation:
        raise TranslationError("API gagal")

    monkeypatch.setattr(cli, "explain_error", fail)
    assert run_cli(monkeypatch, ["--quiet"], "ValueError: bad") == 1
    _, err2 = capsys.readouterr()
    assert "[x] API gagal" in err2


def test_file_input_and_secret_redaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "sk-" + "a" * 32
    log = tmp_path / "error.log"
    log.write_text(f"ERROR failed password=hunter2 token={secret}\n", encoding="utf-8")
    captured = install_fake_explain(monkeypatch)

    assert run_cli(monkeypatch, ["--file", str(log)]) == 0
    sent = captured["text"]
    assert "hunter2" not in sent
    assert secret not in sent
    assert "password=[REDACTED]" in sent
    _, err = capsys.readouterr()
    assert "2 rahasia disensor" in err


def test_file_dash_reads_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captured = install_fake_explain(monkeypatch)
    assert run_cli(monkeypatch, ["--file", "-"], "boom error") == 0
    assert "boom error" in captured["text"]


def test_stack_and_cmd_context_are_sanitized(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "AIza" + "Z" * 30
    captured = install_fake_explain(monkeypatch)
    code = run_cli(
        monkeypatch,
        ["--cmd", f"curl -H 'Authorization: Bearer {secret}' url", "--stack", "TypeError: x"],
    )
    assert code == 0
    assert captured["command"] is not None
    assert secret not in captured["command"]
    assert "[REDACTED_GOOGLE_API_KEY]" in captured["command"]
    assert captured["text"] == "TypeError: x"
    _, err = capsys.readouterr()
    assert "rahasia disensor" in err


def test_file_context_is_included_and_redacted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "app.py"
    source.write_text("x = 1\npassword = 'hunter2'\nraise ValueError('x')\n", encoding="utf-8")
    captured = install_fake_explain(monkeypatch)
    error = f'File "{source}", line 3, in <module>\nValueError: x'
    code = run_cli(monkeypatch, ["--file-context", str(source), "--stack", error])
    assert code == 0
    contexts = captured["file_contexts"]
    assert str(source) in contexts
    assert "3: raise ValueError" in contexts[str(source)]
    assert "hunter2" not in contexts[str(source)]
    assert "[REDACTED]" in contexts[str(source)]
    _, err = capsys.readouterr()
    assert "rahasia disensor" in err


def test_lang_en_and_max_chars_truncation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captured = install_fake_explain(monkeypatch)
    raw = ("this is a log line\n" * 500) + "ERROR: final failure\n"
    code = run_cli(
        monkeypatch, ["--lang", "en", "--max-chars", "80", "--verbose"], raw
    )
    assert code == 0
    assert captured["lang"] == "en"
    assert len(captured["text"]) <= 80
    out, err = capsys.readouterr()
    assert "Summary :" in out
    assert "Example :" in out
    assert "terpotong=True" in err
    assert "model=gemini-3.5-flash-lite" in err


def test_input_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    captured = install_fake_explain(monkeypatch)
    assert run_cli(monkeypatch, [], "   \n") == 2
    assert "kosong" in capsys.readouterr().err
    assert "text" not in captured

    assert run_cli(monkeypatch, [], tty=True) == 2
    assert "Tidak ada input error" in capsys.readouterr().err

    assert run_cli(monkeypatch, ["--file", str(tmp_path / "nope.log")]) == 2
    assert "tidak ditemukan" in capsys.readouterr().err


def test_usage_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", FakeStdin("error"))
    with pytest.raises(SystemExit) as info:
        cli.main(["--file", "a", "--stack", "b"])
    assert info.value.code == 2

    with pytest.raises(SystemExit) as info2:
        cli.main(["--max-chars", "0"])
    assert info2.value.code == 2
    assert "harus lebih dari 0" in capsys.readouterr().err


def test_missing_api_key_friendly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    code = run_cli(monkeypatch, ["--quiet"], "TypeError: x")
    assert code == 2
    _, err = capsys.readouterr()
    assert "GEMINI_API_KEY belum diisi" in err
    assert "Traceback" not in err


def test_translation_and_quota_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def raise_quota(*args: Any, **kwargs: Any) -> Explanation:
        raise QuotaExceededError("Kuota harian habis.")

    monkeypatch.setattr(cli, "explain_error", raise_quota)
    assert run_cli(monkeypatch, ["--quiet"], "error") == 1
    assert "Kuota harian habis." in capsys.readouterr().err


def test_unexpected_error_is_safe_and_verbose_option(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "ghp_" + "Q" * 30

    def boom(*args: Any, **kwargs: Any) -> Explanation:
        raise RuntimeError(f"rusak {secret}")

    monkeypatch.setattr(cli, "explain_error", boom)
    assert run_cli(monkeypatch, [], "error") == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "kesalahan tak terduga" in err
    assert secret not in err

    captured = install_fake_explain(monkeypatch)
    assert run_cli(monkeypatch, ["--quiet"], "error") == 0
    assert "text" in captured
    monkeypatch.setattr(cli, "explain_error", boom)
    assert run_cli(monkeypatch, ["--verbose"], "error") == 1
    _, err2 = capsys.readouterr()
    assert "Kesalahan internal: RuntimeError" in err2
    assert secret not in err2


def test_use_color_logic(monkeypatch: pytest.MonkeyPatch) -> None:
    class TTY:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(cli.sys, "stdout", TTY())
    monkeypatch.delenv("NO_COLOR", raising=False)
    args = Namespace(no_color=False, json=False)
    assert cli._use_color(args) is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli._use_color(args) is False
    monkeypatch.delenv("NO_COLOR")
    assert cli._use_color(Namespace(no_color=True, json=False)) is False
    assert cli._use_color(Namespace(no_color=False, json=True)) is False


def test_load_env_reads_cwd_and_project_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    cwd = tmp_path / "work"
    project.mkdir()
    cwd.mkdir()
    (project / ".env").write_text("GEMINI_API_KEY=from-project\n", encoding="utf-8")
    (cwd / ".env").write_text("GEMINI_API_KEY=from-cwd\n", encoding="utf-8")
    monkeypatch.setattr(cli, "PROJECT_ROOT", project)
    monkeypatch.chdir(cwd)
    # Ganti objek environ sementara agar load_dotenv tidak meninggalkan
    # variabel palsu di environment test berikutnya.
    monkeypatch.setattr(cli.os, "environ", {})

    _ORIGINAL_LOAD_ENV()
    assert cli.os.environ["GEMINI_API_KEY"] == "from-cwd"

    cli.os.environ.clear()
    cli.os.environ["GEMINI_API_KEY"] = "from-shell"
    _ORIGINAL_LOAD_ENV()
    assert cli.os.environ["GEMINI_API_KEY"] == "from-shell"
