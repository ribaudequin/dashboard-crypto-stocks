"""Tests for the base async HTTP client and Retry-After parsing."""

from datetime import datetime, timezone

import httpx
import pytest

from dashboard.api import client as client_module
from dashboard.api.client import HttpClient, parse_retry_after


def test_parse_retry_after_numeric():
    """Numeric Retry-After values become seconds, capped at 300."""
    assert parse_retry_after("1.5") == 1.5
    assert parse_retry_after(" 12 ") == 12.0
    assert parse_retry_after("0") == 0.0
    assert parse_retry_after("999") == 300.0


def test_parse_retry_after_http_date():
    """HTTP-date Retry-After is converted to a relative delay."""
    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Wed, 23 Dec 2026 12:00:10 GMT", now=now) == 10.0
    assert parse_retry_after("Wed, 23 Dec 2026 11:59:00 GMT", now=now) == 0.0


@pytest.mark.parametrize("value", [None, "", "garbage", "-5"])
def test_parse_retry_after_invalid_returns_none(value):
    """Missing, negative or garbage values fall back to backoff."""
    assert parse_retry_after(value) is None


class _FakeResponse:
    def __init__(self, status_code=200, headers=None, payload=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload
        self._request = httpx.Request("GET", "http://test.local/x")

    def raise_for_status(self):
        if self.status_code >= 400:
            response = httpx.Response(
                self.status_code, headers=self.headers, request=self._request
            )
            raise httpx.HTTPStatusError(
                "request failed", request=self._request, response=response
            )

    def json(self):
        return self._payload


class _FakeAsyncClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    async def get(self, path, params=None, headers=None):
        response = self._responses[min(self.calls, len(self._responses) - 1)]
        self.calls += 1
        return response


async def _get_json_with_responses(monkeypatch, responses):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", fake_sleep)
    client = HttpClient(
        base_url="http://test.local",
        max_retries=1,
        backoff_base_seconds=0.5,
    )
    client._client = _FakeAsyncClient(responses)
    data = await client.get_json("/x")
    return data, sleeps


@pytest.mark.asyncio
async def test_http_client_respects_numeric_retry_after(monkeypatch):
    data, sleeps = await _get_json_with_responses(
        monkeypatch,
        [
            _FakeResponse(429, {"Retry-After": "2"}, None),
            _FakeResponse(200, {}, {"ok": True}),
        ],
    )

    assert data == {"ok": True}
    assert sleeps == [2.0]


@pytest.mark.asyncio
async def test_http_client_falls_back_for_garbage_retry_after(monkeypatch):
    data, sleeps = await _get_json_with_responses(
        monkeypatch,
        [
            _FakeResponse(429, {"Retry-After": "not-a-date"}, None),
            _FakeResponse(200, {}, {"ok": True}),
        ],
    )

    assert data == {"ok": True}
    assert sleeps == [0.5]
