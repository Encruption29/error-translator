from __future__ import annotations

import json
from typing import Any

import pytest
from google.genai import errors

from err_translate import gemini
from err_translate.gemini import (
    MissingAPIKeyError,
    QuotaExceededError,
    TranslationError,
    explain_error,
    get_api_key,
    is_daily_quota,
    is_retryable,
    retry_call,
)
from err_translate.prompts import Explanation

VALID = json.dumps(
    {
        "summary": "Ringkasan",
        "cause": "Penyebab",
        "steps": ["Langkah 1", "Langkah 2"],
        "example": "contoh",
    }
)


def api_error(
    code: int, message: str = "boom", *, status: str = "ERROR", headers: dict | None = None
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


def test_get_api_key_missing_and_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(MissingAPIKeyError):
        get_api_key()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert get_api_key() == "test-key"


def test_explain_error_success_and_config() -> None:
    fake = FakeClient([FakeResponse()])
    exp = explain_error(
        "TypeError: x",
        command="node app.js",
        file_contexts={"app.js": "1: x()"},
        client=fake,
        sleep=lambda _: None,
    )
    assert isinstance(exp, Explanation)
    assert exp.summary == "Ringkasan"
    call = fake.models.calls[0]
    assert call["model"] == "gemini-3.5-flash-lite"
    assert "TypeError: x" in call["contents"]
    assert "node app.js" in call["contents"]
    assert "app.js" in call["contents"]
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_schema is Explanation
    assert call["config"].temperature == 0.2


def test_explain_error_fenced_response() -> None:
    fake = FakeClient([FakeResponse("```json\n" + VALID + "\n```")])
    exp = explain_error("error", client=fake, sleep=lambda _: None)
    assert exp.steps == ["Langkah 1", "Langkah 2"]


def test_explain_error_sanitizes_direct_callers() -> None:
    secret = "sk-" + "z" * 32
    fake = FakeClient([FakeResponse()])
    explain_error(
        f"password=hunter2 token={secret}",
        command=f"curl -H 'Authorization: Bearer abcdefghijklmnop' {secret}",
        file_contexts={"src/a.py": f'1: password="{secret}"'},
        client=fake,
        sleep=lambda _: None,
    )
    contents = fake.models.calls[0]["contents"]
    assert secret not in contents
    assert "hunter2" not in contents
    assert "abcdefghijklmnop" not in contents
    assert "[REDACTED]" in contents


@pytest.mark.parametrize(
    "message",
    [
        "GenerateRequestsPerDayPerProjectPerModel-FreeTier quota exceeded",
        "Requests per day limit reached",
        "daily quota exhausted",
        "limit RPD tercapai",
    ],
)
def test_is_daily_quota_true(message: str) -> None:
    assert is_daily_quota(api_error(429, message, status="RESOURCE_EXHAUSTED"))


@pytest.mark.parametrize(
    "message",
    [
        "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
        "Resource exhausted, please retry",
    ],
)
def test_is_daily_quota_false_for_per_minute(message: str) -> None:
    assert not is_daily_quota(api_error(429, message, status="RESOURCE_EXHAUSTED"))


def test_retry_call_retries_500_then_succeeds() -> None:
    sleeps: list[float] = []
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise api_error(503, "unavailable")
        return "ok"

    assert retry_call(func, sleep=sleeps.append) == "ok"
    assert calls == 3
    assert sleeps == [1.0, 2.0]


def test_retry_call_retries_429_per_minute() -> None:
    sleeps: list[float] = []
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise api_error(
                429,
                "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
                status="RESOURCE_EXHAUSTED",
            )
        return "ok"

    assert retry_call(func, sleep=sleeps.append) == "ok"
    assert sleeps == [1.0]


def test_retry_call_respects_retry_after_header() -> None:
    sleeps: list[float] = []
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise api_error(503, "busy", headers={"Retry-After": "2"})
        return "ok"

    assert retry_call(func, sleep=sleeps.append) == "ok"
    assert sleeps == [2.0]


def test_retry_call_daily_quota_does_not_retry() -> None:
    sleeps: list[float] = []
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        raise api_error(
            429, "Requests per day limit reached", status="RESOURCE_EXHAUSTED"
        )

    with pytest.raises(QuotaExceededError):
        retry_call(func, sleep=sleeps.append)
    assert calls == 1
    assert sleeps == []


def test_retry_call_does_not_retry_400() -> None:
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        raise api_error(400, "bad request")

    with pytest.raises(errors.APIError):
        retry_call(func, sleep=lambda _: None)
    assert calls == 1


def test_retry_call_retries_network_timeout() -> None:
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("timed out")
        return "ok"

    assert retry_call(func, sleep=lambda _: None) == "ok"
    assert calls == 2


def test_explain_error_daily_quota() -> None:
    fake = FakeClient(
        [
            api_error(
                429,
                "GenerateRequestsPerDayPerProjectPerModel-FreeTier quota exceeded",
                status="RESOURCE_EXHAUSTED",
            )
        ]
    )
    with pytest.raises(QuotaExceededError, match="Kuota harian"):
        explain_error("error", client=fake, sleep=lambda _: None, max_attempts=3)
    assert len(fake.models.calls) == 1


def test_explain_error_500_exhausted_maps_message() -> None:
    fake = FakeClient([api_error(503, "unavailable")] * 3)
    with pytest.raises(TranslationError, match="Server Gemini sedang bermasalah"):
        explain_error("error", client=fake, sleep=lambda _: None, max_attempts=3)
    assert len(fake.models.calls) == 3


def test_explain_error_invalid_api_key() -> None:
    secret = "sk-" + "q" * 32
    fake = FakeClient([api_error(400, f"API key not valid: {secret}")])
    with pytest.raises(TranslationError, match="API key Gemini tidak valid") as info:
        explain_error("error", client=fake, sleep=lambda _: None)
    assert secret not in str(info.value)
    assert len(fake.models.calls) == 1


def test_explain_error_model_not_found() -> None:
    fake = FakeClient([api_error(404, "models/foo is not found")])
    with pytest.raises(TranslationError, match="tidak ditemukan"):
        explain_error("error", model="foo", client=fake, sleep=lambda _: None)


def test_explain_error_network_and_generic_errors() -> None:
    fake = FakeClient([TimeoutError("timed out")] * 3)
    with pytest.raises(TranslationError, match="Gagal terhubung"):
        explain_error("error", client=fake, sleep=lambda _: None, max_attempts=3)

    fake2 = FakeClient([RuntimeError("aneh")])
    with pytest.raises(TranslationError) as info:
        explain_error("error", client=fake2, sleep=lambda _: None)
    assert "aneh" in str(info.value)


def test_explain_error_bad_or_empty_response() -> None:
    fake = FakeClient([FakeResponse("bukan json")])
    with pytest.raises(TranslationError, match="tidak sesuai format"):
        explain_error("error", client=fake, sleep=lambda _: None)

    fake2 = FakeClient([FakeResponse(None)])
    with pytest.raises(TranslationError, match="kosong"):
        explain_error("error", client=fake2, sleep=lambda _: None)


def test_explain_error_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(MissingAPIKeyError):
        explain_error("error")


def test_is_retryable() -> None:
    assert is_retryable(api_error(429, "rate"))
    assert is_retryable(api_error(500, "err"))
    assert not is_retryable(api_error(403, "forbidden"))
    assert not is_retryable(ValueError("bug"))
    assert is_retryable(ConnectionError("down"))


def test_api_error_safe_detail_truncates_and_redacts() -> None:
    secret = "ghp_" + "A" * 32
    fake = FakeClient([api_error(418, secret + " " + "x" * 1000)])
    with pytest.raises(TranslationError) as info:
        explain_error("error", client=fake, sleep=lambda _: None)
    message = str(info.value)
    assert secret not in message
    assert len(message) < 400
