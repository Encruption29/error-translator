from __future__ import annotations

import json
from typing import Any

import pytest
from google.genai import errors

from err_translate import web
from err_translate.web import (
    MAX_BODY_BYTES,
    MAX_ERROR_CHARS,
    RateLimiter,
    get_client_ip,
    handle_http_request,
    handle_translate_request,
    validate_payload,
)

VALID_RESULT = {
    "summary": "Ringkasan masalah.",
    "cause": "Penyebab masalah.",
    "steps": ["Langkah satu.", "Langkah dua."],
    "example": "npm install",
}
VALID = json.dumps(VALID_RESULT)


def api_error(
    code: int,
    message: str = "boom",
    *,
    status: str = "ERROR",
    headers: dict[str, str] | None = None,
) -> errors.APIError:
    response = None
    if headers is not None:
        response = type("Resp", (), {"headers": headers})()
    payload = {"error": {"code": code, "message": message, "status": status}}
    return errors.APIError(code, payload, response=response)


class FakeResponse:
    def __init__(self, text: str | None = VALID) -> None:
        self.text = text


class FakeModels:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.models = FakeModels(outcomes)


def no_sleep(_: float) -> None:
    return None


def fresh_limiter(**kwargs: Any) -> RateLimiter:
    return RateLimiter(**kwargs)


def test_validate_payload_accepts_valid_input() -> None:
    validated, failure = validate_payload(
        {
            "error_text": "TypeError: x is not a function",
            "command": "npm run build",
            "lang": "en",
            "model": "gemini-3.8-flash",
        }
    )
    assert failure is None
    assert validated is not None
    assert validated.error_text == "TypeError: x is not a function"
    assert validated.command == "npm run build"
    assert validated.lang == "en"
    assert validated.model == "gemini-3.8-flash"
    assert validated.redactions == 0
    assert validated.truncated is False


def test_validate_payload_defaults() -> None:
    validated, failure = validate_payload({"error_text": "Error"})
    assert failure is None
    assert validated is not None
    assert validated.lang == "id"
    assert validated.model == "gemini-3.5-flash-lite"
    assert validated.command is None


@pytest.mark.parametrize(
    "payload",
    [
        "bukan objek",
        None,
        [],
        {},
        {"error_text": ""},
        {"error_text": "   "},
        {"error_text": 123},
        {"error_text": "Error", "lang": "fr"},
        {"error_text": "Error", "lang": 1},
        {"error_text": "Error", "model": "gemini-palsu"},
        {"error_text": "Error", "command": ["npm", "run"]},
    ],
)
def test_validate_payload_rejects_invalid(payload: Any) -> None:
    validated, failure = validate_payload(payload)
    assert validated is None
    assert failure is not None
    status, body = failure
    assert status == 400
    assert body["ok"] is False
    assert body["error"]["code"] == "invalid_input"


def test_validate_payload_rejects_too_long_error() -> None:
    validated, failure = validate_payload({"error_text": "x" * (MAX_ERROR_CHARS + 1)})
    assert validated is None
    assert failure is not None
    status, body = failure
    assert status == 400
    assert body["error"]["code"] == "too_large"
    assert body["error"]["field"] == "error_text"


def test_validate_payload_rejects_ansi_only() -> None:
    validated, failure = validate_payload({"error_text": "\x1b[31m\x1b[0m"})
    assert validated is None
    assert failure is not None
    assert failure[1]["error"]["code"] == "invalid_input"


def test_validate_payload_truncates_long_command_and_sanitizes() -> None:
    secret = "sk-" + "a" * 32
    validated, failure = validate_payload(
        {
            "error_text": f"Error\nAuthorization: Bearer {secret}",
            "command": "echo " + ("x" * 1500),
        }
    )
    assert failure is None
    assert validated is not None
    assert "[REDACTED]" in validated.error_text
    assert secret not in validated.error_text
    assert validated.redactions >= 1
    assert len(validated.command or "") <= 1020
    assert "[dipotong]" in (validated.command or "")


def test_handle_translate_success_and_meta() -> None:
    secret = "ghp_" + "b" * 30
    fake = FakeClient([FakeResponse()])
    status, body = handle_translate_request(
        {
            "error_text": f"Error at /home/dev/app/index.js\ntoken={secret}",
            "command": "npm run build",
            "lang": "id",
        },
        client=fake,
        limiter=fresh_limiter(),
        sleep=no_sleep,
    )
    assert status == 200
    assert body["ok"] is True
    assert body["result"] == VALID_RESULT
    meta = body["meta"]
    assert meta["redactions"] == 1
    assert meta["truncated"] is False
    assert meta["original_chars"] > meta["sent_chars"]
    assert meta["model"] == "gemini-3.5-flash-lite"
    assert meta["lang"] == "id"
    prompt = fake.models.calls[0]["contents"]
    assert secret not in prompt
    assert "/home/dev" not in prompt
    assert "~/app/index.js" in prompt
    assert "npm run build" in prompt


def test_handle_translate_marks_truncation() -> None:
    fake = FakeClient([FakeResponse()])
    text = "\n".join(f"error line {i} " + "x" * 2500 for i in range(6))
    status, body = handle_translate_request(
        {"error_text": text},
        client=fake,
        limiter=fresh_limiter(),
        sleep=no_sleep,
    )
    assert status == 200
    assert body["meta"]["truncated"] is True
    assert body["meta"]["sent_chars"] <= 12_000


def test_handle_translate_validation_error_does_not_use_quota() -> None:
    limiter = fresh_limiter(per_ip_limit=1)
    fake = FakeClient([FakeResponse()])
    status, body = handle_translate_request(
        {"error_text": ""}, client=fake, limiter=limiter, sleep=no_sleep
    )
    assert status == 400
    status, body = handle_translate_request(
        {"error_text": "Error"}, client=fake, limiter=limiter, sleep=no_sleep
    )
    assert status == 200
    assert len(fake.models.calls) == 1


def test_handle_translate_missing_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    status, body = handle_translate_request(
        {"error_text": "Error"}, limiter=fresh_limiter(), sleep=no_sleep
    )
    assert status == 503
    assert body["error"]["code"] == "not_configured"
    assert "GEMINI_API_KEY" in body["error"]["message"]


def test_handle_translate_daily_quota() -> None:
    fake = FakeClient(
        [api_error(429, "GenerateRequestsPerDayPerProjectPerModel-FreeTier quota")]
    )
    status, body = handle_translate_request(
        {"error_text": "Error"}, client=fake, limiter=fresh_limiter(), sleep=no_sleep
    )
    assert status == 429
    assert body["error"]["code"] == "quota_exceeded"
    assert "15.00 WIB" in body["error"]["message"]


def test_handle_translate_maps_upstream_errors() -> None:
    fake = FakeClient([api_error(503, "unavailable")] * 3)
    status, body = handle_translate_request(
        {"error_text": "Error"}, client=fake, limiter=fresh_limiter(), sleep=no_sleep
    )
    assert status == 502
    assert body["error"]["code"] == "upstream_error"
    assert "Server Gemini" in body["error"]["message"]


def test_handle_translate_hides_invalid_key_detail() -> None:
    fake = FakeClient([api_error(400, "API key not valid. Please pass a valid API key.")])
    status, body = handle_translate_request(
        {"error_text": "Error"}, client=fake, limiter=fresh_limiter(), sleep=no_sleep
    )
    assert status == 503
    assert body["error"]["code"] == "service_unavailable"
    assert "API key" not in body["error"]["message"]


def test_handle_translate_generic_exception_is_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("rahasia internal")

    monkeypatch.setattr(web, "explain_error", boom)
    status, body = handle_translate_request(
        {"error_text": "Error"}, limiter=fresh_limiter(), sleep=no_sleep
    )
    assert status == 500
    assert body["error"]["code"] == "internal_error"
    assert "rahasia internal" not in json.dumps(body)


def test_rate_limiter_per_ip_window() -> None:
    limiter = RateLimiter(per_ip_limit=2, window_seconds=60, daily_limit=100)
    assert limiter.check("1.1.1.1", now=100.0) == (True, None)
    assert limiter.check("1.1.1.1", now=101.0) == (True, None)
    assert limiter.check("1.1.1.1", now=102.0) == (False, "rate_limited")
    assert limiter.check("2.2.2.2", now=102.0) == (True, None)
    assert limiter.check("1.1.1.1", now=161.0) == (True, None)


def test_rate_limiter_daily_limit_resets_next_day() -> None:
    limiter = RateLimiter(per_ip_limit=10, window_seconds=60, daily_limit=2)
    day1 = 1_700_000_000.0  # 2023-11-14 UTC, 2023-11-15 WIB
    assert limiter.check("a", now=day1) == (True, None)
    assert limiter.check("b", now=day1 + 1) == (True, None)
    assert limiter.check("c", now=day1 + 2) == (False, "daily_limit")
    # 24 jam kemudian (WIB) hitungan harian reset.
    assert limiter.check("c", now=day1 + 86_400) == (True, None)


def test_handle_translate_rate_limit_and_daily_limit() -> None:
    fake = FakeClient([FakeResponse(), FakeResponse()])
    limiter = fresh_limiter(per_ip_limit=1, daily_limit=5)
    first_status, _ = handle_translate_request(
        {"error_text": "Error"},
        client_ip="10.0.0.1",
        client=fake,
        limiter=limiter,
        sleep=no_sleep,
    )
    second_status, second_body = handle_translate_request(
        {"error_text": "Error"},
        client_ip="10.0.0.1",
        client=fake,
        limiter=limiter,
        sleep=no_sleep,
    )
    assert first_status == 200
    assert second_status == 429
    assert second_body["error"]["code"] == "rate_limited"
    assert len(fake.models.calls) == 1

    daily = fresh_limiter(per_ip_limit=10, daily_limit=1)
    status, body = handle_translate_request(
        {"error_text": "Error"},
        client_ip="10.0.0.2",
        client=fake,
        limiter=daily,
        sleep=no_sleep,
    )
    assert status == 200
    status, body = handle_translate_request(
        {"error_text": "Error"},
        client_ip="10.0.0.3",
        client=fake,
        limiter=daily,
        sleep=no_sleep,
    )
    assert status == 429
    assert body["error"]["code"] == "daily_limit"


def test_get_client_ip_prefers_forwarded_header() -> None:
    headers = {
        "x-forwarded-for": "203.0.113.9, 10.0.0.1",
        "x-real-ip": "10.0.0.2",
    }
    assert get_client_ip(headers, "127.0.0.1") == "203.0.113.9"
    assert get_client_ip({"X-Real-IP": "198.51.100.7"}, "127.0.0.1") == "198.51.100.7"
    assert get_client_ip({}, "127.0.0.1") == "127.0.0.1"
    assert get_client_ip(None) == "unknown"


def test_handle_http_request_valid_post() -> None:
    fake = FakeClient([FakeResponse()])
    body = json.dumps({"error_text": "TypeError: x"}).encode("utf-8")
    status, headers, raw = handle_http_request(
        "POST",
        "/api/translate",
        {"x-forwarded-for": "198.51.100.1"},
        body,
        client=fake,
        limiter=fresh_limiter(),
        sleep=no_sleep,
    )
    assert status == 200
    assert headers["Content-Type"].startswith("application/json")
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"
    data = json.loads(raw.decode("utf-8"))
    assert data["ok"] is True
    assert data["result"]["summary"] == "Ringkasan masalah."


def test_handle_http_request_query_string_ok() -> None:
    fake = FakeClient([FakeResponse()])
    status, _, _ = handle_http_request(
        "POST",
        "/api/translate?x=1",
        {},
        json.dumps({"error_text": "Error"}).encode(),
        client=fake,
        limiter=fresh_limiter(),
        sleep=no_sleep,
    )
    assert status == 200


def test_handle_http_request_errors() -> None:
    limiter = fresh_limiter()

    status, headers, raw = handle_http_request(
        "GET", "/api/translate", {}, b"", limiter=limiter
    )
    assert status == 405
    assert headers["Allow"] == "POST"
    assert json.loads(raw)["error"]["code"] == "method_not_allowed"

    status, _, raw = handle_http_request(
        "POST", "/lain", {}, b"{}", limiter=limiter
    )
    assert status == 404
    assert json.loads(raw)["error"]["code"] == "not_found"

    status, _, raw = handle_http_request(
        "POST",
        "/api/translate",
        {},
        b"x" * (MAX_BODY_BYTES + 1),
        limiter=limiter,
    )
    assert status == 413
    assert json.loads(raw)["error"]["code"] == "payload_too_large"

    for bad in (b"", b"bukan json", b"\xff\xfe"):
        status, _, raw = handle_http_request(
            "POST", "/api/translate", {}, bad, limiter=limiter
        )
        assert status == 400
        assert json.loads(raw)["error"]["code"] == "invalid_json"


def test_handle_http_request_uses_forwarded_ip_for_limit() -> None:
    limiter = fresh_limiter(per_ip_limit=1)
    fake = FakeClient([FakeResponse(), FakeResponse()])
    payload = json.dumps({"error_text": "Error"}).encode()
    status_a, _, _ = handle_http_request(
        "POST",
        "/api/translate",
        {"x-forwarded-for": "198.51.100.10"},
        payload,
        client=fake,
        limiter=limiter,
        sleep=no_sleep,
    )
    status_b, _, _ = handle_http_request(
        "POST",
        "/api/translate",
        {"x-forwarded-for": "198.51.100.20"},
        payload,
        client=fake,
        limiter=limiter,
        sleep=no_sleep,
    )
    status_c, _, raw_c = handle_http_request(
        "POST",
        "/api/translate",
        {"x-forwarded-for": "198.51.100.10"},
        payload,
        client=fake,
        limiter=limiter,
        sleep=no_sleep,
    )
    assert status_a == 200
    assert status_b == 200
    assert status_c == 429
    assert json.loads(raw_c)["error"]["code"] == "rate_limited"


def test_api_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert web.api_configured() is False
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert web.api_configured() is True
