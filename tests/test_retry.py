import httpx2
import pytest
from openai import APIConnectionError, APIStatusError

from app.core.errors import UpstreamFailed
from app.services import openai_client


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_permanent_api_errors_are_not_retried(monkeypatch, status):
    request = httpx2.Request("POST", "https://example.invalid")
    response = httpx2.Response(status, request=request)
    calls = []
    sleeps = []
    monkeypatch.setattr(openai_client.time, "sleep", sleeps.append)

    def call():
        calls.append(1)
        raise APIStatusError("permanent", response=response, body={})

    with pytest.raises(UpstreamFailed):
        openai_client._retry("test", call)
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("status", [408, 409, 429, 500, 503])
def test_transient_statuses_retry_with_bounded_backoff(monkeypatch, status):
    request = httpx2.Request("POST", "https://example.invalid")
    response = httpx2.Response(status, request=request)
    calls, sleeps = [], []
    monkeypatch.setattr(openai_client.time, "sleep", sleeps.append)

    def call():
        calls.append(1)
        raise APIStatusError("temporary", response=response, body={})

    with pytest.raises(UpstreamFailed):
        openai_client._retry("test", call)
    assert len(calls) == 3
    assert sleeps == [1.5, 3.0]


def test_exhausted_billing_quota_is_not_retried(monkeypatch):
    request = httpx2.Request("POST", "https://example.invalid")
    response = httpx2.Response(429, request=request)
    sleeps = []
    monkeypatch.setattr(openai_client.time, "sleep", sleeps.append)

    def call():
        raise APIStatusError("quota", response=response, body={"code": "insufficient_quota"})

    with pytest.raises(UpstreamFailed):
        openai_client._retry("test", call)
    assert sleeps == []


def test_connection_retry_returns_a_later_success(monkeypatch):
    request = httpx2.Request("POST", "https://example.invalid")
    calls = []
    monkeypatch.setattr(openai_client.time, "sleep", lambda _: None)

    def call():
        calls.append(1)
        if len(calls) == 1:
            raise APIConnectionError(request=request)
        return "ok"

    assert openai_client._retry("test", call) == "ok"
    assert len(calls) == 2


@pytest.mark.parametrize("error", [FileNotFoundError, ValueError, TypeError])
def test_local_errors_propagate_without_retry(monkeypatch, error):
    calls = []
    monkeypatch.setattr(openai_client.time, "sleep", lambda _: pytest.fail("must not sleep"))

    def call():
        calls.append(1)
        raise error("local")

    with pytest.raises(error):
        openai_client._retry("test", call)
    assert len(calls) == 1


def test_sdk_retries_are_disabled(monkeypatch):
    import openai

    seen = []
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: seen.append(kwargs))
    openai_client._client()
    assert seen[0]["max_retries"] == 0
    assert seen[0]["timeout"] == 180.0
