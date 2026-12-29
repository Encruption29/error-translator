from __future__ import annotations

import pytest

from err_translate.clean import (
    cap_long_lines,
    clean_text,
    normalize_newlines,
    prepare_error,
    redact_secrets,
    sanitize_inline,
    scrub_home_paths,
    select_relevant_lines,
    strip_ansi,
    truncate_tail,
)

FAKE_GOOGLE_KEY = "AIza" + "A1b2C3d4E5" * 4
FAKE_OPENAI_KEY = "sk-" + "x" * 32
FAKE_GITHUB_TOKEN = "ghp_" + "B" * 32


def test_strip_ansi_and_normalize() -> None:
    raw = "\x1b[31mERROR\x1b[0m\r\nnext\rline\x00"
    out = normalize_newlines(strip_ansi(raw))
    assert out == "ERROR\nnext\nline"


def test_scrub_home_paths() -> None:
    text = "/home/encruption/app/main.py /Users/raihan/x C:\\Users\\Raihan\\file.txt"
    out = scrub_home_paths(text)
    assert "encruption" not in out
    assert "raihan" not in out.lower()
    assert out.startswith("~/app/main.py")
    assert "%USERPROFILE%\\file.txt" in out


@pytest.mark.parametrize(
    "secret,placeholder",
    [
        (FAKE_GOOGLE_KEY, "[REDACTED_GOOGLE_API_KEY]"),
        (FAKE_OPENAI_KEY, "[REDACTED_API_KEY]"),
        (FAKE_GITHUB_TOKEN, "[REDACTED_GITHUB_TOKEN]"),
        ("ghp_" + "C" * 32, "[REDACTED_GITHUB_TOKEN]"),
        ("xoxb-1234567890-abcdef", "[REDACTED_SLACK_TOKEN]"),
        ("AKIA" + "ABCDEFGHIJKLMNOP", "[REDACTED_AWS_KEY]"),
        ("sk_live_" + "a1b2c3d4e5f6g7h8i9", "[REDACTED_STRIPE_KEY]"),
    ],
)
def test_redact_known_tokens(secret: str, placeholder: str) -> None:
    out, count = redact_secrets(f"request failed with {secret} in log")
    assert secret not in out
    assert placeholder in out
    assert count == 1


def test_redact_assignments_and_json() -> None:
    text = (
        'password=hunter2 user=ok\n'
        '{"password": "my secret", "token": "abc123", "tokenizer": "keep"}\n'
        "export GEMINI_API_KEY=" + FAKE_GOOGLE_KEY
    )
    out, count = redact_secrets(text)
    assert "hunter2" not in out
    assert "my secret" not in out
    assert "abc123" not in out
    assert "tokenizer" in out and '"keep"' in out
    assert FAKE_GOOGLE_KEY not in out
    assert count == 4


def test_redact_auth_url_and_bearer() -> None:
    text = (
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz\n"
        "Proxy-Authorization: Basic dXNlcjpwYXNz\n"
        "Cookie: session=rahasia-cookie\n"
        "https://user:pass@example.com/path?token=abc&x=1\n"
        "postgres://admin:secret@db.local:5432/app\n"
    )
    out, count = redact_secrets(text)
    assert "abcdefghijklmnopqrstuvwxyz" not in out
    assert "dXNlcjpwYXNz" not in out
    assert "rahasia-cookie" not in out
    assert ":pass@" not in out
    assert "token=abc" not in out
    assert "admin:secret" not in out
    assert out.count("[REDACTED]") >= 6
    assert count >= 6


def test_redact_private_key_block() -> None:
    text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----"
    out, count = redact_secrets(text)
    assert out == "[REDACTED_PRIVATE_KEY]"
    assert count == 1


def test_redaction_is_idempotent_and_does_not_false_positive() -> None:
    once, first = clean_text("token=" + FAKE_OPENAI_KEY + " tokenizer=hello")
    twice, second = clean_text(once)
    assert first == 1
    assert second == 0
    assert once == twice
    assert "tokenizer=hello" in twice


def test_select_relevant_lines_keeps_error_and_tail() -> None:
    lines = [f"line-{i:04d}" for i in range(200)]
    lines[3] = "ERROR: boom happened here"
    text = "\n".join(lines)
    out = select_relevant_lines(text, tail_lines=40)
    assert "ERROR: boom happened here" in out
    assert "line-0199" in out
    assert "line-0160" in out
    assert "line-0159" not in out
    assert "line-0050" not in out
    assert "baris tidak relevan dihapus" in out


def test_select_relevant_short_log_kept_whole() -> None:
    text = "first\nsecond\nthird"
    assert select_relevant_lines(text, tail_lines=40) == text


def test_prepare_error_redacts_before_truncating() -> None:
    raw = (
        ("noise " + ("x" * 120) + "\n") * 5000
        + "fatal: token=" + FAKE_OPENAI_KEY + "\n"
    )
    result = prepare_error(raw, max_chars=1000)
    assert FAKE_OPENAI_KEY not in result.text
    assert len(result.text) <= 1000
    assert result.truncated is True
    assert result.redactions == 1
    assert result.original_chars == len(raw)


def test_prepare_error_large_5mb_with_ansi_and_fake_token() -> None:
    raw = (
        "\x1b[31mERROR\x1b[0m auth failed password=hunter2\n"
        + ("\x1b[2mnormal log line\x1b[0m\n" * 220000)
    )
    assert len(raw) > 5_000_000
    result = prepare_error(raw, max_chars=5000)
    assert "hunter2" not in result.text
    assert "password=[REDACTED]" in result.text
    assert "ERROR" in result.text
    assert len(result.text) <= 5000
    assert result.original_chars > 5_000_000
    assert result.redactions == 1


def test_prepare_error_title_case_error_marker() -> None:
    raw = ("ok\n" * 100) + "TypeError: x is not a function\n" + ("tail\n" * 10)
    out = prepare_error(raw, max_chars=1000).text
    assert "TypeError: x is not a function" in out


def test_prepare_error_empty_and_invalid_limits() -> None:
    assert prepare_error("").text == ""
    with pytest.raises(ValueError):
        prepare_error("x", max_chars=0)


def test_cap_long_lines_and_truncate_tail() -> None:
    out = cap_long_lines("a" * 50, max_line_chars=10)
    assert out == "a" * 10 + " ... [baris dipotong]"
    truncated, flag = truncate_tail("abcdefghij", max_chars=5)
    assert flag is True
    assert len(truncated) <= 5
    same, flag2 = truncate_tail("abc", max_chars=5)
    assert same == "abc" and flag2 is False


def test_sanitize_inline() -> None:
    out, count = sanitize_inline("  echo " + FAKE_GOOGLE_KEY + "  ", max_chars=12)
    assert count == 1
    assert FAKE_GOOGLE_KEY not in out
    assert "dipotong" in out
