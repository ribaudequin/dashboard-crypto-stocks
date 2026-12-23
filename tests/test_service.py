"""Tests for the DashboardService layer (mocked, no network)."""

import asyncio
from datetime import datetime, timezone

import pytest

from dashboard import service as service_module
from dashboard.models import Quote
from dashboard.service import DashboardService
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist


def _make_quote(symbol: str, price: float, change: float) -> Quote:
    return Quote(
        symbol=symbol,
        name=symbol,
        price=price,
        change_24h=change,
        change_percent_24h=change / price * 100 if price else 0.0,
        updated_at=datetime.now(timezone.utc),
        source="test",
        error=None,
    )


@pytest.mark.asyncio
async def test_update_asset_keeps_last_known_value_on_failure():
    """When a quote fails, the service should keep the last known value."""
    service = DashboardService()

    # First: a live quote
    live = _make_quote("BTC", 50000.0, 100.0)
    service._update_asset("bitcoin", live)
    assert service.get_quote("bitcoin").price == 50000.0

    # Then: a failed quote (price None, error set)
    failed = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="coingecko",
        error="API error",
    )
    service._update_asset("bitcoin", failed)

    # Should still return the last known value
    q = service.get_quote("bitcoin")
    assert q.price == 50000.0
    assert q.error == "API error"  # error state reflects latest failure
    assert service._state.assets["bitcoin"].consecutive_failures == 1


@pytest.mark.asyncio
async def test_update_asset_no_previous_value_on_failure():
    """When no previous value exists, failure quote is stored as-is."""
    service = DashboardService()

    failed = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="coingecko",
        error="API error",
    )
    service._update_asset("bitcoin", failed)

    q = service.get_quote("bitcoin")
    assert q.price is None
    assert q.error == "API error"


@pytest.mark.asyncio
async def test_refresh_all_skips_overlapping_cycle():
    """refresh_all should not start a new cycle if one is in progress."""
    service = DashboardService()

    # Manually set cycle in progress
    service._state._cycle_in_progress = True

    # Call refresh_all — should return immediately without error
    await service.refresh_all()

    # Cycle should still be in progress (we didn't actually fetch)
    assert service.is_cycle_in_progress() is True


@pytest.mark.asyncio
async def test_refresh_all_records_cycle_end(monkeypatch):
    """A finished cycle records its end time after the start time."""
    async def fake_crypto(_client, ids=None):
        return {}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService()
    assert svc.last_cycle_end() is None
    await svc.refresh_all()
    assert svc.last_cycle_end() is not None
    assert svc.last_cycle_end() >= svc.last_cycle_start()
    assert svc.is_cycle_in_progress() is False


@pytest.mark.asyncio
async def test_refresh_all_seeds_sparkline_history(monkeypatch):
    """Historical series from the APIs are downsampled and stored per asset."""
    crypto_quote = _make_quote("BTC", 50000.0, 100.0)
    stock_quote = _make_quote("NVDA", 200.0, 4.0)
    crypto_history = [100.0 + i for i in range(168)]
    stock_history = [190.0 + i * 0.1 for i in range(130)]

    async def fake_crypto(_client, ids=None):
        return {"bitcoin": crypto_quote}, {"bitcoin": crypto_history}

    async def fake_stocks(symbols=None, delay_seconds=0.0):
        return {"NVDA": stock_quote}, {"NVDA": stock_history}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService()
    await svc.refresh_all()

    btc_history = svc.get_price_history("bitcoin")
    assert len(btc_history) == service_module.SEED_HISTORY_POINTS + 1
    assert btc_history[0] == crypto_history[0]
    assert btc_history[-1] == 50000.0  # live price appended
    assert btc_history[-2] == crypto_history[-1]

    nvda_history = svc.get_price_history("NVDA")
    assert len(nvda_history) == service_module.SEED_HISTORY_POINTS + 1
    assert nvda_history[0] == stock_history[0]
    assert nvda_history[-1] == 200.0


def test_downsample_keeps_endpoints():
    """Downsampling reduces the series and keeps first and last values."""
    values = [float(i) for i in range(168)]
    sampled = service_module._downsample(values, 20)
    assert len(sampled) == 20
    assert sampled[0] == 0.0
    assert sampled[-1] == 167.0
    assert service_module._downsample([1.0, 2.0], 20) == [1.0, 2.0]


@pytest.mark.asyncio
async def test_all_quotes_returns_copies():
    """all_quotes should return current quotes for all assets."""
    service = DashboardService()

    q1 = _make_quote("BTC", 50000.0, 100.0)
    q2 = _make_quote("ETH", 3000.0, -10.0)
    service._update_asset("bitcoin", q1)
    service._update_asset("ethereum", q2)

    all_q = service.all_quotes()
    assert "bitcoin" in all_q
    assert "ethereum" in all_q
    assert all_q["bitcoin"].price == 50000.0
    assert all_q["ethereum"].price == 3000.0


def test_quote_is_live_stale_offline():
    """Quote helper properties should work correctly."""
    live = _make_quote("BTC", 50000.0, 100.0)
    assert live.is_live is True
    assert live.is_stale is False
    assert live.is_offline is False

    failed = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="test",
        error="error",
    )
    assert failed.is_live is False
    assert failed.is_offline is True

    stale = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="test",
        error="stale",
    )
    assert stale.is_live is False
    assert stale.is_stale is True


def _watchlist_with(crypto=(), stocks=()):
    return Watchlist(
        crypto=tuple(crypto),
        stocks=tuple(stocks),
        alerts=AlertRules(),
        source="file",
    )


@pytest.mark.asyncio
async def test_refresh_all_uses_active_watchlist_and_copies_metadata(monkeypatch):
    """Custom ids/symbols reach the clients; spec ticker/name win on quotes."""
    captured = {}

    async def fake_crypto(_client, ids=None):
        captured["ids"] = list(ids)
        return {"wrapped-bitcoin": _make_quote("OLD", 100.0, 1.0)}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0):
        captured["symbols"] = list(symbols)
        captured["delay"] = delay_seconds
        return {"NVDA": _make_quote("OLDSTOCK", 200.0, 4.0)}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("wrapped-bitcoin", "crypto", "WBTC", "Wrapped Bitcoin"),),
        stocks=(AssetSpec("NVDA", "stock", "NVX", "Nvidia Custom"),),
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.refresh_all()

    assert captured["ids"] == ["wrapped-bitcoin"]
    assert captured["symbols"] == ["NVDA"]
    assert captured["delay"] == service_module.YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS
    assert svc.get_quote("wrapped-bitcoin").symbol == "WBTC"
    assert svc.get_quote("wrapped-bitcoin").name == "Wrapped Bitcoin"
    assert svc.get_quote("NVDA").symbol == "NVX"
    assert svc.get_quote("NVDA").name == "Nvidia Custom"


@pytest.mark.asyncio
async def test_refresh_all_skips_empty_sections(monkeypatch):
    """An empty section never calls its client (stocks-only and crypto-only)."""
    calls = []

    async def fake_crypto(_client, ids=None):
        calls.append(("crypto", list(ids)))
        return {coin: _make_quote(coin.upper(), 100.0, 1.0) for coin in ids}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0):
        calls.append(("stocks", list(symbols)))
        return {symbol: _make_quote(symbol, 200.0, 2.0) for symbol in symbols}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    crypto_only = DashboardService(
        watchlist=_watchlist_with(crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),))
    )
    await crypto_only.refresh_all()
    assert calls == [("crypto", ["bitcoin"])]
    assert crypto_only.get_quote("bitcoin").price == 100.0

    calls.clear()
    stocks_only = DashboardService(
        watchlist=_watchlist_with(stocks=(AssetSpec("AMD", "stock", "AMD", "AMD"),))
    )
    await stocks_only.refresh_all()
    assert calls == [("stocks", ["AMD"])]
    assert stocks_only.get_quote("AMD").price == 200.0


@pytest.mark.asyncio
async def test_set_watchlist_waits_for_cycle_then_prunes_and_refreshes(monkeypatch):
    """Reload waits for an in-flight cycle, drops removed state, keeps metadata fresh."""
    started = asyncio.Event()
    release = asyncio.Event()
    fetch_ids = []

    async def fake_crypto(_client, ids=None):
        fetch_ids.append(list(ids))
        started.set()
        if len(fetch_ids) == 1:
            await release.wait()
        return {coin: _make_quote(coin.upper(), 100.0, 1.0) for coin in ids}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    old = _watchlist_with(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
        )
    )
    new = _watchlist_with(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BT2", "Bitcoin New"),
            AssetSpec("solana", "crypto", "SOL", "Solana"),
        )
    )
    svc = DashboardService(watchlist=old)
    svc._update_asset("ethereum", _make_quote("ETH", 3000.0, 10.0))
    svc._update_asset("bitcoin", _make_quote("BTC", 50000.0, 100.0))

    cycle = asyncio.create_task(svc.refresh_all())
    await started.wait()
    swap = asyncio.create_task(svc.set_watchlist(new))
    await asyncio.sleep(0.01)

    assert not swap.done()
    assert svc.watchlist is old

    release.set()
    await asyncio.gather(cycle, swap)

    assert svc.watchlist is new
    assert fetch_ids == [["bitcoin", "ethereum"], ["bitcoin", "solana"]]
    assert svc.get_quote("ethereum") is None
    assert svc.get_quote("solana").name == "Solana"
    assert svc.get_quote("bitcoin").symbol == "BT2"
    assert svc.get_quote("bitcoin").name == "Bitcoin New"
