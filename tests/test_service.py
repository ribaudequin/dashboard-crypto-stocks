"""Tests for the DashboardService layer (mocked, no network)."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from dashboard import service as service_module
from dashboard.models import Quote
from dashboard.service import DashboardService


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
    async def fake_crypto(_client):
        return {}

    async def fake_stocks(delay_seconds=0.0):
        return {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    svc = DashboardService()
    assert svc.last_cycle_end() is None
    await svc.refresh_all()
    assert svc.last_cycle_end() is not None
    assert svc.last_cycle_end() >= svc.last_cycle_start()
    assert svc.is_cycle_in_progress() is False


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
