"""Tests for the DashboardService layer and SQLite history integration."""

import asyncio
import json
import sqlite3
import time
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from dashboard import service as service_module
from dashboard.alerts import KIND_PERCENT_CHANGE, Alert
from dashboard.models import Quote
from dashboard.series import Bar, PricePoint, PriceSeries
from dashboard.service import DashboardService
from dashboard.storage import HistoryStore
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist


def _make_quote(symbol: str, price: float, change: float, **overrides) -> Quote:
    data = dict(
        symbol=symbol,
        name=symbol,
        price=price,
        change_24h=change,
        change_percent_24h=change / price * 100 if price else 0.0,
        updated_at=datetime.now(timezone.utc),
        source="test",
        error=None,
    )
    data.update(overrides)
    return Quote(**data)


def _failed_quote(error: str = "API error") -> Quote:
    return Quote(
        symbol="BTC",
        name="Bitcoin",
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="coingecko",
        error=error,
    )


def _series(
    values,
    *,
    interval: int,
    end_ts: int,
    synthetic: bool,
    ohlc: bool = False,
) -> PriceSeries:
    count = len(values)
    points = [
        PricePoint(
            ts=end_ts - (count - 1 - index) * interval,
            price=float(value),
            high=float(value) + 2.0 if ohlc else None,
            low=float(value) - 1.0 if ohlc else None,
            synthetic_ts=synthetic,
        )
        for index, value in enumerate(values)
    ]
    return PriceSeries(
        points=points,
        interval_seconds=interval,
        synthetic_ts=synthetic,
    )


def _watchlist_with(crypto=(), stocks=(), psi20=()):
    return Watchlist(
        crypto=tuple(crypto),
        stocks=tuple(stocks),
        psi20=tuple(psi20),
        alerts=AlertRules(),
        source="file",
    )


def test_update_asset_keeps_last_known_value_on_failure():
    """When a quote fails, the service should keep the last known value."""
    service = DashboardService()

    live = _make_quote(
        "BTC",
        50000.0,
        100.0,
        volume=1_200_000_000.0,
        day_high=51000.0,
        day_low=47000.0,
    )
    service._update_asset("bitcoin", live)
    assert service.get_quote("bitcoin").price == 50000.0

    service._update_asset("bitcoin", _failed_quote())

    q = service.get_quote("bitcoin")
    assert q.price == 50000.0
    assert q.volume == 1_200_000_000.0
    assert q.day_high == 51000.0
    assert q.day_low == 47000.0
    assert q.error == "network"
    assert service._state.assets["bitcoin"].consecutive_failures == 1
    # Failure must not add or replace bars.
    assert len(service.get_bars("bitcoin")) == 1


def test_update_asset_no_previous_value_on_failure():
    """When no previous value exists, failure quote is stored as-is."""
    service = DashboardService()

    service._update_asset("bitcoin", _failed_quote())

    q = service.get_quote("bitcoin")
    assert q.price is None
    assert q.error == "network"
    assert service.get_bars("bitcoin") == []


def test_update_asset_maps_technical_errors_to_reason_keys():
    service = DashboardService()
    live = _make_quote("BTC", 50000.0, 100.0)
    service._update_asset("bitcoin", live)
    cases = {
        "Timeout: read timed out": "timeout",
        "Rate limited (429) — retry after 60s": "rate_limit",
        "Unauthorized — Yahoo requires authentication": "auth",
        "Parse error: bad JSON": "parse",
        "Request error: connection reset": "network",
    }
    for technical, expected in cases.items():
        service._update_asset("bitcoin", _failed_quote(technical))
        assert service.get_quote("bitcoin").error == expected
        assert service.get_quote("bitcoin").price == 50000.0


def test_get_detail_data_reports_last_successful_age():
    service = DashboardService()
    service._update_asset("bitcoin", _make_quote("BTC", 50000.0, 100.0))
    state = service._state.assets["bitcoin"]
    state.last_successful_update = time.monotonic() - 720.0
    detail = service.get_detail_data("bitcoin")
    assert detail.last_successful_age_seconds is not None
    assert 720.0 <= detail.last_successful_age_seconds < 721.0
    missing = service.get_detail_data("unknown")
    assert missing.last_successful_age_seconds is None
    # A cached/startup quote on first failure keeps no monotonic success time.
    other = DashboardService()
    cached = _make_quote("ETH", 3000.0, 10.0, cached=True)
    other._update_asset("ethereum", cached)
    other._update_asset("ethereum", _failed_quote("Timeout: slow"))
    assert other.get_quote("ethereum").error == "timeout"
    assert other.get_detail_data("ethereum").last_successful_age_seconds is None


@pytest.mark.asyncio
async def test_refresh_all_skips_overlapping_cycle():
    """refresh_all should not start a new cycle if one is in progress."""
    service = DashboardService()
    service._state._cycle_in_progress = True

    await service.refresh_all()

    assert service.is_cycle_in_progress() is True


@pytest.mark.asyncio
async def test_refresh_all_records_cycle_end(monkeypatch):
    """A finished cycle records its end time after the start time."""
    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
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
async def test_refresh_all_times_out_stuck_cycle(monkeypatch, caplog):
    """A stuck refresh cycle is cancelled by the watchdog and frees the service."""
    async def stuck_cycle():
        await asyncio.sleep(10)

    svc = DashboardService()
    monkeypatch.setattr(svc, "_run_cycle", stuck_cycle)
    monkeypatch.setattr(service_module, "REFRESH_CYCLE_TIMEOUT_SECONDS", 0.01)

    caplog.set_level("ERROR")
    await svc.refresh_all()

    assert svc.is_cycle_in_progress() is False
    assert svc.last_cycle_end() is not None
    assert "Refresh cycle timed out" in caplog.text


@pytest.mark.asyncio
async def test_refresh_all_seeds_canonical_bars_with_live_close(monkeypatch):
    """API series are resampled into capped canonical bars and the live price merges."""
    now_ts = int(time.time())
    crypto_quote = _make_quote("BTC", 50000.0, 100.0)
    stock_quote = _make_quote("NVDA", 200.0, 4.0)
    crypto_history = _series(
        [100.0 + i for i in range(168)],
        interval=3600,
        end_ts=now_ts,
        synthetic=True,
    )
    stock_history = _series(
        [190.0 + i * 0.1 for i in range(130)],
        interval=900,
        end_ts=now_ts,
        synthetic=False,
        ohlc=True,
    )

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {"bitcoin": crypto_quote}, {"bitcoin": crypto_history}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {"NVDA": stock_quote}, {"NVDA": stock_history}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),),
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.refresh_all()

    btc_bars = svc.get_bars("bitcoin")
    btc_history = svc.get_price_history("bitcoin")
    assert len(btc_bars) == service_module.MAX_PRICE_HISTORY
    assert len(btc_history) == service_module.MAX_PRICE_HISTORY
    assert btc_history == [bar.close for bar in btc_bars]
    assert btc_history[-1] == 50000.0
    assert btc_bars[-1].has_ohlc is False

    nvda_bars = svc.get_bars("NVDA")
    assert len(nvda_bars) == service_module.MAX_PRICE_HISTORY
    assert nvda_bars[-1].close == 200.0

    # get_bars returns copies.
    copy = svc.get_bars("bitcoin")
    copy.clear()
    assert len(svc.get_bars("bitcoin")) == service_module.MAX_PRICE_HISTORY

    detail = svc.get_detail_data("bitcoin")
    assert detail.spec.key == "bitcoin"
    assert detail.quote.price == 50000.0
    assert detail.bars == svc.get_bars("bitcoin")
    assert detail.indicators.signal is not None

    missing = svc.get_detail_data("unknown")
    assert missing.spec is None
    assert missing.quote is None
    assert missing.bars == []
    assert missing.indicators.signal is None


@pytest.mark.asyncio
async def test_detail_periods_read_extended_history_from_sqlite_and_merge_live(
    monkeypatch, tmp_path
):
    """Detail periods 60/120/240 come from SQLite and keep live bars on top."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    bars = [
        Bar(
            ts=3600 * i,
            close=100.0 + i,
            high=101.0 + i,
            low=99.0 + i,
            has_ohlc=True,
            synthetic_ts=True,
        )
        for i in range(1, 301)
    ]
    store.upsert_bars("bitcoin", bars, source="coingecko")
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)
    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        for period in (60, 120, 240):
            detail = svc.get_detail_data("bitcoin", period)
            assert detail.period == period
            assert len(detail.bars) == period
            assert [bar.ts for bar in detail.bars] == [
                bar.ts for bar in bars[-period:]
            ]
            assert detail.indicators.rsi is not None

        default = svc.get_detail_data("bitcoin")
        assert default.period == 60 and len(default.bars) == 60
        capped = svc.get_detail_data("bitcoin", 999)
        assert capped.period == 240 and len(capped.bars) == 240

        live_ts = int(bars[-1].ts) + 3600
        svc._update_asset(
            "bitcoin",
            _make_quote("BTC", 999.0, 1.0),
            now_ts=live_ts,
        )
        after_live = svc.get_detail_data("bitcoin", 240)
        assert len(after_live.bars) == 240
        assert after_live.bars[-1].close == 999.0
        assert after_live.bars[-1].ts == live_ts
        assert after_live.bars[0].ts == bars[-239].ts
    finally:
        await svc.stop()


def test_update_asset_seed_history_fills_extended_detail_cache():
    """A 100-bar seed fills the detail cache beyond the 60-bar memory cap."""
    svc = DashboardService()
    now_ts = 3600 * 200
    history = _series(
        [100.0 + i for i in range(100)],
        interval=3600,
        end_ts=now_ts - 3600,
        synthetic=True,
    )
    svc._update_asset(
        "bitcoin",
        _make_quote("BTC", 200.0, 1.0),
        history,
        now_ts=now_ts,
    )

    assert len(svc.get_bars("bitcoin")) == 60
    detail = svc.get_detail_data("bitcoin", 120)
    assert detail.period == 120
    assert len(detail.bars) > 60
    assert detail.bars[-1].close == 200.0


def test_detail_period_falls_back_to_memory_without_store():
    svc = DashboardService()
    svc._update_asset("bitcoin", _make_quote("BTC", 50000.0, 1.0))

    detail = svc.get_detail_data("bitcoin", 120)
    assert detail.period == 120
    assert detail.bars == svc.get_bars("bitcoin")
    assert len(detail.bars) == 1

    missing = svc.get_detail_data("unknown", 240)
    assert missing.period == 240
    assert missing.bars == []
    assert missing.indicators.signal is None


def test_update_asset_merges_live_bucket_and_respects_ohlc_rules():
    """Live updates change close, extend range only with OHLC, cap at 60 bars."""
    service = DashboardService()
    interval = 3600
    now_ts = 100 * interval + 120
    seed = _series(
        [10.0 + i for i in range(80)],
        interval=interval,
        end_ts=now_ts,
        synthetic=True,
        ohlc=True,
    )

    service._update_asset(
        "bitcoin",
        _make_quote("BTC", 105.0, 1.0),
        seed,
        source="coingecko",
        now_ts=now_ts,
    )
    bars = service.get_bars("bitcoin")
    assert len(bars) == 60
    assert bars[-1].close == 105.0
    assert bars[-1].high == 105.0  # live close is above the seed high (91)
    assert bars[-1].low == 88.0  # seed low for the last bucket
    assert bars[-1].has_ohlc is True
    assert bars[-1].synthetic_ts is True

    service._update_asset(
        "bitcoin",
        _make_quote("BTC", 200.0, 2.0),
        source="coingecko",
        now_ts=now_ts + 30,
    )
    bars = service.get_bars("bitcoin")
    assert len(bars) == 60
    assert bars[-1].ts == 100 * interval
    assert bars[-1].close == 200.0
    assert bars[-1].high == 200.0
    assert bars[-1].low == 88.0

    service._update_asset(
        "bitcoin",
        _make_quote("BTC", 201.0, 2.0),
        source="coingecko",
        now_ts=now_ts + interval,
    )
    bars = service.get_bars("bitcoin")
    assert len(bars) == 60
    assert bars[-1].ts == 101 * interval
    assert bars[-1].close == 201.0
    assert bars[-1].has_ohlc is False
    assert bars[-1].high is None
    assert bars[-1].synthetic_ts is False

    # A close-only seed bucket stays close-only after a live update.
    close_only = _series(
        [50.0, 51.0],
        interval=interval,
        end_ts=now_ts + 2 * interval,
        synthetic=True,
        ohlc=False,
    )
    service._update_asset(
        "ethereum",
        _make_quote("ETH", 52.0, 1.0),
        close_only,
        source="coingecko",
        now_ts=now_ts + 2 * interval + 10,
    )
    eth_bar = service.get_bars("ethereum")[-1]
    assert eth_bar.close == 52.0
    assert eth_bar.has_ohlc is False
    assert eth_bar.high is None
    assert eth_bar.low is None


def test_all_quotes_returns_current_quotes():
    """all_quotes returns the current quote for each asset."""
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

    failed = _failed_quote("error")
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

    cached = _make_quote("BTC", 50000.0, 1.0, cached=True)
    assert cached.is_live is False
    assert cached.is_stale is True
    assert cached.is_offline is False


@pytest.mark.asyncio
async def test_start_loads_cached_quotes_and_first_cycle_replaces_them(
    monkeypatch, tmp_path
):
    """Cached SQLite quotes appear at startup; the first live fetch replaces them."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    old_quote = _make_quote(
        "BTC",
        49000.0,
        1.0,
        source="coingecko",
        updated_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
    )
    store.save_latest_quotes({"bitcoin": old_quote}, int(time.time()))
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {"bitcoin": _make_quote("BTC", 50000.0, 2.0, source="coingecko")}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)
    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        cached = svc.get_quote("bitcoin")
        assert cached.price == 49000.0
        assert cached.cached is True
        assert cached.is_stale is True

        await svc.refresh_all()
        live = svc.get_quote("bitcoin")
        assert live.price == 50000.0
        assert live.cached is False
        assert live.is_live is True
        saved = store.load_latest_quotes(["bitcoin"])["bitcoin"]
        assert saved.price == 50000.0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_startup_cached_quote_uses_watchlist_name(monkeypatch, tmp_path):
    """Cached quotes get the current watchlist ticker and name at startup."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    old_quote = _make_quote(
        "OLD",
        49000.0,
        1.0,
        name="Old Name",
        source="coingecko",
    )
    store.save_latest_quotes({"bitcoin": old_quote}, int(time.time()))
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)
    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin Renamed"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        cached = svc.get_quote("bitcoin")
        assert cached.cached is True
        assert cached.symbol == "BTC"
        assert cached.name == "Bitcoin Renamed"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_closed_market_error_quote_without_price_is_not_refetched(monkeypatch):
    """A closed market with only an error quote does not call Yahoo again."""
    monkeypatch.setattr(
        service_module, "market_is_open", lambda market, now=None: False
    )
    calls = []

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        calls.append(list(symbols))
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)
    watchlist = _watchlist_with(
        stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),)
    )
    svc = DashboardService(watchlist=watchlist)
    svc._update_asset(
        "NVDA",
        Quote(
            symbol="NVDA",
            name="NVIDIA",
            price=None,
            change_24h=None,
            change_percent_24h=None,
            updated_at=None,
            source="yfinance",
            error="timeout",
        ),
    )

    await svc.refresh_all()
    await svc.refresh_all()

    assert calls == []
    assert svc.get_quote("NVDA").error == "timeout"


@pytest.mark.asyncio
async def test_closed_market_skips_stock_fetch_once_quotes_exist(monkeypatch):
    """Stock calls stop while a market is closed; reopen resumes fetching."""
    open_markets = {"us": True, "lisbon": True}
    monkeypatch.setattr(
        service_module,
        "market_is_open",
        lambda market, now=None: open_markets[market],
    )
    calls = []

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        calls.append(list(symbols))
        return {symbol: _make_quote(symbol, 100.0, 1.0) for symbol in symbols}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)
    watchlist = _watchlist_with(
        stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),),
        psi20=(AssetSpec("CTT.LS", "stock", "CTT", "CTT"),),
    )
    svc = DashboardService(watchlist=watchlist)

    await svc.refresh_all()
    assert calls == [["NVDA", "CTT.LS"]]

    open_markets["lisbon"] = False
    await svc.refresh_all()
    assert calls[-1] == ["NVDA"]

    open_markets["us"] = False
    await svc.refresh_all()
    assert len(calls) == 2

    open_markets["lisbon"] = True
    await svc.refresh_all()
    assert calls[-1] == ["CTT.LS"]


@pytest.mark.asyncio
async def test_refresh_all_uses_active_watchlist_and_copies_metadata(monkeypatch):
    """Custom ids/symbols reach the clients; spec ticker/name win on quotes."""
    captured = {}

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        captured["ids"] = list(ids)
        return {
            "wrapped-bitcoin": _make_quote(
                "OLD",
                100.0,
                1.0,
                volume=1234.0,
                day_high=110.0,
                day_low=90.0,
            )
        }, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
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
    assert svc.get_quote("wrapped-bitcoin").volume == 1234.0
    assert svc.get_quote("wrapped-bitcoin").day_high == 110.0
    assert svc.get_quote("wrapped-bitcoin").day_low == 90.0
    assert svc.get_quote("NVDA").symbol == "NVX"
    assert svc.get_quote("NVDA").name == "Nvidia Custom"


@pytest.mark.asyncio
async def test_refresh_all_fetches_psi20_symbols_as_stocks(monkeypatch):
    """PSI-20 specs are fetched through the stock client and keep spec metadata."""
    captured = {}

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        captured["symbols"] = list(symbols)
        return {symbol: _make_quote(symbol, 5.5, 1.0) for symbol in symbols}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),),
        psi20=(
            AssetSpec("CTT.LS", "stock", "CTT", "CTT"),
            AssetSpec("EDP.LS", "stock", "EDP", "EDP"),
        ),
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.refresh_all()

    assert captured["symbols"] == ["NVDA", "CTT.LS", "EDP.LS"]
    assert svc.get_quote("CTT.LS").price == 5.5
    assert svc.get_quote("CTT.LS").symbol == "CTT"
    assert svc.get_quote("EDP.LS").symbol == "EDP"


@pytest.mark.asyncio
async def test_refresh_all_skips_empty_sections(monkeypatch):
    """An empty section never calls its client (stocks-only and crypto-only)."""
    calls = []

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        calls.append(("crypto", list(ids)))
        return {coin: _make_quote(coin.upper(), 100.0, 1.0) for coin in ids}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        calls.append(("stocks", list(symbols)))
        return {symbol: _make_quote(symbol, 200.0, 2.0) for symbol in symbols}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    crypto_only = DashboardService(
        watchlist=_watchlist_with(
            crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
        )
    )
    await crypto_only.refresh_all()
    assert calls == [("crypto", ["bitcoin"])]
    assert crypto_only.get_quote("bitcoin").price == 100.0

    calls.clear()
    stocks_only = DashboardService(
        watchlist=_watchlist_with(
            stocks=(AssetSpec("AMD", "stock", "AMD", "AMD"),)
        )
    )
    await stocks_only.refresh_all()
    assert calls == [("stocks", ["AMD"])]
    assert stocks_only.get_quote("AMD").price == 200.0


@pytest.mark.asyncio
async def test_start_drops_expired_cached_quotes(monkeypatch, tmp_path, caplog):
    """Cached quotes older than the config limit are ignored and deleted."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    old_quote = _make_quote("BTC", 49000.0, 1.0, source="coingecko")
    store.save_latest_quotes({"bitcoin": old_quote}, 1000)
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)
    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    with caplog.at_level("INFO", logger="dashboard.storage"):
        await svc.start()
    try:
        assert svc.get_quote("bitcoin") is None
        assert store.load_latest_quotes(["bitcoin"], max_age_seconds=None) == {}
    finally:
        await svc.stop()
    assert "Removed 1 expired cached quote(s)" in caplog.text


@pytest.mark.asyncio
async def test_set_watchlist_deletes_cached_quote_of_removed_asset(monkeypatch, tmp_path):
    """Removing an asset deletes its latest quote row but keeps stored bars."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    store.save_latest_quotes(
        {
            "bitcoin": _make_quote("BTC", 50000.0, 100.0, source="coingecko"),
            "ethereum": _make_quote("ETH", 3000.0, 10.0, source="coingecko"),
        },
        int(time.time()),
    )
    store.upsert_bars(
        "ethereum",
        [
            Bar(
                ts=int(time.time()) - 3600,
                close=3000.0,
                high=3010.0,
                low=2990.0,
                has_ohlc=True,
                synthetic_ts=True,
            )
        ],
        source="coingecko",
    )
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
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
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=old)
    await svc.start()
    try:
        assert svc.get_quote("ethereum") is not None
        await svc.set_watchlist(new)
        assert store.load_latest_quotes(["ethereum"], max_age_seconds=None) == {}
        assert "bitcoin" in store.load_latest_quotes(
            ["bitcoin"], max_age_seconds=None
        )
        assert [b.close for b in store.recent_bars("ethereum", 10)] == [3000.0]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_set_watchlist_waits_for_cycle_then_prunes_and_refreshes(monkeypatch):
    """Reload waits for an in-flight cycle, drops removed state, keeps metadata fresh."""
    started = asyncio.Event()
    release = asyncio.Event()
    fetch_ids = []

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        fetch_ids.append(list(ids))
        started.set()
        if len(fetch_ids) == 1:
            await release.wait()
        return {coin: _make_quote(coin.upper(), 100.0, 1.0) for coin in ids}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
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
    assert svc.get_bars("ethereum") == []
    assert svc.get_quote("solana").name == "Solana"
    assert svc.get_quote("bitcoin").symbol == "BT2"
    assert svc.get_quote("bitcoin").name == "Bitcoin New"


@pytest.mark.asyncio
async def test_start_stop_executor_and_db_bars_loaded_before_fetch(
    monkeypatch, tmp_path
):
    """start() opens DB on load, loads last 60 bars and owns one history executor."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    bars = [
        Bar(
            ts=3600 * i,
            close=100.0 + i,
            high=101.0 + i,
            low=99.0 + i,
            has_ohlc=True,
            synthetic_ts=True,
        )
        for i in range(1, 71)
    ]
    store.upsert_bars("bitcoin", bars, source="coingecko")
    store.upsert_bars("ethereum", bars[:2], source="coingecko")
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        assert svc.history_store is store
        executor = svc._history_executor
        assert executor is not None
        assert executor._max_workers == 1
        assert executor._thread_name_prefix == "history-store"
        assert len(svc.get_bars("bitcoin")) == 60
        assert svc.get_bars("bitcoin")[0].ts == bars[-60].ts
        assert svc.get_bars("ethereum") == []
        assert store.get_meta("last_prune_ts") is not None
    finally:
        await svc.stop()

    assert svc.history_store is None
    assert svc._history_executor is None
    assert store._conn is None


@pytest.mark.asyncio
async def test_seed_markers_skip_history_within_hour_and_refresh_when_stale(
    monkeypatch, tmp_path
):
    """Only missing/stale seeded:<asset> markers trigger history fetch."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)
    calls = []
    now_ts = int(time.time())
    series = _series(
        [100.0 + i for i in range(30)],
        interval=3600,
        end_ts=now_ts,
        synthetic=True,
    )

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        calls.append(include_history)
        quotes = {"bitcoin": _make_quote("BTC", 50000.0, 1.0)}
        histories = {"bitcoin": series} if include_history else {}
        return quotes, histories

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        await svc.refresh_all()
        assert calls == [True]
        marker_raw = store.get_meta("seeded:bitcoin")
        assert marker_raw is not None
        marker = json.loads(marker_raw)
        assert set(marker) == {"ts", "source", "interval_seconds", "synthetic_ts"}
        assert marker["source"] == "coingecko"
        assert marker["interval_seconds"] == 3600
        assert marker["synthetic_ts"] is True
        snapshot = store.latest_snapshot_before("bitcoin", marker["ts"] + 1)
        assert snapshot is not None
        assert snapshot.ts == marker["ts"]
        assert snapshot.signal is not None
        assert snapshot.close == 50000.0
        stored_bars = store.recent_bars("bitcoin", 60)
        assert len(stored_bars) == 30
        assert stored_bars[-1].close == 50000.0

        await svc.refresh_all()
        assert calls == [True, False]

        store.set_meta(
            "seeded:bitcoin",
            json.dumps(
                {
                    "ts": now_ts - 7200,
                    "source": "coingecko",
                    "interval_seconds": 3600,
                    "synthetic_ts": True,
                }
            ),
        )
        await svc.refresh_all()
        assert calls == [True, False, True]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_removed_asset_archived_and_new_asset_bars_load_before_fetch(
    monkeypatch, tmp_path
):
    """Removed assets stay in DB; newly active assets load stored bars before refresh."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    now_ts = int(time.time())
    stored_solana = [
        Bar(
            ts=now_ts - 7200,
            close=10.0,
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=False,
        ),
        Bar(
            ts=now_ts - 3600,
            close=11.0,
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=False,
        ),
    ]
    store.upsert_bars("solana", stored_solana, source="coingecko")
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)

    old = _watchlist_with(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
        )
    )
    new = _watchlist_with(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("solana", "crypto", "SOL", "Solana"),
        )
    )
    svc = DashboardService(watchlist=old)
    holder = {"svc": svc}
    captured_solana_bars = []
    call_count = 0

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            captured_solana_bars.extend(holder["svc"].get_bars("solana"))
        return {coin: _make_quote(coin.upper(), 100.0, 1.0) for coin in ids}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    await svc.start()
    try:
        await svc.refresh_all()
        # Solana is not active yet, so its stored bars are not loaded.
        assert svc.get_bars("solana") == []
        assert store.recent_bars("ethereum", 10)

        await svc.set_watchlist(new)
        assert captured_solana_bars == stored_solana
        assert svc.get_bars("ethereum") == []
        # Removed asset history remains archived in SQLite.
        assert store.recent_bars("ethereum", 10)
        assert svc.get_quote("solana").price == 100.0
        assert len(svc.get_bars("solana")) >= 2
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_persistence_disabled_at_start_keeps_ui_working(monkeypatch):
    """A missing history store does not stop cycles; persistence stays off."""
    monkeypatch.setattr(service_module, "open_default_store", lambda: None)

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {"bitcoin": _make_quote("BTC", 100.0, 1.0)}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        assert svc.history_store is None
        await svc.refresh_all()
        assert svc.get_quote("bitcoin").price == 100.0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_mid_run_sqlite_error_disables_persistence_without_breaking_cycle(
    monkeypatch, tmp_path
):
    """A SQLite error during persist disables the store; quotes still update."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)

    def failing_record_cycle(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(store, "record_cycle", failing_record_cycle)

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {"bitcoin": _make_quote("BTC", 123.0, 1.0)}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = _watchlist_with(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),)
    )
    svc = DashboardService(watchlist=watchlist)
    await svc.start()
    try:
        await svc.refresh_all()
        assert svc.get_quote("bitcoin").price == 123.0
        assert svc.history_store is None
        # A second cycle still works with persistence disabled.
        await svc.refresh_all()
        assert svc.get_quote("bitcoin").price == 123.0
    finally:
        await svc.stop()


def _set_service_clock(monkeypatch, ts):
    fixed = datetime.fromtimestamp(ts, tz=timezone.utc)

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fixed.replace(tzinfo=None)
            return fixed.astimezone(tz)

    monkeypatch.setattr(service_module, "datetime", _FixedDatetime)


def _bitcoin_alert_watchlist(alerts=None):
    return Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=alerts or AlertRules(),
        source="file",
    )


def _crypto_rules(**overrides):
    return AlertRules(crypto=replace(AlertRules().crypto, **overrides))


def _percent_sequence_fetch(changes):
    state = {"index": 0}

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        index = min(state["index"], len(changes) - 1)
        state["index"] += 1
        return {
            coin: _make_quote("BTC", 100.0, changes[index]) for coin in ids
        }, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    return fake_crypto, fake_stocks


@pytest.mark.asyncio
async def test_alert_cycle_baseline_fires_once_and_notifies_summary(monkeypatch):
    """Baseline cycle arms state, next edge fires one summary, repeats stay quiet."""
    calls = []

    async def notifier(title, body):
        calls.append((title, body))

    fake_crypto, fake_stocks = _percent_sequence_fetch([1.0, 10.0, 10.0])
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService(
        watchlist=_bitcoin_alert_watchlist(),
        notifier=notifier,
        notifications_enabled=True,
    )
    base = int(time.time())

    _set_service_clock(monkeypatch, base)
    await svc.refresh_all()
    assert calls == []
    assert svc.last_cycle_alerts == []
    assert svc.alerted_assets == frozenset()
    assert svc.last_alert_cycle_id == 1

    _set_service_clock(monkeypatch, base + 60)
    await svc.refresh_all()
    assert calls == [("Painel: 1 alerta(s)", "BTC: +10.00% em 24h")]
    assert [alert.kind for alert in svc.last_cycle_alerts] == [
        KIND_PERCENT_CHANGE
    ]
    assert svc.alerted_assets == {"bitcoin"}
    assert svc.last_alert_cycle_id == 2

    _set_service_clock(monkeypatch, base + 120)
    await svc.refresh_all()
    assert len(calls) == 1
    assert svc.last_cycle_alerts == []
    assert svc.alerted_assets == frozenset()
    assert svc.last_alert_cycle_id == 3


@pytest.mark.asyncio
async def test_notifier_exception_is_ignored_and_cycle_completes(monkeypatch):
    def broken_notifier(title, body):
        raise RuntimeError("dbus down")

    fake_crypto, fake_stocks = _percent_sequence_fetch([1.0, 10.0])
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService(
        watchlist=_bitcoin_alert_watchlist(),
        notifier=broken_notifier,
        notifications_enabled=True,
    )
    base = int(time.time())
    _set_service_clock(monkeypatch, base)
    await svc.refresh_all()
    _set_service_clock(monkeypatch, base + 60)
    await svc.refresh_all()

    assert len(svc.last_cycle_alerts) == 1
    assert svc.alerted_assets == {"bitcoin"}
    assert svc.last_alert_cycle_id == 2


@pytest.mark.asyncio
async def test_persistence_disabled_keeps_in_memory_cooldown(monkeypatch):
    """Without SQLite the engine keeps active/cooldown semantics in memory."""
    monkeypatch.setattr(service_module, "open_default_store", lambda: None)
    calls = []

    async def notifier(title, body):
        calls.append((title, body))

    fake_crypto, fake_stocks = _percent_sequence_fetch(
        [1.0, 10.0, 1.0, 10.0, 1.0, 10.0]
    )
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService(
        watchlist=_bitcoin_alert_watchlist(
            _crypto_rules(cooldown_minutes=15, percent_change_abs=5.0)
        ),
        notifier=notifier,
        notifications_enabled=True,
    )
    await svc.start()
    base = int(time.time())
    try:
        assert svc.history_store is None
        _set_service_clock(monkeypatch, base)
        await svc.refresh_all()  # baseline
        _set_service_clock(monkeypatch, base + 60)
        await svc.refresh_all()  # fires
        assert len(calls) == 1

        _set_service_clock(monkeypatch, base + 120)
        await svc.refresh_all()  # re-arm
        _set_service_clock(monkeypatch, base + 180)
        await svc.refresh_all()  # re-armed but inside cooldown
        assert len(calls) == 1
        assert svc.last_cycle_alerts == []
        assert svc._alert_engine.get(
            "bitcoin", KIND_PERCENT_CHANGE
        ).active is True

        _set_service_clock(monkeypatch, base + 960)
        await svc.refresh_all()  # false again after cooldown
        _set_service_clock(monkeypatch, base + 1020)
        await svc.refresh_all()  # cooldown elapsed: fires
        assert len(calls) == 2
        assert svc.last_alert_cycle_id == 6
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_restart_retains_alert_cooldown_and_active_state(monkeypatch, tmp_path):
    """A second service instance resumes snapshot/state/cooldown from SQLite."""
    path = tmp_path / "history.db"
    store1 = HistoryStore(path)
    store1.open()
    monkeypatch.setattr(service_module, "open_default_store", lambda: store1)
    calls1 = []

    async def notifier1(title, body):
        calls1.append((title, body))

    fake_crypto1, fake_stocks1 = _percent_sequence_fetch([1.0, 10.0])
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto1)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks1)
    alerts = _crypto_rules(cooldown_minutes=15, percent_change_abs=5.0)
    svc1 = DashboardService(
        watchlist=_bitcoin_alert_watchlist(alerts),
        notifier=notifier1,
        notifications_enabled=True,
    )
    base = int(time.time())
    await svc1.start()
    try:
        _set_service_clock(monkeypatch, base)
        await svc1.refresh_all()  # baseline
        _set_service_clock(monkeypatch, base + 60)
        await svc1.refresh_all()  # fires
    finally:
        await svc1.stop()
    assert len(calls1) == 1

    store2 = HistoryStore(path)
    store2.open()
    monkeypatch.setattr(service_module, "open_default_store", lambda: store2)
    calls2 = []

    async def notifier2(title, body):
        calls2.append((title, body))

    fake_crypto2, fake_stocks2 = _percent_sequence_fetch(
        [10.0, 1.0, 10.0, 1.0, 10.0]
    )
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto2)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks2)
    svc2 = DashboardService(
        watchlist=_bitcoin_alert_watchlist(alerts),
        notifier=notifier2,
        notifications_enabled=True,
    )
    await svc2.start()
    try:
        _set_service_clock(monkeypatch, base + 120)
        await svc2.refresh_all()  # still active from DB: no alert
        assert calls2 == []

        _set_service_clock(monkeypatch, base + 180)
        await svc2.refresh_all()  # re-arm
        _set_service_clock(monkeypatch, base + 240)
        await svc2.refresh_all()  # blocked by persisted cooldown
        assert calls2 == []

        _set_service_clock(monkeypatch, base + 1000)
        await svc2.refresh_all()  # re-arm after cooldown
        _set_service_clock(monkeypatch, base + 1020)
        await svc2.refresh_all()  # cooldown elapsed: fires
        assert calls2 == [("Painel: 1 alerta(s)", "BTC: +10.00% em 24h")]

        state = store2.get_alert_state("bitcoin", KIND_PERCENT_CHANGE)
        assert state is not None
        assert state.last_fired_ts == base + 1020
        assert [alert.ts for alert in store2.recent_alerts()] == [
            base + 60,
            base + 1020,
        ]
    finally:
        await svc2.stop()


@pytest.mark.asyncio
async def test_set_watchlist_prunes_alert_state_and_ignores_removed_assets(monkeypatch):
    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        return {coin: _make_quote(coin.upper(), 100.0, 10.0) for coin in ids}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)
    alerts = _crypto_rules(percent_change_abs=5.0)
    old = Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
        ),
        stocks=(),
        alerts=alerts,
        source="file",
    )
    new = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=alerts,
        source="file",
    )
    svc = DashboardService(watchlist=old)
    base = int(time.time())
    _set_service_clock(monkeypatch, base)
    await svc.refresh_all()
    assert svc._alert_engine.states_for("ethereum")
    assert svc._alert_engine.states_for("bitcoin")
    assert svc._last_cycle_alerts == []

    svc._last_cycle_alerts = [
        Alert("ethereum", KIND_PERCENT_CHANGE, "ETH: +10.00% em 24h", base)
    ]
    svc._alerted_assets = frozenset({"ethereum"})
    _set_service_clock(monkeypatch, base + 60)
    await svc.set_watchlist(new)

    assert svc.get_quote("ethereum") is None
    assert svc._alert_engine.states_for("ethereum") == []
    assert svc._alert_engine.states_for("bitcoin")
    assert "ethereum" not in svc._previous_snapshots
    assert svc.last_cycle_alerts == []
    assert svc.alerted_assets == frozenset()


@pytest.mark.asyncio
async def test_notifications_disabled_by_default_and_toggle_controls_delivery(monkeypatch):
    monkeypatch.setattr(service_module, "open_default_store", lambda: None)
    calls = []

    async def notifier(title, body):
        calls.append((title, body))

    fake_crypto, fake_stocks = _percent_sequence_fetch(
        [1.0, 10.0, 1.0, 10.0, 1.0, 10.0]
    )
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService(
        watchlist=_bitcoin_alert_watchlist(
            _crypto_rules(cooldown_minutes=0, percent_change_abs=5.0)
        ),
        notifier=notifier,
    )
    assert svc.notifications_enabled is False
    base = int(time.time())
    _set_service_clock(monkeypatch, base)
    await svc.refresh_all()  # baseline
    _set_service_clock(monkeypatch, base + 60)
    await svc.refresh_all()  # alert fires but notification is off
    assert [alert.kind for alert in svc.last_cycle_alerts] == [
        KIND_PERCENT_CHANGE
    ]
    assert calls == []

    svc.set_notifications_enabled(True)
    assert svc.notifications_enabled is True
    _set_service_clock(monkeypatch, base + 120)
    await svc.refresh_all()  # re-arm
    _set_service_clock(monkeypatch, base + 180)
    await svc.refresh_all()  # enabled: sends one summary
    assert calls == [("Painel: 1 alerta(s)", "BTC: +10.00% em 24h")]

    svc.set_notifications_enabled(False)
    _set_service_clock(monkeypatch, base + 240)
    await svc.refresh_all()  # re-arm
    _set_service_clock(monkeypatch, base + 300)
    await svc.refresh_all()  # disabled again: stays quiet
    assert len(svc.last_cycle_alerts) == 1
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_alert_thresholds_apply_per_asset_kind(monkeypatch):
    changes = [1.0, 6.0, 10.0]
    crypto_cycle = {"index": 0}
    stock_cycle = {"index": 0}

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        current = crypto_cycle["index"]
        crypto_cycle["index"] += 1
        return {
            coin: _make_quote("BTC", 100.0, changes[current]) for coin in ids
        }, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        current = stock_cycle["index"]
        stock_cycle["index"] += 1
        return {
            symbol: _make_quote(symbol, 100.0, changes[current])
            for symbol in symbols or []
        }, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)
    watchlist = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(AssetSpec("AMD", "stock", "AMD", "AMD"),),
        alerts=AlertRules(),
        source="file",
    )
    svc = DashboardService(watchlist=watchlist)
    base = int(time.time())

    _set_service_clock(monkeypatch, base)
    await svc.refresh_all()  # baseline
    assert svc.last_cycle_alerts == []

    _set_service_clock(monkeypatch, base + 60)
    await svc.refresh_all()  # both at +6%: only stock crosses its 5% threshold
    assert [(alert.asset, alert.kind) for alert in svc.last_cycle_alerts] == [
        ("AMD", KIND_PERCENT_CHANGE)
    ]

    _set_service_clock(monkeypatch, base + 120)
    await svc.refresh_all()  # both at +10%: crypto crosses its 10% threshold
    assert [(alert.asset, alert.kind) for alert in svc.last_cycle_alerts] == [
        ("bitcoin", KIND_PERCENT_CHANGE)
    ]
