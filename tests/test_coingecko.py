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
    """NaN/Inf prices and changes become errors; non-finite history is dropped."""
    payload = _markets_payload()
    payload[0]["current_price"] = float("nan")
    payload[1]["price_change_percentage_24h"] = float("inf")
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
    assert histories["solana"] == [100.0, 120.0]
    assert quotes["zcash"].price == 40.0
    assert quotes["zcash"].error is None
    assert histories["zcash"] == [39.0, 40.0]
    assert "bitcoin" not in histories
    assert "ethereum" not in histories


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
async def test_fetch_crypto_quotes_include_history_false():
    """Non-seeding calls ask CoinGecko without sparkline and return no history."""
    client = FakeClient(_markets_payload())
    quotes, histories = await fetch_crypto_quotes(
        client, ids=["bitcoin"], include_history=False
    )

    assert client.calls[0][1]["sparkline"] == "false"
    assert quotes["bitcoin"].price == 50000.0
    assert histories == {}
