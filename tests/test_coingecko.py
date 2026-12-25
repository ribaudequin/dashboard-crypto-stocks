"""Mocked tests for the batched CoinGecko client (quotes + 7d sparkline)."""

from datetime import datetime, timezone

import pytest

from dashboard.api.coingecko import fetch_crypto_quotes
from dashboard.series import PriceSeries


class FakeClient:
    def __init__(self, data=None, error=None):
        self.data = data
        self.error = error
        self.calls = []
        self.headers = []

    async def get_json(self, path, params=None, headers=None):
        self.calls.append((path, params))
        self.headers.append(headers)
        if self.error:
            raise self.error
        return self.data


def _markets_payload():
    return [
        {
            "id": "bitcoin",
            "current_price": 50000.0,
            "price_change_percentage_24h": 2.5,
            "total_volume": 1_200_000_000.0,
            "high_24h": 51000.0,
            "low_24h": 47000.0,
            "sparkline_in_7d": {"price": [48000.0, 49000.0, 50000.0]},
        },
        {
            "id": "ethereum",
            "current_price": 3000.0,
            "price_change_percentage_24h": -1.2,
            "total_volume": 450_000_000.0,
            "high_24h": 3100.0,
            "low_24h": 2900.0,
            "sparkline_in_7d": {"price": [3100.0, 3000.0]},
        },
        {
            "id": "solana",
            "current_price": 120.0,
            "price_change_percentage_24h": 4.0,
            "total_volume": 12_000.0,
            "high_24h": 125.0,
            "low_24h": 98.0,
            "sparkline_in_7d": {"price": [100.0, 120.0]},
        },
        {
            "id": "zcash",
            "current_price": 40.0,
            "price_change_percentage_24h": 0.5,
            "total_volume": 0.0,
            "high_24h": 41.0,
            "low_24h": 38.0,
            "sparkline_in_7d": {"price": [39.0, 40.0]},
        },
    ]


def _prices(series: PriceSeries) -> list[float]:
    return [point.price for point in series.points]


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_batched_with_sparkline():
    """One /coins/markets call returns quotes and synthetic hourly PriceSeries."""
    client = FakeClient(_markets_payload())
    now = datetime(2025, 1, 2, 12, 0, tzinfo=timezone.utc)
    quotes, histories = await fetch_crypto_quotes(client, now=now)

    assert len(client.calls) == 1
    path, params = client.calls[0]
    assert path == "/coins/markets"
    assert params["sparkline"] == "true"
    assert params["vs_currency"] == "usd"
    assert "bitcoin,ethereum,solana,zcash" == params["ids"]

    btc = quotes["bitcoin"]
    assert btc.price == 50000.0
    assert btc.change_percent_24h == 2.5
    assert btc.volume == 1_200_000_000.0
    assert btc.day_high == 51000.0
    assert btc.day_low == 47000.0
    assert btc.error is None
    assert btc.updated_at == now

    base = int(now.timestamp())
    btc_series = histories["bitcoin"]
    assert isinstance(btc_series, PriceSeries)
    assert btc_series.interval_seconds == 3600
    assert btc_series.synthetic_ts is True
    assert _prices(btc_series) == [48000.0, 49000.0, 50000.0]
    assert [point.ts for point in btc_series.points] == [
        base - 7200,
        base - 3600,
        base,
    ]
    assert all(point.synthetic_ts for point in btc_series.points)
    assert _prices(histories["zcash"]) == [39.0, 40.0]
    assert [point.ts for point in histories["zcash"].points] == [base - 3600, base]


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_error_returns_empty_history():
    """Request failure returns error quotes and no history."""
    client = FakeClient(error=RuntimeError("boom"))
    quotes, histories = await fetch_crypto_quotes(client)

    assert histories == {}
    assert all(q.price is None and q.error for q in quotes.values())
    assert set(quotes) == {"bitcoin", "ethereum", "solana", "zcash"}


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_missing_coin():
    """A coin absent from the response gets a per-asset error."""
    payload = [entry for entry in _markets_payload() if entry["id"] != "zcash"]
    client = FakeClient(payload)
    quotes, histories = await fetch_crypto_quotes(client)

    assert quotes["zcash"].price is None
    assert quotes["zcash"].error
    assert "zcash" not in histories
    assert quotes["bitcoin"].price == 50000.0


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_malformed_entry_is_isolated():
    """One malformed coin entry does not fail the other crypto entries."""
    payload = _markets_payload()
    payload[0] = dict(payload[0], current_price="not-a-number")
    client = FakeClient(payload)
    quotes, histories = await fetch_crypto_quotes(client)

    btc = quotes["bitcoin"]
    assert btc.price is None
    assert btc.error == "invalid price"
    assert "bitcoin" not in histories
    for coin in ("ethereum", "solana", "zcash"):
        assert quotes[coin].price is not None
        assert quotes[coin].error is None
    assert set(histories) == {"ethereum", "solana", "zcash"}


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_rejects_non_finite_values_and_history():
    """NaN/Inf prices and changes become errors; invalid optional fields become None."""
    payload = _markets_payload()
    payload[0]["current_price"] = float("nan")
    payload[1]["price_change_percentage_24h"] = float("inf")
    payload[2]["total_volume"] = float("inf")
    payload[2]["high_24h"] = float("nan")
    payload[3]["sparkline_in_7d"]["price"] = [
        39.0,
        float("nan"),
        float("inf"),
        float("-inf"),
        40.0,
    ]
    quotes, histories = await fetch_crypto_quotes(FakeClient(payload))

    assert quotes["bitcoin"].price is None
    assert quotes["bitcoin"].error == "invalid price"
    assert quotes["ethereum"].price is None
    assert quotes["ethereum"].error == "invalid change"
    assert quotes["solana"].volume is None
    assert quotes["solana"].day_high is None
    assert quotes["solana"].day_low == 98.0
    assert _prices(histories["solana"]) == [100.0, 120.0]
    assert quotes["zcash"].price == 40.0
    assert quotes["zcash"].error is None
    assert _prices(histories["zcash"]) == [39.0, 40.0]
    assert "bitcoin" not in histories
    assert "ethereum" not in histories


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_missing_optional_fields_returns_none():
    """Missing total_volume/high_24h/low_24h do not fail the quote."""
    payload = _markets_payload()
    for field in ("total_volume", "high_24h", "low_24h"):
        payload[0].pop(field)

    quotes, _ = await fetch_crypto_quotes(FakeClient(payload))

    btc = quotes["bitcoin"]
    assert btc.price == 50000.0
    assert btc.error is None
    assert btc.volume is None
    assert btc.day_high is None
    assert btc.day_low is None


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_custom_ids_limits_request_and_results():
    """Custom ids go in the request and only those ids appear in results."""
    client = FakeClient(_markets_payload())
    quotes, histories = await fetch_crypto_quotes(
        client, ids=["bitcoin", "solana", "zcash"]
    )

    assert client.calls[0][1]["ids"] == "bitcoin,solana,zcash"
    assert set(quotes) == {"bitcoin", "solana", "zcash"}
    assert set(histories) == {"bitcoin", "solana", "zcash"}
    assert "ethereum" not in quotes


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_empty_ids_skips_request():
    """An empty crypto watchlist needs no HTTP request."""
    client = FakeClient(_markets_payload())
    quotes, histories = await fetch_crypto_quotes(client, ids=[])

    assert client.calls == []
    assert quotes == {}
    assert histories == {}


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_sends_optional_demo_api_key_header(monkeypatch):
    monkeypatch.setenv("COINGECKO_API_KEY", " demo-key ")
    client = FakeClient(_markets_payload())
    await fetch_crypto_quotes(client, ids=["bitcoin"])
    assert client.headers[0] == {"x-cg-demo-api-key": "demo-key"}

    monkeypatch.delenv("COINGECKO_API_KEY", raising=False)
    client = FakeClient(_markets_payload())
    await fetch_crypto_quotes(client, ids=["bitcoin"])
    assert client.headers[0] is None


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_include_history_false():
    """Non-seeding calls ask CoinGecko without sparkline and return no history."""
    client = FakeClient(_markets_payload())
    quotes, histories = await fetch_crypto_quotes(
        client, ids=["bitcoin"], include_history=False
    )

    assert client.calls[0][1]["sparkline"] == "false"
    assert quotes["bitcoin"].price == 50000.0
    assert histories == {}
