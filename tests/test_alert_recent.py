"""Tests for recent-alert fade highlighting (plan v3, Phase 5)."""

import pytest
from textual.app import App

from dashboard.alerts import KIND_PERCENT_CHANGE, Alert
from dashboard.config import ALERT_HIGHLIGHT_CYCLES
from dashboard.screens import DashboardScreen
from dashboard.service import DashboardService
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist


def _watchlist():
    return Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
        ),
        stocks=(),
        alerts=AlertRules(),
        source="file",
    )


def _alert(asset="bitcoin", ts=100):
    return Alert(asset, KIND_PERCENT_CHANGE, f"{asset}: +10.00% em 24h", ts)


def _tick(svc, alerts):
    svc._last_alert_cycle_id += 1
    svc._last_cycle_alerts = list(alerts)
    svc._record_alert_highlight(list(alerts))


def test_recent_alert_assets_follows_fade_window():
    assert ALERT_HIGHLIGHT_CYCLES == 3
    svc = DashboardService(watchlist=_watchlist())

    _tick(svc, [_alert()])
    assert svc.alerted_assets == frozenset({"bitcoin"})
    assert svc.recent_alert_assets == frozenset()

    _tick(svc, [])  # age 1
    assert svc.alerted_assets == frozenset()
    assert svc.recent_alert_assets == frozenset({"bitcoin"})

    _tick(svc, [])  # age 2 (last highlighted cycle)
    assert svc.recent_alert_assets == frozenset({"bitcoin"})

    _tick(svc, [])  # age 3: outside the window, entry pruned
    assert svc.recent_alert_assets == frozenset()
    assert "bitcoin" not in svc._alert_last_cycle


def test_recent_alert_does_not_leak_to_other_assets_or_cycles():
    svc = DashboardService(watchlist=_watchlist())
    _tick(svc, [_alert("bitcoin")])
    _tick(svc, [_alert("ethereum")])
    assert svc.alerted_assets == frozenset({"ethereum"})
    assert svc.recent_alert_assets == frozenset({"bitcoin"})

    # A new alert for bitcoin makes it fresh again, not recent.
    _tick(svc, [_alert("bitcoin")])
    assert svc.alerted_assets == frozenset({"bitcoin"})
    assert svc.recent_alert_assets == frozenset({"ethereum"})


@pytest.mark.asyncio
async def test_set_watchlist_prunes_recent_alert_state():
    rules = AlertRules()
    old = Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
        ),
        stocks=(),
        alerts=rules,
        source="file",
    )
    new = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=rules,
        source="file",
    )
    svc = DashboardService(watchlist=old)

    async def _noop_refresh():
        return None

    svc.refresh_all = _noop_refresh
    _tick(svc, [_alert("bitcoin"), _alert("ethereum")])
    _tick(svc, [])  # both are now recent
    assert svc.recent_alert_assets == frozenset({"bitcoin", "ethereum"})

    await svc.set_watchlist(new)
    assert svc.recent_alert_assets == frozenset({"bitcoin"})
    assert "ethereum" not in svc._alert_last_cycle


class _HeadlessApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


class _FakeService:
    def __init__(self):
        self.watchlist = _watchlist()
        self.alerted_assets = frozenset()
        self.recent_alert_assets = frozenset()
        self.last_cycle_alerts = []
        self.last_alert_cycle_id = 0

    async def refresh_all(self):
        pass

    def all_quotes(self):
        return {}

    def get_price_history(self, key, n=None):
        return []

    def is_cycle_in_progress(self):
        return False

    def last_cycle_end(self):
        return None


@pytest.mark.asyncio
async def test_screen_switches_alert_to_alert_recent_then_clears():
    service = _FakeService()
    screen = DashboardScreen(service=service)
    notices = []
    screen.notify = lambda message, **kwargs: notices.append((message, kwargs))

    def alert_notices():
        return [
            item
            for item in notices
            if "alerta" in str(item[1].get("title", ""))
        ]

    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        service.alerted_assets = frozenset({"bitcoin"})
        service.recent_alert_assets = frozenset()
        service.last_cycle_alerts = [_alert()]
        service.last_alert_cycle_id = 1
        screen._populate_assets()
        card = screen._cards["bitcoin"]
        assert card.has_class("alert")
        assert not card.has_class("alert-recent")
        assert len(alert_notices()) == 1

        # Next cycles without new alerts: softer class, same toast count.
        service.alerted_assets = frozenset()
        service.last_cycle_alerts = []
        service.last_alert_cycle_id = 2
        service.recent_alert_assets = frozenset({"bitcoin"})
        screen._populate_assets()
        assert not card.has_class("alert")
        assert card.has_class("alert-recent")
        assert not screen._cards["ethereum"].has_class("alert-recent")
        assert len(alert_notices()) == 1

        # Works in all layouts (same card object class names survive rebuild).
        for layout in ("compact", "comfortable", "professional"):
            await screen.action_toggle_layout()
            await pilot.pause()
            assert screen._layout == layout
            assert screen._cards["bitcoin"].has_class("alert-recent")
            assert not screen._cards["bitcoin"].has_class("alert")
        assert len(alert_notices()) == 1

        # Outside the window: no highlight class at all.
        service.recent_alert_assets = frozenset()
        service.last_alert_cycle_id = 4
        screen._populate_assets()
        card = screen._cards["bitcoin"]
        assert not card.has_class("alert")
        assert not card.has_class("alert-recent")
        assert len(alert_notices()) == 1


@pytest.mark.asyncio
async def test_screen_recent_alert_combines_with_selection():
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        service.recent_alert_assets = frozenset({"bitcoin"})
        screen.selected_key = "bitcoin"
        screen._populate_assets()
        card = screen._cards["bitcoin"]
        assert card.has_class("selected")
        assert card.has_class("alert-recent")
        assert not card.has_class("alert")
