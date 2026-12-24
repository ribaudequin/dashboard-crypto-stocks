"""Tests for screen timing and rebuild serialisation."""

import asyncio
import time
from datetime import datetime, timezone

import pytest
from textual.app import App

from dashboard import service as service_module
from dashboard.alerts import Alert
from dashboard.models import Quote
from dashboard.screens import DashboardScreen
from dashboard.series import Bar
from dashboard.service import DashboardService
from dashboard.storage import HistoryStore
from dashboard.widgets import (
    PRO_EXTENDED_COLUMNS,
    PRO_EXTENDED_MIN_WIDTH,
    pro_columns_for_width,
)
from dashboard.watchlist import (
    AlertRules,
    AssetSpec,
    Watchlist,
    default_watchlist,
    load_watchlist,
)


class _FakeStatus:
    def __init__(self):
        self.text = ""

    def update(self, content):
        self.text = content.plain


class _FakeService:
    def __init__(self):
        self.in_progress = False
        self.last = None
        self.refresh_calls = 0

    async def refresh_all(self):
        self.refresh_calls += 1
        if self.in_progress:
            return
        self.last = time.monotonic()

    def all_quotes(self):
        return {}

    def get_price_history(self, key, n=None):
        return []

    def is_cycle_in_progress(self):
        return self.in_progress

    def last_cycle_end(self):
        return self.last


@pytest.mark.asyncio
async def test_manual_refresh_resets_countdown():
    """A completed manual refresh resets next refresh to 60s/last update 0s."""
    service = _FakeService()
    service.last = time.monotonic() - 45
    screen = DashboardScreen(service=service)
    screen._status = _FakeStatus()

    await screen.action_refresh()

    assert service.refresh_calls == 1
    assert "next refresh in 60s" in screen._status.text
    assert "last update 0s ago" in screen._status.text


@pytest.mark.asyncio
async def test_overlapping_manual_refresh_keeps_cycle_state():
    """A manual refresh skipped during a cycle does not reset the countdown."""
    service = _FakeService()
    old_last = time.monotonic() - 45
    service.last = old_last
    service.in_progress = True
    screen = DashboardScreen(service=service)
    screen._status = _FakeStatus()

    await screen.action_refresh()

    assert service.refresh_calls == 1
    assert service.last == old_last
    assert screen._status.text == "⟳ refreshing market data…"


@pytest.mark.asyncio
async def test_request_rebuild_serialises_overlapping_requests():
    """Overlapping rebuild requests run one at a time."""
    screen = DashboardScreen(service=object())
    active = 0
    max_active = 0
    calls = 0

    async def fake_rebuild():
        nonlocal active, max_active, calls
        active += 1
        calls += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1

    screen._rebuild_layout = fake_rebuild

    await asyncio.gather(*(screen._request_rebuild() for _ in range(5)))

    assert max_active == 1
    assert calls == 5


class _HeadlessApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


@pytest.mark.asyncio
async def test_headless_rapid_toggles_and_resize_keep_final_layout():
    """Rapid c presses + resizes keep all assets and the final layout/width."""
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert len(screen._cards) == 13

        await asyncio.gather(
            screen.action_toggle_layout(),
            screen.action_toggle_layout(),
            pilot.resize_terminal(96, 30),
        )
        await pilot.pause()
        assert len(screen._cards) == 13

        await screen.action_toggle_layout()
        await pilot.resize_terminal(80, 24)
        await pilot.resize_terminal(140, 40)
        await pilot.resize_terminal(80, 24)
        await pilot.pause()

        assert screen._layout == "professional"
        assert len(screen._cards) == 13
        assert not screen._rebuild_lock.locked()


@pytest.mark.asyncio
async def test_headless_width_sweep_adds_extended_table_only_at_136():
    """Professional rows stay one line and fill width - 4 across 80-160 columns."""
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 30)) as pilot:
        for width in (80, 95, 96, 116, 117, 135, 136, 140, 160):
            await pilot.resize_terminal(width, 30)
            await pilot.pause()
            assert screen._pro_columns == pro_columns_for_width(width)
            if width >= PRO_EXTENDED_MIN_WIDTH:
                assert screen._pro_columns == PRO_EXTENDED_COLUMNS
            else:
                assert "macd" not in screen._pro_columns
                assert "vol" not in screen._pro_columns

            row = next(iter(screen._cards.values()))
            assert row.size.height == 1
            assert len(row.renderable.plain) == width - 4


def _two_plus_three_watchlist() -> Watchlist:
    return Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTX", "Bitcoin Custom"),
            AssetSpec("solana", "crypto", "LONGTICKER", "Very Long Solana Name Here"),
        ),
        stocks=(
            AssetSpec("AMD", "stock", "AMD", "AMD Custom"),
            AssetSpec("NVDA", "stock", "NVDX", "Nvidia Custom"),
            AssetSpec("META", "stock", "META", "Meta Custom"),
        ),
        alerts=AlertRules(),
        source="file",
    )


@pytest.mark.asyncio
async def test_headless_custom_watchlist_renders_all_layouts_and_widths():
    """2 crypto + 3 stocks render 5 rows/cards in every layout at 80–140 cols."""
    service = _FakeService()
    service.watchlist = _two_plus_three_watchlist()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert len(screen._cards) == 5
        assert set(screen._cards) == {"bitcoin", "solana", "AMD", "NVDA", "META"}
        row = screen._cards["solana"]
        assert row.spec.ticker == "LONGTICKER"
        assert row.spec.name == "Very Long Solana Name Here"

        for width in (80, 96, 104, 117, 140):
            await pilot.resize_terminal(width, 30)
            await pilot.pause()
            assert len(screen._cards) == 5
            total = width - 4
            assert sum(screen._pro_widths) + 2 * (len(screen._pro_columns) - 1) == total

        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._layout == "compact"
        assert len(screen._cards) == 5
        await pilot.resize_terminal(80, 30)
        await pilot.pause()
        assert len(screen._cards) == 5
        await pilot.resize_terminal(140, 30)
        await pilot.pause()
        assert len(screen._cards) == 5

        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._layout == "comfortable"
        assert len(screen._cards) == 5
        await pilot.resize_terminal(80, 30)
        await pilot.pause()
        assert len(screen._cards) == 5


class _ReloadFakeService(_FakeService):
    def __init__(self, watchlist):
        super().__init__()
        self.watchlist = watchlist
        self.set_calls = []

    async def set_watchlist(self, watchlist):
        self.watchlist = watchlist
        self.set_calls.append(watchlist)


@pytest.mark.asyncio
async def test_reload_watchlist_applies_valid_file_and_keeps_previous_on_error(tmp_path):
    """'w' reload swaps the list, rebuilds UI, and rejects invalid files safely."""
    path = tmp_path / "watchlist.toml"
    path.write_text(
        """
[[crypto]]
id = "bitcoin"
symbol = "BTX"
name = "Bitcoin Custom"

[[stock]]
symbol = "AMD"
name = "AMD Custom"
""".strip(),
        encoding="utf-8",
    )
    service = _ReloadFakeService(default_watchlist())
    screen = DashboardScreen(service=service, watchlist_path=path)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert len(screen._cards) == 13

        await screen.action_reload_watchlist()
        await pilot.pause()
        assert len(screen._cards) == 2
        assert service.watchlist.source == "file"
        assert screen._cards["bitcoin"].spec.ticker == "BTX"
        assert screen._cards["bitcoin"].spec.name == "Bitcoin Custom"
        assert screen._cards["AMD"].spec.name == "AMD Custom"

        path.write_text("[[crypto]\nnot toml", encoding="utf-8")
        previous = service.watchlist
        await screen.action_reload_watchlist()
        await pilot.pause()
        assert service.watchlist is previous
        assert len(service.set_calls) == 1
        assert len(screen._cards) == 2

    invalid_watchlist = load_watchlist(path)
    assert invalid_watchlist.error
    invalid_screen = DashboardScreen(
        service=_ReloadFakeService(invalid_watchlist), watchlist_path=path
    )
    notices = []
    invalid_screen.notify = lambda message, **kwargs: notices.append((message, kwargs))
    invalid_app = _HeadlessApp(invalid_screen)
    async with invalid_app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert invalid_screen._watchlist_error_shown is True
        assert len(notices) == 1
        assert "Watchlist:" in notices[0][0]
        assert len(invalid_screen._cards) == 13


@pytest.mark.asyncio
async def test_headless_restart_loads_db_bars_before_api(monkeypatch, tmp_path):
    """A restarted app mounts from stored bars while the first API cycle is pending."""
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    now_ts = int(time.time())
    store.upsert_bars(
        "bitcoin",
        [
            Bar(
                ts=now_ts - 7200,
                close=100.0,
                high=None,
                low=None,
                has_ohlc=False,
                synthetic_ts=False,
            ),
            Bar(
                ts=now_ts - 3600,
                close=101.0,
                high=None,
                low=None,
                has_ohlc=False,
                synthetic_ts=False,
            ),
        ],
        source="coingecko",
    )
    monkeypatch.setattr(service_module, "open_default_store", lambda: store)
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_crypto(_client, ids=None, *, include_history=True, now=None):
        started.set()
        await release.wait()
        return {}, {}

    async def no_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", blocked_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", no_stocks)

    watchlist = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=AlertRules(),
        source="file",
    )
    service = DashboardService(watchlist=watchlist)
    await service.start()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await started.wait()
            await pilot.pause()
            assert service.all_quotes() == {}
            assert service.get_price_history("bitcoin") == [100.0, 101.0]
            assert len(screen._cards) == 1
            screen._populate_assets()
    finally:
        release.set()
        await service.stop()


class _AlertFakeService(_FakeService):
    def __init__(self):
        super().__init__()
        self.alerted_assets = frozenset()
        self.last_cycle_alerts = []
        self.last_alert_cycle_id = 0


def _alert_notices(notices):
    return [
        item
        for item in notices
        if "alerta(s)" in str(item[1].get("title", ""))
    ]


@pytest.mark.asyncio
async def test_alert_class_applied_cleared_and_toast_once_per_cycle():
    """Alert highlight follows service state; toast fires once per cycle id."""
    service = _AlertFakeService()
    service.alerted_assets = frozenset({"bitcoin"})
    service.last_cycle_alerts = [
        Alert("bitcoin", "percent_change_abs", "BTC: +10.00% em 24h", 100)
    ]
    service.last_alert_cycle_id = 1
    screen = DashboardScreen(service=service)
    notices = []
    screen.notify = lambda message, **kwargs: notices.append((message, kwargs))
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert screen._cards["bitcoin"].has_class("alert")
        assert not screen._cards["ethereum"].has_class("alert")
        alerts_shown = _alert_notices(notices)
        assert len(alerts_shown) == 1
        assert alerts_shown[0][0] == "BTC: +10.00% em 24h"
        assert alerts_shown[0][1]["title"] == "1 alerta(s)"

        # Toggle/rebuild in the same cycle: highlight kept, no extra toast.
        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._layout == "compact"
        assert screen._cards["bitcoin"].has_class("alert")
        assert not screen._cards["ethereum"].has_class("alert")
        assert len(_alert_notices(notices)) == 1

        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._cards["bitcoin"].has_class("alert")
        assert len(_alert_notices(notices)) == 1

        # Next cycle without alerts clears the highlight and adds no toast.
        service.alerted_assets = frozenset()
        service.last_cycle_alerts = []
        service.last_alert_cycle_id = 2
        screen._populate_assets()
        assert not screen._cards["bitcoin"].has_class("alert")
        assert len(_alert_notices(notices)) == 1

        # A later alerting cycle shows one new toast.
        service.alerted_assets = frozenset({"bitcoin"})
        service.last_cycle_alerts = [
            Alert("bitcoin", "percent_change_abs", "BTC: +6.00% em 24h", 200)
        ]
        service.last_alert_cycle_id = 3
        screen._populate_assets()
        assert screen._cards["bitcoin"].has_class("alert")
        assert len(_alert_notices(notices)) == 2


@pytest.mark.asyncio
async def test_alert_highlight_in_all_layouts_and_widths():
    service = _AlertFakeService()
    service.alerted_assets = frozenset({"bitcoin"})
    service.last_cycle_alerts = [
        Alert("bitcoin", "percent_change_abs", "BTC: +10.00% em 24h", 100)
    ]
    service.last_alert_cycle_id = 1
    screen = DashboardScreen(service=service)
    notices = []
    screen.notify = lambda message, **kwargs: notices.append((message, kwargs))
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.pause()
        for layout in ("professional", "compact", "comfortable"):
            assert screen._layout == layout
            for width in (80, 104, 117, 136, 160):
                await pilot.resize_terminal(width, 30)
                await pilot.pause()
                assert len(screen._cards) == 13
                assert screen._cards["bitcoin"].has_class("alert")
                assert not screen._cards["ethereum"].has_class("alert")
            await screen.action_toggle_layout()
            await pilot.pause()
        assert len(_alert_notices(notices)) == 1


@pytest.mark.asyncio
async def test_service_cycle_notifies_once_and_ui_actions_do_not_reevaluate(
    monkeypatch,
):
    """One service cycle = one evaluation; toggle/resize/rebuild add no alerts."""
    notifier_calls = []

    async def notifier(title, body):
        notifier_calls.append((title, body))

    change_percentages = [1.0, 10.0, 10.0]
    quota = {"index": 0}

    def make_quote(percent):
        return Quote(
            symbol="BTC",
            name="Bitcoin",
            price=100.0,
            change_24h=percent,
            change_percent_24h=percent,
            updated_at=datetime.now(timezone.utc),
            source="coingecko",
        )

    async def fake_crypto(_client, ids=None, *, include_history=True, now=None):
        index = min(quota["index"], len(change_percentages) - 1)
        quota["index"] += 1
        return {"bitcoin": make_quote(change_percentages[index])}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)

    watchlist = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=AlertRules(percent_change_abs=5.0),
        source="file",
    )
    service = DashboardService(watchlist=watchlist, notifier=notifier)
    screen = DashboardScreen(service=service)
    screen.notify = lambda message, **kwargs: None
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        for _ in range(100):
            if service.last_alert_cycle_id >= 1:
                break
            await pilot.pause()
            await asyncio.sleep(0.01)
        assert service.last_alert_cycle_id == 1
        assert notifier_calls == []

        await screen.action_refresh()
        await pilot.pause()
        assert service.last_alert_cycle_id == 2
        assert notifier_calls == [("Dashboard: 1 alerta(s)", "BTC: +10.00% em 24h")]
        assert screen._cards["bitcoin"].has_class("alert")

        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._cards["bitcoin"].has_class("alert")
        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._cards["bitcoin"].has_class("alert")
        await pilot.resize_terminal(80, 24)
        await pilot.pause()
        await screen._request_rebuild()
        await pilot.pause()
        assert service.last_alert_cycle_id == 2
        assert len(notifier_calls) == 1
        assert screen._cards["bitcoin"].has_class("alert")

        # Manual refresh evaluates once more; the repeated edge stays quiet.
        await screen.action_refresh()
        await pilot.pause()
        assert service.last_alert_cycle_id == 3
        assert len(notifier_calls) == 1
        assert not screen._cards["bitcoin"].has_class("alert")
