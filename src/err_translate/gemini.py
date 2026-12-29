"""Klien Gemini, retry 429/5xx, dan pemetaan error yang aman."""

from __future__ import annotations

import os
import time
from typing import Any, Callable, TypeVar

from google import genai
from google.genai import errors, types

from .clean import clean_text, redact_secrets, sanitize_inline
from .prompts import (
    DEFAULT_MODEL,
    SYSTEM_INSTRUCTION,
    Explanation,
    build_prompt,
)
from .render import ResponseFormatError, parse_explanation

T = TypeVar("T")

MAX_ATTEMPTS = 3
BASE_DELAY = 1.0
MAX_DELAY = 30.0


class TranslationError(RuntimeError):
    """Kesalahan yang pesannya aman ditampilkan ke pengguna."""


class MissingAPIKeyError(TranslationError):
    pass


class QuotaExceededError(TranslationError):
    pass


def get_api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise MissingAPIKeyError(
            "GEMINI_API_KEY belum diisi. Salin .env.example menjadi .env, "
            "isi API key Gemini, atau export GEMINI_API_KEY di shell."
        )
    return key


def create_client(api_key: str | None = None) -> genai.Client:
    key = api_key if api_key is not None else get_api_key()
    # Retry diatur sendiri supaya bisa membedakan limit per menit vs harian.
    http_options = types.HttpOptions(
        retry_options=types.HttpRetryOptions(attempts=1)
    )
    return genai.Client(api_key=key, http_options=http_options)


def _status_code(exc: BaseException) -> int | None:
    for attr in ("code", "status_code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    return None


def _is_network_error(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    name = type(exc).__name__.lower()
    module = type(exc).__module__.lower()
    return "timeout" in name or "httpx" in module or "httpcore" in module


def _error_text(exc: BaseException) -> str:
    parts = [
        str(getattr(exc, "details", "") or ""),
        str(getattr(exc, "message", "") or ""),
        str(exc),
    ]
    return " ".join(part for part in parts if part).lower()


def is_daily_quota(exc: BaseException) -> bool:
    text = _error_text(exc)
    needles = (
        "perday",
        "per day",
        "per_day",
        "requests per day",
        "daily limit",
        "daily quota",
        "rpd",
    )
    return any(needle in text for needle in needles)


def _retry_after(exc: BaseException) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    try:
        items = headers.items()
    except AttributeError:
        return None
    for key, value in items:
        if str(key).lower() == "retry-after":
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                return None
    return None


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, errors.APIError):
        code = _status_code(exc)
        return code == 429 or (code is not None and 500 <= code <= 599)
    return _is_network_error(exc)


def retry_call(
    func: Callable[[], T],
    *,
    max_attempts: int = MAX_ATTEMPTS,
    base_delay: float = BASE_DELAY,
    sleep: Callable[[float], Any] = time.sleep,
) -> T:
    """Jalankan func dengan retry eksponensial untuk 429 (bukan harian) / 5xx."""
    if max_attempts < 1:
        raise ValueError("max_attempts harus >= 1")
    for attempt in range(1, max_attempts + 1):
        try:
            return func()
        except Exception as exc:  # noqa: BLE001 - dipilah di bawah
            if isinstance(exc, errors.APIError) and _status_code(exc) == 429:
                if is_daily_quota(exc):
                    raise QuotaExceededError(
                        "Kuota harian Gemini free tier untuk model ini habis. "
                        "Coba lagi setelah kuota reset (~15:00 WIB) atau pakai "
                        "model lain lewat --model."
                    ) from exc
            if not is_retryable(exc):
                raise
            if attempt >= max_attempts:
                raise
            delay = _retry_after(exc)
            if delay is None:
                delay = base_delay * (2 ** (attempt - 1))
            sleep(min(delay, MAX_DELAY))
    raise AssertionError("tidak tercapai")  # pragma: no cover


def _build_config() -> types.GenerateContentConfig:
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=Explanation,
        temperature=0.2,
    )


def _safe_detail(exc: BaseException, limit: int = 300) -> str:
    message = getattr(exc, "message", None) or str(exc)
    cleaned, _ = redact_secrets(str(message))
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "..."
    return cleaned


def _map_api_error(exc: Exception, model: str) -> TranslationError:
    code = _status_code(exc)
    detail = _safe_detail(exc)
    lower = detail.lower()

    if code == 429:
        return TranslationError(
            "Terlalu banyak permintaan ke Gemini (429). Tunggu sebentar lalu coba lagi."
        )
    if code in (401, 403):
        return TranslationError(
            f"Akses ke Gemini ditolak ({code}). Periksa GEMINI_API_KEY dan izin API."
        )
    if code == 400 or "api key" in lower and "invalid" in lower:
        if "api key" in lower or "api_key" in lower:
            return TranslationError(
                "API key Gemini tidak valid. Periksa GEMINI_API_KEY di .env."
            )
        return TranslationError(f"Permintaan ditolak Gemini (400): {detail}")
    if code == 404 or "not found" in lower and "model" in lower:
        return TranslationError(
            f"Model '{model}' tidak ditemukan atau tidak tersedia untuk akun ini."
        )
    if code is not None and 500 <= code <= 599:
        return TranslationError(
            f"Server Gemini sedang bermasalah ({code}). Coba lagi nanti."
        )
    if _is_network_error(exc):
        return TranslationError(
            "Gagal terhubung ke Gemini API. Periksa koneksi internet lalu coba lagi."
        )
    suffix = f" ({code})" if code is not None else ""
    return TranslationError(f"Gagal memanggil Gemini{suffix}: {detail}")


def explain_error(
    error_text: str,
    *,
    lang: str = "id",
    model: str = DEFAULT_MODEL,
    command: str | None = None,
    file_contexts: dict[str, str] | None = None,
    client: Any | None = None,
    sleep: Callable[[float], Any] = time.sleep,
    max_attempts: int = MAX_ATTEMPTS,
    base_delay: float = BASE_DELAY,
) -> Explanation:
    """Kirim error yang sudah bersih ke Gemini dan kembalikan Explanation."""
    # Defense-in-depth: sensor ulang di batas pemanggilan API.
    safe_error, _ = clean_text(error_text)
    safe_command: str | None = None
    if command:
        safe_command, _ = sanitize_inline(command)
    safe_contexts: dict[str, str] | None = None
    if file_contexts:
        safe_contexts = {}
        for label, snippet in file_contexts.items():
            cleaned_label, _ = clean_text(label)
            cleaned_snippet, _ = clean_text(snippet)
            safe_contexts[cleaned_label] = cleaned_snippet
    prompt = build_prompt(
        safe_error,
        lang=lang,
        command=safe_command,
        file_contexts=safe_contexts,
    )
    if client is None:
        client = create_client()
    config = _build_config()

    def call() -> Any:
        return client.models.generate_content(
            model=model, contents=prompt, config=config
        )

    try:
        response = retry_call(call, max_attempts=max_attempts, base_delay=base_delay, sleep=sleep)
    except (TranslationError, MissingAPIKeyError, QuotaExceededError):
        raise
    except errors.APIError as exc:
        if _status_code(exc) == 429 and is_daily_quota(exc):
            raise QuotaExceededError(
                "Kuota harian Gemini free tier untuk model ini habis. "
                "Coba lagi setelah kuota reset (~15:00 WIB) atau pakai "
                "model lain lewat --model."
            ) from exc
        raise _map_api_error(exc, model) from exc
    except Exception as exc:  # noqa: BLE001
        raise _map_api_error(exc, model) from exc

    raw = getattr(response, "text", None)
    if not isinstance(raw, str) or not raw.strip():
        raise TranslationError("Respons Gemini kosong atau tidak berisi teks.")
    try:
        return parse_explanation(raw)
    except ResponseFormatError as exc:
        raise TranslationError(f"Respons Gemini tidak sesuai format: {exc}") from exc
