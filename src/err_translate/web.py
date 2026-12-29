"""Backend web Error Translator: validasi, rate limit, dan handler HTTP."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from dotenv import load_dotenv

from .clean import prepare_error, sanitize_inline
from .gemini import (
    MissingAPIKeyError,
    QuotaExceededError,
    TranslationError,
    explain_error,
)
from .prompts import DEFAULT_MODEL, QUALITY_MODEL

MAX_ERROR_CHARS = 20_000
MAX_SENT_CHARS = 12_000
MAX_COMMAND_CHARS = 1_000
MAX_BODY_BYTES = 64 * 1024
ALLOWED_MODELS = (DEFAULT_MODEL, QUALITY_MODEL)
SUPPORTED_LANGS = ("id", "en")

DEFAULT_PER_IP_LIMIT = 8
DEFAULT_WINDOW_SECONDS = 60
DEFAULT_DAILY_LIMIT = 120

WIB = timezone(timedelta(hours=7))
PROJECT_ROOT = Path(__file__).resolve().parents[2]

_JSON_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


class RateLimiter:
    """Batas best-effort per IP dan per hari (in-memory, per instance)."""

    def __init__(
        self,
        *,
        per_ip_limit: int = DEFAULT_PER_IP_LIMIT,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
        daily_limit: int = DEFAULT_DAILY_LIMIT,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.per_ip_limit = per_ip_limit
        self.window_seconds = window_seconds
        self.daily_limit = daily_limit
        self._now = now_fn
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        self._day = ""
        self._day_count = 0

    def _today(self, now: float) -> str:
        return datetime.fromtimestamp(now, WIB).date().isoformat()

    def check(self, ip: str, now: float | None = None) -> tuple[bool, str | None]:
        """Kembalikan (boleh?, kode_error). Menambah hitungan jika boleh."""
        current = self._now() if now is None else now
        today = self._today(current)
        with self._lock:
            if self._day != today:
                self._day = today
                self._day_count = 0
            if self._day_count >= self.daily_limit:
                return False, "daily_limit"
            hits = self._hits.get(ip)
            if hits is None:
                hits = deque()
                self._hits[ip] = hits
            cutoff = current - self.window_seconds
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.per_ip_limit:
                return False, "rate_limited"
            hits.append(current)
            self._day_count += 1
        return True, None


_default_limiter: RateLimiter | None = None
_default_limiter_lock = threading.Lock()


def get_default_limiter() -> RateLimiter:
    global _default_limiter
    if _default_limiter is None:
        with _default_limiter_lock:
            if _default_limiter is None:
                _default_limiter = RateLimiter()
    return _default_limiter


@dataclass(frozen=True)
class ValidatedRequest:
    error_text: str
    command: str | None
    lang: str
    model: str
    redactions: int
    truncated: bool
    original_chars: int


def load_env() -> None:
    """Muat .env lokal (environment asli selalu menang)."""
    cwd = Path.cwd()
    load_dotenv(cwd / ".env", override=False)
    if PROJECT_ROOT != cwd:
        load_dotenv(PROJECT_ROOT / ".env", override=False)


def _error_json(
    status: int, code: str, message: str, field: str | None = None
) -> tuple[int, dict[str, Any]]:
    error: dict[str, Any] = {"code": code, "message": message}
    if field is not None:
        error["field"] = field
    return status, {"ok": False, "error": error}


def _format_limit(number: int) -> str:
    return f"{number:,}".replace(",", ".")


def validate_payload(
    payload: Any,
) -> tuple[ValidatedRequest | None, tuple[int, dict[str, Any]] | None]:
    """Validasi payload JSON dan bersihkan input sebelum dikirim ke Gemini."""
    if not isinstance(payload, dict):
        return None, _error_json(
            400, "invalid_input", "Format permintaan tidak valid."
        )

    raw_error = payload.get("error_text")
    if not isinstance(raw_error, str) or not raw_error.strip():
        return None, _error_json(
            400,
            "invalid_input",
            "Teks error wajib diisi.",
            field="error_text",
        )
    if len(raw_error) > MAX_ERROR_CHARS:
        return None, _error_json(
            400,
            "too_large",
            "Teks error terlalu panjang (maksimal "
            f"{_format_limit(MAX_ERROR_CHARS)} karakter).",
            field="error_text",
        )

    lang = payload.get("lang", "id")
    if not isinstance(lang, str) or lang not in SUPPORTED_LANGS:
        return None, _error_json(
            400, "invalid_input", "Bahasa tidak didukung.", field="lang"
        )

    model = payload.get("model") or DEFAULT_MODEL
    if not isinstance(model, str) or model not in ALLOWED_MODELS:
        return None, _error_json(
            400, "invalid_input", "Model tidak didukung.", field="model"
        )

    command_raw = payload.get("command")
    if command_raw is not None and not isinstance(command_raw, str):
        return None, _error_json(
            400, "invalid_input", "Perintah harus berupa teks.", field="command"
        )

    prepared = prepare_error(raw_error, max_chars=MAX_SENT_CHARS)
    if not prepared.text.strip():
        return None, _error_json(
            400,
            "invalid_input",
            "Teks error kosong setelah dibersihkan.",
            field="error_text",
        )

    redactions = prepared.redactions
    command: str | None = None
    if isinstance(command_raw, str) and command_raw.strip():
        cleaned_command, command_redactions = sanitize_inline(
            command_raw, max_chars=MAX_COMMAND_CHARS
        )
        redactions += command_redactions
        command = cleaned_command.strip() or None

    return (
        ValidatedRequest(
            error_text=prepared.text,
            command=command,
            lang=lang,
            model=model,
            redactions=redactions,
            truncated=prepared.truncated,
            original_chars=prepared.original_chars,
        ),
        None,
    )


def _web_error(exc: TranslationError) -> tuple[int, dict[str, Any]]:
    message = str(exc)
    lower = message.lower()
    if "api key" in lower or "akses ke gemini ditolak" in lower:
        return _error_json(
            503,
            "service_unavailable",
            "Layanan Gemini sedang tidak bisa diakses. Coba lagi nanti.",
        )
    return _error_json(502, "upstream_error", message)


def handle_translate_request(
    payload: Any,
    *,
    client_ip: str = "unknown",
    client: Any | None = None,
    limiter: RateLimiter | None = None,
    sleep: Callable[[float], Any] = time.sleep,
) -> tuple[int, dict[str, Any]]:
    """Proses satu permintaan terjemahan error (tanpa lapisan HTTP)."""
    validated, failure = validate_payload(payload)
    if failure is not None:
        return failure
    assert validated is not None

    active_limiter = limiter if limiter is not None else get_default_limiter()
    allowed, limit_code = active_limiter.check(client_ip)
    if not allowed:
        if limit_code == "daily_limit":
            return _error_json(
                429,
                "daily_limit",
                "Kuota demo harian situs ini sudah habis. Coba lagi besok, "
                "atau jalankan versi CLI dengan API key kamu sendiri.",
            )
        return _error_json(
            429,
            "rate_limited",
            "Terlalu banyak permintaan dari jaringan ini. Tunggu sebentar "
            "lalu coba lagi.",
        )

    try:
        explanation = explain_error(
            validated.error_text,
            lang=validated.lang,
            model=validated.model,
            command=validated.command,
            client=client,
            sleep=sleep,
        )
    except MissingAPIKeyError:
        return _error_json(
            503,
            "not_configured",
            "Layanan belum dikonfigurasi: GEMINI_API_KEY belum diatur di server.",
        )
    except QuotaExceededError:
        return _error_json(
            429,
            "quota_exceeded",
            "Kuota harian Gemini untuk model ini habis. Coba lagi setelah "
            "pukul 15.00 WIB atau pilih model lain.",
        )
    except TranslationError as exc:
        return _web_error(exc)
    except Exception:  # noqa: BLE001 - jangan bocorkan detail internal
        return _error_json(
            500,
            "internal_error",
            "Terjadi kesalahan di server. Coba lagi sebentar lagi.",
        )

    return 200, {
        "ok": True,
        "result": explanation.model_dump(),
        "meta": {
            "redactions": validated.redactions,
            "truncated": validated.truncated,
            "original_chars": validated.original_chars,
            "sent_chars": len(validated.error_text),
            "model": validated.model,
            "lang": validated.lang,
        },
    }


def get_client_ip(
    headers: Mapping[str, str] | None, fallback: str = "unknown"
) -> str:
    """Ambil IP klien dari header proxy (Vercel) atau koneksi langsung."""
    if headers:
        lowered = {str(key).lower(): value for key, value in headers.items()}
        forwarded = lowered.get("x-forwarded-for", "")
        if forwarded:
            first = forwarded.split(",", 1)[0].strip()
            if first:
                return first
        real_ip = lowered.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    return fallback or "unknown"


def _json_bytes(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def handle_http_request(
    method: str,
    path: str,
    headers: Mapping[str, str] | None,
    body: bytes,
    *,
    client: Any | None = None,
    limiter: RateLimiter | None = None,
    sleep: Callable[[float], Any] = time.sleep,
    client_ip: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Adapter HTTP murni untuk dipakai serverless Vercel dan server lokal."""
    clean_path = (path or "/").split("?", 1)[0].rstrip("/") or "/"
    if clean_path != "/api/translate":
        status, data = _error_json(404, "not_found", "Endpoint tidak ditemukan.")
        return status, dict(_JSON_HEADERS), _json_bytes(data)

    if method.upper() != "POST":
        status, data = _error_json(
            405, "method_not_allowed", "Gunakan metode POST."
        )
        response_headers = dict(_JSON_HEADERS)
        response_headers["Allow"] = "POST"
        return status, response_headers, _json_bytes(data)

    if len(body) > MAX_BODY_BYTES:
        status, data = _error_json(
            413, "payload_too_large", "Permintaan terlalu besar."
        )
        return status, dict(_JSON_HEADERS), _json_bytes(data)

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        status, data = _error_json(
            400, "invalid_json", "Body permintaan bukan JSON yang valid."
        )
        return status, dict(_JSON_HEADERS), _json_bytes(data)

    ip = client_ip or get_client_ip(headers)
    status, data = handle_translate_request(
        payload,
        client_ip=ip,
        client=client,
        limiter=limiter,
        sleep=sleep,
    )
    return status, dict(_JSON_HEADERS), _json_bytes(data)


def reset_default_limiter() -> None:
    """Untuk test: buang limiter global agar tiap test terisolasi."""
    global _default_limiter
    with _default_limiter_lock:
        _default_limiter = None


def api_configured() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())
