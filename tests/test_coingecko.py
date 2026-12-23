"""Mocked tests for the batched CoinGecko client (quotes + 7d sparkline)."""

import pytest

from dashboard.api.coingecko import fetch_crypto_quotes


class FakeClient:
    def __init__(self, data=None, error=None):
        self.data = data
        self.error = error
        self.calls = []

    async def get_json(self, path, params=None):
        self.calls.append((path, params))
        if self.error:
            raise self.error
        return self.data


def _markets_payload():
    return [
        {
            "id": "bitcoin",
            "current_price": 50000.0,
            "price_change_percentage_24h": 2.5,
            "sparkline_in_7d": {"price": [48000.0, 49000.0, 50000.0]},
        },
        {
            "id": "ethereum",
            "current_price": 3000.0,
            "price_change_percentage_24h": -1.2,
            "sparkline_in_7d": {"price": [3100.0, 3000.0]},
        },
        {
            "id": "solana",
            "current_price": 120.0,
            "price_change_percentage_24h": 4.0,
            "sparkline_in_7d": {"price": [100.0, 120.0]},
        },
        {
            "id": "zcash",
            "current_price": 40.0,
            "price_change_percentage_24h": 0.5,
            "sparkline_in_7d": {"price": [39.0, 40.0]},
        },
    ]


@pytest.mark.asyncio
async def test_fetch_crypto_quotes_batched_with_sparkline():
    """One /coins/markets call returns quotes and 7-day sparkline history."""
    client = FakeClient(_markets_payload())
    quotes, histories = await fetch_crypto_quotes(client)

    assert len(client.calls) == 1
    path, params = client.calls[0]
    assert path == "/coins/markets"
    assert params["sparkline"] == "true"
    assert params["vs_currency"] == "usd"
    assert "bitcoin,ethereum,solana,zcash" == params["ids"]

    btc = quotes["bitcoin"]
    assert btc.price == 50000.0
    assert btc.change_percent_24h == 2.5
    assert btc.error is None
    assert btc.updated_at is not None
    assert histories["bitcoin"] == [48000.0, 49000.0, 50000.0]
    assert histories["zcash"] == [39.0, 40.0]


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
