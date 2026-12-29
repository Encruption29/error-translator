"""Pembersih input: ANSI, path pribadi, rahasia, pemilihan baris relevan."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

REDACTED = "[REDACTED]"

# CSI, OSC, dan escape sequence umum lainnya.
_ANSI_RE = re.compile(
    r"""
    \x1b\][^\x07\x1b]*(?:\x07|\x1b\\)   # OSC
    | \x1b\[[0-?]*[ -/]*[@-~]          # CSI
    | \x1b[@-_]                         # escape 2 karakter
    """,
    re.VERBOSE,
)

_HOME_UNIX_RE = re.compile(r"(?P<prefix>(?:/home/|/Users/))[^/\s]+(?=/|$|\s)")
_HOME_WIN_RE = re.compile(r"(?i)\b[A-Z]:\\Users\\[^\\\s]+")

_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_AUTH_HEADER_RE = re.compile(
    r"(?im)^(?P<prefix>\s*(?:Proxy-)?Authorization\s*:\s*)(?:(?:Bearer|Basic|Token)\s+)?(?P<value>\S+)[^\n]*$"
)
_COOKIE_HEADER_RE = re.compile(
    r"(?im)^(?P<prefix>\s*(?:Set-)?Cookie\s*:\s*)(?P<value>\S[^\n]*)$"
)
_URL_CREDENTIAL_RE = re.compile(
    r"(?P<prefix>[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:)(?P<value>[^@\s/]+)(?P<suffix>@)"
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>[?&](?:access_token|refresh_token|token|api_key|apikey|key|secret|password|passwd|pwd|auth|authorization|client_secret)=)(?P<value>[^&#\s]+)"
)
_KNOWN_TOKEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_GOOGLE_API_KEY]"),
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}\b"), "[REDACTED_GOOGLE_TOKEN]"),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[0-9A-Za-z]{16,}\b"), "[REDACTED_STRIPE_KEY]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[REDACTED_JWT]",
    ),
]
_BEARER_RE = re.compile(
    r"(?i)\bBearer\s+(?P<value>[A-Za-z0-9._~+/=-]{12,})"
)
_SECRET_KEY = (
    r"[A-Za-z0-9_.-]*"
    r"(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|client[_-]?secret|credentials?)"
    r"(?![A-Za-z0-9])"
)
_SECRET_ASSIGN_RE = re.compile(
    rf"""(?ix)
    (?P<prefix>
        ["']?{_SECRET_KEY}["']?\s*[:=]\s*
    )
    (?:
        "(?P<dq>[^"]*)" |
        '(?P<sq>[^']*)' |
        (?P<bare>[^\s,;}}\]]+)
    )
    """
)

_ERROR_LINE_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:error|errors|exception|fatal|failed|failure|traceback|panic|"
    r"typeerror|valueerror|keyerror|attributeerror|modulenotfounderror|"
    r"importerror|syntaxerror|referenceerror|rangeerror|assertionerror|"
    r"segmentation fault|core dumped|enoent|eacces|econnrefused|caused by)\b"
    r"|\bERR!|error:|exception:"
    r")"
)

_OMISSION_MARKER = "... [baris tidak relevan dihapus] ..."


@dataclass(frozen=True)
class PreparedText:
    text: str
    redactions: int
    truncated: bool
    original_chars: int


def strip_ansi(text: str) -> str:
    """Hapus kode warna/escape ANSI."""
    return _ANSI_RE.sub("", text)


def normalize_newlines(text: str) -> str:
    """Samakan line ending dan buang karakter NUL."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return text


def scrub_home_paths(text: str) -> str:
    """Samarkan nama user pada path home agar tidak ikut terkirim."""
    text = _HOME_UNIX_RE.sub(lambda m: "~", text)
    return _HOME_WIN_RE.sub("%USERPROFILE%", text)


def _is_already_redacted(value: str) -> bool:
    return value.startswith("[REDACTED")


def _redact_assignment(match: re.Match[str]) -> str:
    for group in ("dq", "sq", "bare"):
        value = match.group(group)
        if value is not None:
            if _is_already_redacted(value):
                return match.group(0)
            quote = '"' if group == "dq" else "'" if group == "sq" else ""
            return f"{match.group('prefix')}{quote}[REDACTED]{quote}"
    return match.group(0)


def redact_secrets(text: str) -> tuple[str, int]:
    """Sensor token/password yang umum muncul di log. Kembalikan (teks, jumlah)."""
    count = 0

    def sub(
        pattern: re.Pattern[str],
        repl: str | Callable[[re.Match[str]], str],
        value: str,
    ) -> str:
        nonlocal count

        def wrapped(match: re.Match[str]) -> str:
            nonlocal count
            new = repl(match) if callable(repl) else repl
            if new != match.group(0):
                count += 1
            return new

        return pattern.sub(wrapped, value)

    text = sub(_PRIVATE_KEY_RE, "[REDACTED_PRIVATE_KEY]", text)
    text = sub(
        _AUTH_HEADER_RE,
        lambda m: f"{m.group('prefix')}[REDACTED]"
        if not _is_already_redacted(m.group("value"))
        else m.group(0),
        text,
    )
    text = sub(
        _COOKIE_HEADER_RE,
        lambda m: f"{m.group('prefix')}[REDACTED]"
        if not _is_already_redacted(m.group("value"))
        else m.group(0),
        text,
    )
    text = sub(
        _URL_CREDENTIAL_RE,
        lambda m: f"{m.group('prefix')}[REDACTED]{m.group('suffix')}"
        if not _is_already_redacted(m.group("value"))
        else m.group(0),
        text,
    )
    text = sub(
        _QUERY_SECRET_RE,
        lambda m: f"{m.group('prefix')}[REDACTED]"
        if not _is_already_redacted(m.group("value"))
        else m.group(0),
        text,
    )
    for pattern, replacement in _KNOWN_TOKEN_PATTERNS:
        text = sub(pattern, replacement, text)
    text = sub(
        _BEARER_RE,
        lambda m: "Bearer [REDACTED]"
        if not _is_already_redacted(m.group("value"))
        else m.group(0),
        text,
    )
    text = sub(_SECRET_ASSIGN_RE, _redact_assignment, text)
    return text, count


def cap_long_lines(text: str, max_line_chars: int = 2000) -> str:
    """Potong baris yang sangat panjang (mis. hasil minify) agar tidak memenuhi budget."""
    lines = text.split("\n")
    out: list[str] = []
    for line in lines:
        if len(line) > max_line_chars:
            out.append(line[:max_line_chars] + " ... [baris dipotong]")
        else:
            out.append(line)
    return "\n".join(out)


def select_relevant_lines(
    text: str, tail_lines: int = 40, max_error_lines: int = 80
) -> str:
    """Ambil 40 baris terakhir + baris yang tampak seperti error, urut asli."""
    lines = text.split("\n")
    if len(lines) <= tail_lines:
        return text

    matched = [i for i, line in enumerate(lines) if _ERROR_LINE_RE.search(line)]
    if len(matched) > max_error_lines:
        half = max_error_lines // 2
        matched = matched[:half] + matched[-half:]

    selected = set(matched)
    selected.update(range(len(lines) - tail_lines, len(lines)))

    out: list[str] = []
    prev: int | None = None
    for idx in sorted(selected):
        if prev is not None and idx > prev + 1:
            out.append(_OMISSION_MARKER)
        out.append(lines[idx])
        prev = idx
    return "\n".join(out)


def truncate_tail(text: str, max_chars: int) -> tuple[str, bool]:
    """Pertahankan ekor teks sampai batas max_chars. Kembalikan (teks, terpotong)."""
    if max_chars <= 0:
        raise ValueError("max_chars harus lebih dari 0")
    if len(text) <= max_chars:
        return text, False
    marker = "... [dipotong] ...\n"
    if max_chars <= len(marker):
        return text[-max_chars:], True
    return marker + text[-(max_chars - len(marker)) :], True


def clean_text(text: str) -> tuple[str, int]:
    """Normalisasi, buang ANSI, samarkan path home, dan sensor rahasia."""
    text = normalize_newlines(text)
    text = strip_ansi(text)
    text = scrub_home_paths(text)
    return redact_secrets(text)


def sanitize_inline(text: str, max_chars: int | None = None) -> tuple[str, int]:
    """Bersihkan teks konteks pendek seperti perintah atau stack."""
    cleaned, count = clean_text(text.strip())
    if max_chars is not None and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + " ... [dipotong]"
    return cleaned, count


def prepare_error(raw: str, max_chars: int = 12000) -> PreparedText:
    """Pipeline lengkap untuk teks error utama."""
    if max_chars <= 0:
        raise ValueError("max_chars harus lebih dari 0")
    original_chars = len(raw)
    text, count = clean_text(raw)
    text = cap_long_lines(text)
    text = select_relevant_lines(text)
    text = text.strip()
    text, truncated = truncate_tail(text, max_chars)
    return PreparedText(
        text=text,
        redactions=count,
        truncated=truncated,
        original_chars=original_chars,
    )
