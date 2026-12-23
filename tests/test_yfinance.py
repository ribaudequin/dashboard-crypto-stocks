"""Mocked tests for the Yahoo Finance chart client (quote + 5-day history)."""

import asyncio
from types import SimpleNamespace

import pytest
import requests

from dashboard.api import yfinance as yahoo
from dashboard.series import PriceSeries


def _payload():
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "regularMarketPrice": 182.33,
                        "regularMarketChange": 1.12,
                        "regularMarketChangePercent": 0.62,
                        "regularMarketVolume": 12_345_678,
                        "regularMarketDayHigh": 183.5,
                        "regularMarketDayLow": 179.5,
                        "longName": "NVIDIA Corporation",
                    },
                    "timestamp": [1000, 1060, 1120, 1180],
                    "indicators": {
                        "quote": [
                            {
                                "close": [180.0, None, 181.5, 182.33],
                                "high": [181.0, None, 182.0, 183.0],
                                "low": [179.0, None, 180.5, 181.5],
                            }
                        ]
                    },
                }
            ]
        }
    }


def _prices(series: PriceSeries) -> list[float]:
    return [point.price for point in series.points]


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
    """Yahoo request uses range=5d&interval=15m and parses timestamp/OHLC arrays."""
    monkeypatch.setattr(yahoo.requests, "Session", _FakeSession)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert _FakeSession.last_params["range"] == "5d"
    assert _FakeSession.last_params["interval"] == "15m"
    assert quote.price == 182.33
    assert quote.change_percent_24h == 0.62
    assert quote.volume == 12_345_678.0
    assert quote.day_high == 183.5
    assert quote.day_low == 179.5
    assert quote.error is None

    assert isinstance(history, PriceSeries)
    assert history.interval_seconds == 900
    assert history.synthetic_ts is False
    # index 1 has close=None and is filtered without shifting timestamps/OHLC
    assert _prices(history) == [180.0, 181.5, 182.33]
    assert [point.ts for point in history.points] == [1000, 1120, 1180]
    assert [point.high for point in history.points] == [181.0, 182.0, 183.0]
    assert [point.low for point in history.points] == [179.0, 180.5, 181.5]
    assert all(point.synthetic_ts is False for point in history.points)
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
    assert history.points == []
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
    assert history.points == []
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
    assert set(histories) == {"NVDA"}
    assert _prices(histories["NVDA"]) == [180.0, 181.5, 182.33]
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
    assert _prices(history) == [180.0, 181.5, 182.33]
    assert len(_FakeSession.instances) == 1
    assert _FakeSession.instances[0].closed is True


def test_fetch_one_symbol_falls_back_for_garbage_retry_after(monkeypatch):
    """A non-numeric Retry-After uses exponential backoff instead of crashing."""
    sleeps = []
    monkeypatch.setattr(yahoo.time, "sleep", sleeps.append)

    class GarbageRetryThenOk(_FakeSession):
        calls = 0

        def get(self, url, params=None, timeout=None):
            GarbageRetryThenOk.calls += 1
            if GarbageRetryThenOk.calls == 1:
                return _FakeResponse(
                    {}, status_code=429, headers={"Retry-After": "not-a-date"}
                )
            return _FakeResponse(_payload())

    monkeypatch.setattr(yahoo.requests, "Session", GarbageRetryThenOk)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert quote.price == 182.33
    assert quote.error is None
    assert sleeps == [2.0]
    assert _prices(history) == [180.0, 181.5, 182.33]


def test_fetch_one_symbol_rejects_non_finite_price(monkeypatch):
    """NaN/Inf prices become an error quote with no history."""
    payload = _payload()
    payload["chart"]["result"][0]["meta"]["regularMarketPrice"] = float("nan")

    class BadPriceSession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _FakeResponse(payload)

    monkeypatch.setattr(yahoo.requests, "Session", BadPriceSession)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert quote.price is None
    assert quote.error == "invalid price"
    assert history.points == []


def test_fetch_one_symbol_rejects_non_finite_change(monkeypatch):
    """Inf change percentages become an error quote."""
    payload = _payload()
    payload["chart"]["result"][0]["meta"]["regularMarketChangePercent"] = float(
        "-inf"
    )

    class BadChangeSession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _FakeResponse(payload)

    monkeypatch.setattr(yahoo.requests, "Session", BadChangeSession)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert quote.price is None
    assert quote.error == "invalid change"
    assert history.points == []


def test_fetch_one_symbol_drops_non_finite_history(monkeypatch):
    """Non-finite closes are removed with index parity for timestamps/high/low."""
    payload = _payload()
    result = payload["chart"]["result"][0]
    result["timestamp"] = [1000, 1060, 1120, 1180, 1240, 1300]
    result["indicators"]["quote"][0]["close"] = [
        180.0,
        float("nan"),
        float("inf"),
        float("-inf"),
        None,
        182.0,
    ]
    result["indicators"]["quote"][0]["high"] = [181.0, 1.0, 2.0, 3.0, 4.0, 183.0]
    result["indicators"]["quote"][0]["low"] = [179.0, 1.0, 2.0, 3.0, 4.0, 181.0]

    class BadHistorySession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _FakeResponse(payload)

    monkeypatch.setattr(yahoo.requests, "Session", BadHistorySession)

    quote, history = yahoo._fetch_one_symbol("NVDA")

    assert quote.price == 182.33
    assert quote.error is None
    assert _prices(history) == [180.0, 182.0]
    assert [point.ts for point in history.points] == [1000, 1300]
    assert [point.high for point in history.points] == [181.0, 183.0]
    assert [point.low for point in history.points] == [179.0, 181.0]


def test_fetch_one_symbol_missing_day_metrics_returns_none(monkeypatch):
    """Missing Yahoo volume/day high/day low fall back to None."""
    payload = _payload()
    meta = payload["chart"]["result"][0]["meta"]
    del meta["regularMarketVolume"]
    del meta["regularMarketDayHigh"]
    del meta["regularMarketDayLow"]

    class MissingMetricsSession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _FakeResponse(payload)

    monkeypatch.setattr(yahoo.requests, "Session", MissingMetricsSession)

    quote, _ = yahoo._fetch_one_symbol("NVDA")

    assert quote.price == 182.33
    assert quote.volume is None
    assert quote.day_high is None
    assert quote.day_low is None


def test_fetch_one_symbol_missing_high_low_keeps_points_close_only(monkeypatch):
    """Missing high/low arrays still parse closes with None range."""
    payload = _payload()
    quote_block = payload["chart"]["result"][0]["indicators"]["quote"][0]
    del quote_block["high"]
    del quote_block["low"]

    class NoRangeSession(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _FakeResponse(payload)

    monkeypatch.setattr(yahoo.requests, "Session", NoRangeSession)

    _, history = yahoo._fetch_one_symbol("NVDA")

    assert _prices(history) == [180.0, 181.5, 182.33]
    assert [point.high for point in history.points] == [None, None, None]
    assert [point.low for point in history.points] == [None, None, None]


@pytest.mark.asyncio
async def test_fetch_stock_quotes_custom_symbols_and_delay_only_between(monkeypatch):
    """Custom symbols are fetched in order with no delay after the last one."""
    monkeypatch.setattr(yahoo.requests, "Session", _FakeSession)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(
        yahoo,
        "asyncio",
        SimpleNamespace(sleep=fake_sleep, get_running_loop=asyncio.get_running_loop),
    )

    quotes, histories = await yahoo.fetch_stock_quotes(
        symbols=["META", "NVDA", "AMD"], delay_seconds=0.5
    )

    assert set(quotes) == {"META", "NVDA", "AMD"}
    assert set(histories) == {"META", "NVDA", "AMD"}
    assert sleeps == [0.5, 0.5]
    assert len(_FakeSession.instances) == 3


@pytest.mark.asyncio
async def test_fetch_stock_quotes_empty_symbols_skips_all_sessions(monkeypatch):
    """An empty stock watchlist makes no request."""
    monkeypatch.setattr(yahoo.requests, "Session", _FakeSession)
    quotes, histories = await yahoo.fetch_stock_quotes(symbols=[])

    assert quotes == {}
    assert histories == {}
    assert _FakeSession.instances == []


@pytest.mark.asyncio
async def test_fetch_stock_quotes_include_history_false_uses_short_range(monkeypatch):
    """Non-seeding calls use a short range and return meta-only quotes."""
    monkeypatch.setattr(yahoo.requests, "Session", _FakeSession)
    quotes, histories = await yahoo.fetch_stock_quotes(
        symbols=["NVDA"], include_history=False
    )

    assert _FakeSession.last_params["range"] == "1d"
    assert _FakeSession.last_params["interval"] == "5m"
    assert quotes["NVDA"].price == 182.33
    assert histories == {}
