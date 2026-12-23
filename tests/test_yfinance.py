"""Mocked tests for the Yahoo Finance chart client (quote + 5-day history)."""

import asyncio
from types import SimpleNamespace

import pytest
import requests

from dashboard.api import yfinance as yahoo


def _payload():
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "regularMarketPrice": 182.33,
                        "regularMarketChange": 1.12,
                        "regularMarketChangePercent": 0.62,
                        "longName": "NVIDIA Corporation",
                    },
                    "indicators": {
                        "quote": [
                            {"close": [180.0, None, 181.5, 182.33]}
                        ]
                    },
                }
            ]
        }
    }


class _FakeResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeSession:
    last_params = None
    instances = []

    def __init__(self):
        self.headers = {}
        self.closed = False
        _FakeSession.instances.append(self)

    def get(self, url, params=None, timeout=None):
        _FakeSession.last_params = params
        return _FakeResponse(_payload())

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def _reset_sessions(monkeypatch):
    _FakeSession.instances = []
    _FakeSession.last_params = None
    monkeypatch.setattr(yahoo.time, "sleep", lambda *args: None)
    yield
    monkeypatch.setattr(yahoo.requests, "Session", requests.Session)


def test_fetch_one_symbol_requests_5d_and_parses_history(monkeypatch):
    """Yahoo request uses range=5d&interval=15m and parses close prices."""
    monkeypatch.setattr(yahoo.requests, "Session", _FakeSession)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert _FakeSession.last_params["range"] == "5d"
    assert _FakeSession.last_params["interval"] == "15m"
    assert quote.price == 182.33
    assert quote.change_percent_24h == 0.62
    assert quote.error is None
    assert history == [180.0, 181.5, 182.33]
    assert len(_FakeSession.instances) == 1
    assert _FakeSession.instances[0].closed is True


def test_fetch_one_symbol_closes_session_on_empty_result(monkeypatch):
    """The early return for an empty chart result still closes the session."""

    class EmptySession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _FakeResponse({"chart": {"result": []}})

    monkeypatch.setattr(yahoo.requests, "Session", EmptySession)

    quote, history = yahoo._fetch_one_symbol("NVDA")
    assert quote.price is None
    assert quote.error
    assert history == []
    assert len(_FakeSession.instances) == 1
    assert _FakeSession.instances[0].closed is True


def test_fetch_one_symbol_network_error_is_caught_and_session_closed(monkeypatch):
    """A real requests network exception is retried, reported, and the session closed."""

    class FailingSession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            raise requests.ConnectionError("network down")

    monkeypatch.setattr(yahoo.requests, "Session", FailingSession)

    quote, history = yahoo._fetch_one_symbol("NVDA")
    assert quote.price is None
    assert "Request error" in (quote.error or "")
    assert history == []
    assert len(_FakeSession.instances) == 1
    assert _FakeSession.instances[0].closed is True


@pytest.mark.asyncio
async def test_fetch_stock_quotes_continues_after_one_symbol_failure(monkeypatch):
    """One symbol with a network error does not abort the rest of the batch."""
    monkeypatch.setattr(yahoo, "YAHOO_STOCK_SYMBOLS", ["AMD", "NVDA"])

    class MixedSession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            _FakeSession.last_params = params
            if "AMD" in url:
                raise requests.ConnectionError("AMD network down")
            return _FakeResponse(_payload())

    monkeypatch.setattr(yahoo.requests, "Session", MixedSession)

    quotes, histories = await yahoo.fetch_stock_quotes(delay_seconds=0)

    assert set(quotes) == {"AMD", "NVDA"}
    assert quotes["AMD"].price is None
    assert quotes["AMD"].error
    assert quotes["NVDA"].price == 182.33
    assert histories == {"NVDA": [180.0, 181.5, 182.33]}
    # one session per symbol, all closed
    assert len(_FakeSession.instances) == 2
    assert all(s.closed for s in _FakeSession.instances)


@pytest.mark.asyncio
async def test_fetch_stock_quotes_waits_between_symbols_only(monkeypatch):
    """The delay is applied between symbols, not after the last one."""
    monkeypatch.setattr(yahoo, "YAHOO_STOCK_SYMBOLS", ["AMD", "NVDA"])
    monkeypatch.setattr(yahoo.requests, "Session", _FakeSession)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(
        yahoo,
        "asyncio",
        SimpleNamespace(sleep=fake_sleep, get_running_loop=asyncio.get_running_loop),
    )

    quotes, histories = await yahoo.fetch_stock_quotes(delay_seconds=2.5)

    assert set(quotes) == {"AMD", "NVDA"}
    assert sleeps == [2.5]
    assert set(histories) == {"AMD", "NVDA"}


def test_fetch_one_symbol_honours_retry_after_on_429(monkeypatch):
    """A 429 response waits for Retry-After, retries and succeeds."""
    sleeps = []
    monkeypatch.setattr(yahoo.time, "sleep", lambda seconds: sleeps.append(seconds))

    class RateLimitedThenOk(_FakeSession):
        calls = 0

        def get(self, url, params=None, timeout=None):
            RateLimitedThenOk.calls += 1
            if RateLimitedThenOk.calls == 1:
                return _FakeResponse({}, status_code=429, headers={"Retry-After": "1.5"})
            return _FakeResponse(_payload())

    monkeypatch.setattr(yahoo.requests, "Session", RateLimitedThenOk)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert quote.price == 182.33
    assert quote.error is None
    assert sleeps == [1.5]
    assert history == [180.0, 181.5, 182.33]
    assert len(_FakeSession.instances) == 1
    assert _FakeSession.instances[0].closed is True
