"""Tests for screen timing and rebuild serialisation."""

import asyncio
import time
from datetime import datetime, time as dt_time, timezone

import pytest
from textual.app import App
from textual.containers import Vertical
from textual.widgets import Footer, Static
from textual.widgets._footer import FooterKey

from dashboard import i18n as i18n_module
from dashboard import main as main_module
from dashboard import screens as screens_module
from dashboard import service as service_module
from dashboard.alerts import Alert
from dashboard.analysis import compute_indicators
from dashboard.models import Quote
from dashboard.markets import (
    MARKET_LISBON,
    MARKET_US,
    REASON_HOLIDAY,
    REASON_OPEN,
    MarketStatus,
)
from dashboard.screens import DashboardScreen
from dashboard.series import Bar
from dashboard.service import DashboardService, DetailData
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
    assert "próxima atualização em 60s" in screen._status.text
    assert "última atualização há 0s" in screen._status.text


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
    assert screen._status.text == "⟳ a atualizar dados de mercado…"


def test_refresh_delays_use_configured_ranges(monkeypatch):
    """Startup delay is 0–30 s; per-cycle jitter is ±5 s around 60 s."""
    calls = []
    values = iter([0.0, 30.0, -5.0, 0.0, 5.0])

    def fake_uniform(low, high):
        calls.append((low, high))
        return next(values)

    monkeypatch.setattr(screens_module.random, "uniform", fake_uniform)
    assert screens_module._startup_refresh_delay() == 0.0
    assert screens_module._startup_refresh_delay() == 30.0
    assert screens_module._cycle_refresh_delay() == 55.0
    assert screens_module._cycle_refresh_delay() == 60.0
    assert screens_module._cycle_refresh_delay() == 65.0
    assert calls == [
        (0.0, 30.0),
        (0.0, 30.0),
        (-5.0, 5.0),
        (-5.0, 5.0),
        (-5.0, 5.0),
    ]


@pytest.mark.asyncio
async def test_auto_refresh_loop_applies_startup_delay_and_cycle_jitter(monkeypatch):
    """The loop sleeps the startup delay first and jittered waits between cycles."""
    service = _FakeService()
    screen = DashboardScreen(service=service)
    screen._status = _FakeStatus()
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    values = iter([12.5, 5.0, -5.0])
    monkeypatch.setattr(screens_module.random, "uniform", lambda low, high: next(values))
    monkeypatch.setattr(screens_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        await screen._auto_refresh_loop()

    assert sleeps == [12.5, 65.0, 55.0]
    assert service.refresh_calls == 2
    assert screen._next_refresh_delay == 55.0


def test_status_countdown_uses_next_refresh_delay():
    """Countdown reflects the actual jittered delay chosen for the next cycle."""
    service = _FakeService()
    service.last = time.monotonic()
    screen = DashboardScreen(service=service)
    screen._status = _FakeStatus()
    screen._next_refresh_delay = 55.0

    screen._update_status()

    assert "próxima atualização em 55s" in screen._status.text


def _fake_market_status(market, *, open_=True, early=False, holiday=None):
    if open_:
        return MarketStatus(
            market=market,
            is_open=True,
            reason=REASON_OPEN,
            next_change=datetime(2026, 12, 23, 16, 30, tzinfo=timezone.utc),
            open_time=dt_time(8, 0) if market == MARKET_LISBON else dt_time(9, 30),
            close_time=dt_time(13, 5) if early else dt_time(16, 30),
            early_close=early,
        )
    return MarketStatus(
        market=market,
        is_open=False,
        reason=REASON_HOLIDAY if holiday else "outside_hours",
        next_change=datetime(2026, 12, 28, 8, 0, tzinfo=timezone.utc),
        open_time=dt_time(8, 0) if market == MARKET_LISBON else dt_time(9, 30),
        holiday_id=holiday,
    )


@pytest.mark.asyncio
async def test_section_titles_show_open_and_closed_market_status(monkeypatch):
    """Open sections show close time; closed holidays show FECHADO + name."""
    def fake_status(market, now=None):
        if market == MARKET_US:
            return _fake_market_status(MARKET_US, open_=True)
        return _fake_market_status(MARKET_LISBON, open_=False, holiday="christmas")

    monkeypatch.setattr(screens_module, "market_status", fake_status)
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        stocks_title = screen.query_one("#stocks-title", Static).renderable.plain
        psi20_title = screen.query_one("#psi20-title", Static).renderable.plain
        assert "AÇÕES · NASDAQ" in stocks_title
        assert "ABERTO" in stocks_title
        assert "fecha às 16:30" in stocks_title
        assert "FECHADO" not in stocks_title
        assert "PSI-20 · LISBOA" in psi20_title
        assert "FECHADO · feriado: Natal" in psi20_title


def test_market_status_summary_early_close_and_english():
    """Early-close and English labels render from the same status object."""
    status = _fake_market_status(MARKET_LISBON, open_=True, early=True)
    assert screens_module._market_status_summary(status) == (
        "ABERTO · fecha às 13:05 (fecho antecipado)"
    )
    i18n_module.set_language(i18n_module.LANGUAGE_EN)
    assert screens_module._market_status_summary(status) == (
        "OPEN · closes at 13:05 (early close)"
    )
    closed = _fake_market_status(MARKET_US, open_=False, holiday="christmas")
    assert screens_module._market_status_summary(closed) == (
        "CLOSED · holiday: Christmas"
    )


def test_section_market_status_is_none_when_section_mixes_markets():
    mixed = [
        AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),
        AssetSpec("CTT.LS", "stock", "CTT", "CTT"),
    ]
    assert screens_module._section_market_status(mixed) is None
    pure = [AssetSpec("NVDA", "stock", "NVDA", "NVIDIA")]
    assert screens_module._section_market_status(pure).market == MARKET_US
    assert screens_module._section_market_status([]) is None


def test_update_mode_texts_swallows_only_lookup_errors(monkeypatch):
    screen = DashboardScreen(service=object())
    screen._update_mode_texts()
    screen._update_back_text()

    def boom(*args, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(DashboardScreen, "query_one", boom)
    with pytest.raises(ValueError):
        screen._update_mode_texts()
    with pytest.raises(ValueError):
        screen._update_back_text()


@pytest.mark.asyncio
async def test_tick_updates_market_status_without_refresh(monkeypatch):
    """A market change between cycles updates the title on the 1 s tick."""
    state = {"us_open": True}

    def fake_status(market, now=None):
        if market == MARKET_US:
            if state["us_open"]:
                return _fake_market_status(MARKET_US, open_=True)
            return _fake_market_status(
                MARKET_US, open_=False, holiday="christmas"
            )
        return _fake_market_status(MARKET_LISBON, open_=True)

    monkeypatch.setattr(screens_module, "market_status", fake_status)
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        title = lambda: screen.query_one("#stocks-title", Static).renderable.plain
        assert "ABERTO" in title()

        state["us_open"] = False
        screen._tick()
        await pilot.pause()
        assert "FECHADO · feriado: Natal" in title()
        assert service.refresh_calls == 0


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
        assert len(screen._cards) == 19

        await asyncio.gather(
            screen.action_toggle_layout(),
            screen.action_toggle_layout(),
            pilot.resize_terminal(96, 30),
        )
        await pilot.pause()
        assert len(screen._cards) == 19

        await screen.action_toggle_layout()
        await pilot.resize_terminal(80, 24)
        await pilot.resize_terminal(140, 40)
        await pilot.resize_terminal(80, 24)
        await pilot.pause()

        assert screen._layout == "professional"
        assert len(screen._cards) == 19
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
        assert len(screen._cards) == 19

        await screen.action_reload_watchlist()
        await pilot.pause()
        assert len(screen._cards) == 2
        assert service.watchlist.source == "file"
        assert screen._cards["bitcoin"].spec.ticker == "BTX"
        assert screen._cards["bitcoin"].spec.name == "Bitcoin Custom"
        assert screen._cards["AMD"].spec.name == "AMD Custom"
        assert screen.query_one("#psi20-title", Static).display is False
        assert screen.query_one("#psi20-section", Vertical).display is False

        path.write_text("[[crypto]\nnot toml", encoding="utf-8")
        previous = service.watchlist
        await screen.action_reload_watchlist()
        await pilot.pause()
        assert service.watchlist is previous
        assert len(service.set_calls) == 1
        assert len(screen._cards) == 2

        path.write_text('[[psi20]]\nsymbol = "EDP.LS"', encoding="utf-8")
        await screen.action_reload_watchlist()
        await pilot.pause()
        assert len(service.set_calls) == 2
        assert list(screen._cards) == ["EDP.LS"]
        assert screen.query_one("#psi20-title", Static).display is True
        assert screen.query_one("#psi20-section", Vertical).display is True
        title = screen.query_one("#psi20-title", Static).renderable.plain
        assert "PSI-20 · LISBOA" in title and "1 ativo" in title

        path.write_text("[[crypto]\nnot toml", encoding="utf-8")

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
        assert "Lista:" in notices[0][0]
        assert len(invalid_screen._cards) == 19


@pytest.mark.asyncio
async def test_headless_restart_loads_db_bars_before_api(monkeypatch, tmp_path):
    """A restarted app mounts from stored bars while the first API cycle is pending."""
    monkeypatch.setattr(screens_module, "_startup_refresh_delay", lambda: 0.0)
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
        self.notifications_enabled = True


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
async def test_alert_toast_suppressed_when_notifications_disabled():
    service = _AlertFakeService()
    service.notifications_enabled = False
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
        assert _alert_notices(notices) == []

        service.notifications_enabled = True
        service.last_alert_cycle_id = 2
        screen._populate_assets()
        assert len(_alert_notices(notices)) == 1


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
                assert len(screen._cards) == 19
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
    monkeypatch.setattr(screens_module, "_startup_refresh_delay", lambda: 0.0)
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
    service = DashboardService(
        watchlist=watchlist, notifier=notifier, notifications_enabled=True
    )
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
        assert notifier_calls == [("Painel: 1 alerta(s)", "BTC: +10.00% em 24h")]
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


def _detail_bars(base: float, count: int = 60):
    return [
        Bar(
            ts=index * 3600,
            close=base + index,
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=True,
        )
        for index in range(count)
    ]


class _DetailFakeService(_FakeService):
    def __init__(self):
        super().__init__()
        self.watchlist = Watchlist(
            crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
            stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),),
            alerts=AlertRules(),
            source="file",
        )
        self.quotes = {
            "bitcoin": self._quote("BTC", "Bitcoin", 100.0, "coingecko"),
            "NVDA": self._quote("NVDA", "NVIDIA", 200.0, "yfinance"),
        }
        self.bars = {
            "bitcoin": _detail_bars(100.0),
            "NVDA": _detail_bars(200.0),
        }

    @staticmethod
    def _quote(symbol, name, price, source):
        return Quote(
            symbol=symbol,
            name=name,
            price=price,
            change_24h=5.0,
            change_percent_24h=2.5,
            updated_at=datetime(2026, 12, 24, 14, 23, 5, tzinfo=timezone.utc),
            source=source,
            volume=1_200_000_000.0,
            day_high=price + 5.0,
            day_low=price - 5.0,
        )

    async def refresh_all(self):
        await super().refresh_all()
        for quote in self.quotes.values():
            quote.price += 1.0
            quote.day_high = quote.price + 5.0
            quote.day_low = quote.price - 5.0

    def all_quotes(self):
        return dict(self.quotes)

    def get_price_history(self, key, n=None):
        closes = [bar.close for bar in self.bars.get(key, [])]
        return closes[-n:] if n is not None else closes

    def get_detail_data(self, key, bars=None):
        spec = next(
            (spec for spec in self.watchlist.all_specs() if spec.key == key),
            None,
        )
        limit = max(1, int(bars)) if bars else 60
        selected = list(self.bars.get(key, []))[-limit:]
        return DetailData(
            spec=spec,
            quote=self.quotes.get(key),
            bars=selected,
            indicators=compute_indicators(selected),
            period=limit,
        )


@pytest.mark.asyncio
async def test_headless_full_screen_detail_updates_and_resizes():
    service = _DetailFakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        detail = screen.query_one("#asset-detail", Vertical)
        body = screen.query_one("#detail-body", Static)
        back = screen.query_one("#detail-back", Static)
        footer = screen.query_one(Footer)
        assert not screen.has_class("detail-open")
        assert detail.size.height == 0
        assert body.size.height == 0
        assert footer.size.height == 1
        assert screen.selected_key == "bitcoin"

        screen.action_toggle_detail()
        await pilot.pause()
        assert screen.has_class("detail-open")
        assert detail.size.height == 40
        assert body.size.height == 39
        assert footer.size.height == 0
        assert "Voltar [Esc]" in back.renderable.plain
        text = body.renderable.plain
        assert len(text.splitlines()) <= 39
        assert all(len(line) <= 118 for line in text.splitlines())
        btc_price = service.quotes["bitcoin"].price
        assert f"${btc_price:,.2f}" in text
        assert "RELATÓRIO DO ATIVO" in text and "GRÁFICO" in text
        assert "Vol. 24h" in text and "Máx/Mín 24h" in text

        screen.action_select_next()
        await pilot.pause()
        assert screen.selected_key == "NVDA"
        text = body.renderable.plain
        assert "NVDA" in text and "NVIDIA" in text and "Yahoo" in text
        assert "Vol. dia" in text and "Máx/Mín dia" in text

        old_price = service.quotes["NVDA"].price
        await screen.action_refresh()
        await pilot.pause()
        new_price = service.quotes["NVDA"].price
        assert new_price == old_price + 1.0
        assert f"${new_price:,.2f}" in body.renderable.plain

        await pilot.resize_terminal(80, 24)
        await pilot.pause()
        assert screen.has_class("detail-open")
        assert body.size.height == 23
        text = body.renderable.plain
        assert len(text.splitlines()) <= 23
        assert all(len(line) <= 78 for line in text.splitlines())
        assert "GRÁFICO" in text and "Vol. dia" in text

        screen.action_close_detail()
        await pilot.pause()
        assert not screen.has_class("detail-open")
        assert detail.size.height == 0
        assert footer.size.height == 1


@pytest.mark.asyncio
async def test_headless_detail_period_cycles_60_120_240():
    """Pressing t cycles the detail chart through 60, 120 and 240 bars."""
    service = _DetailFakeService()
    service.bars["bitcoin"] = _detail_bars(100.0, 240)
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        screen.action_toggle_detail()
        await pilot.pause()
        body = screen.query_one("#detail-body", Static)
        assert screen._detail_period == 60
        assert "GRÁFICO · 60 barras" in body.renderable.plain

        screen.action_cycle_detail_period()
        await pilot.pause()
        assert screen._detail_period == 120
        assert "GRÁFICO · 120 barras" in body.renderable.plain

        screen.action_cycle_detail_period()
        await pilot.pause()
        assert screen._detail_period == 240
        text = body.renderable.plain
        assert "GRÁFICO · 240 barras" in text
        assert "Mín/Máx 240b" in text
        assert len(text.splitlines()) <= 39
        assert all(len(line) <= 118 for line in text.splitlines())

        screen.action_cycle_detail_period()
        await pilot.pause()
        assert screen._detail_period == 60
        assert "GRÁFICO · 60 barras" in body.renderable.plain


def test_main_binds_period_cycle_key():
    assert any(
        getattr(binding, "key", None) == "t"
        and getattr(binding, "action", None) == "cycle_detail_period"
        for binding in main_module.DashboardApp.BINDINGS
    )


@pytest.mark.asyncio
async def test_single_click_on_row_or_card_opens_and_back_closes():
    service = _DetailFakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.click(screen._cards["NVDA"])
        await pilot.pause()
        assert screen.selected_key == "NVDA"
        assert screen.has_class("detail-open")
        body = screen.query_one("#detail-body", Static)
        assert "NVDA" in body.renderable.plain

        await pilot.click("#detail-back")
        await pilot.pause()
        assert not screen.has_class("detail-open")
        assert screen.selected_key == "NVDA"

        await screen.action_toggle_layout()
        await pilot.pause()
        await pilot.click(screen._cards["bitcoin"])
        await pilot.pause()
        assert screen.selected_key == "bitcoin"
        assert screen.has_class("detail-open")
        assert "BTC" in body.renderable.plain
        await pilot.click("#detail-back")
        await pilot.pause()
        assert not screen.has_class("detail-open")


@pytest.mark.asyncio
async def test_headless_psi20_section_renders_below_us_stocks():
    """Built-in defaults show a separate PSI-20 section with the 5 Lisbon stocks."""
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        title = screen.query_one("#psi20-title", Static)
        assert "PSI-20 · LISBOA" in title.renderable.plain
        assert "5 ativos" in title.renderable.plain
        psi20_keys = ["CTT.LS", "GALP.LS", "PHR.LS", "RENE.LS", "EDP.LS"]
        assert [spec.key for spec in default_watchlist().psi20] == psi20_keys
        for key in psi20_keys:
            assert key in screen._cards
        assert screen._cards["CTT.LS"].spec.ticker == "CTT"
        assert screen._cards["GALP.LS"].spec.name == "Galp"


@pytest.mark.asyncio
async def test_headless_selection_navigation_in_all_layouts():
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)
    keys = [spec.key for spec in default_watchlist().all_specs()]

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert screen.selected_key == keys[0]
        assert screen._cards[keys[0]].has_class("selected")
        assert not screen._cards[keys[1]].has_class("selected")

        screen.action_select_next()
        assert screen.selected_key == keys[1]
        assert screen._cards[keys[1]].has_class("selected")
        assert not screen._cards[keys[0]].has_class("selected")

        screen.action_select_previous()
        assert screen.selected_key == keys[0]
        screen.action_select_previous()
        assert screen.selected_key == keys[0]

        for _ in range(20):
            screen.action_select_next()
        assert screen.selected_key == keys[-1]
        assert screen._cards[keys[-1]].has_class("selected")

        screen.action_select_previous()
        for layout in ("compact", "comfortable", "professional"):
            await screen.action_toggle_layout()
            await pilot.pause()
            assert screen._layout == layout
            assert len(screen._cards) == len(keys)
            current = screen.selected_key
            assert screen._cards[current].has_class("selected")
            index = keys.index(current)
            screen.action_select_previous()
            assert screen.selected_key == keys[index - 1]
            assert screen._cards[screen.selected_key].has_class("selected")
            assert sum(
                1
                for card in screen._cards.values()
                if card.has_class("selected")
            ) == 1


@pytest.mark.asyncio
async def test_selected_scrolls_into_view_on_navigation():
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 12)) as pilot:
        await pilot.pause()
        board = screen.query_one("#board")
        assert board.scroll_y == 0
        for _ in range(12):
            screen.action_select_next()
        await pilot.pause()
        assert screen.selected_key == "GOOGL"
        assert screen._cards["GOOGL"].has_class("selected")
        assert board.scroll_y > 0


@pytest.mark.asyncio
async def test_full_screen_detail_hides_dashboard_and_restores_selection_at_80x24():
    service = _FakeService()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        for _ in range(6):
            screen.action_select_next()
        screen.action_toggle_detail()
        await pilot.pause()
        assert screen.selected_key == "NVDA"
        assert screen.has_class("detail-open")
        assert screen.query_one("#board").size.height == 0
        screen.action_close_detail()
        await pilot.pause()
        assert not screen.has_class("detail-open")
        board = screen.query_one("#board")
        assert board.size.height > 0
        card = screen._cards[screen.selected_key]
        assert card.region.y >= board.region.y
        assert card.region.bottom <= board.region.bottom


@pytest.mark.asyncio
async def test_alert_and_selection_classes_survive_detail_view():
    service = _DetailFakeService()
    service.alerted_assets = frozenset({"bitcoin"})
    service.last_cycle_alerts = [
        Alert("bitcoin", "percent_change_abs", "BTC: +10.00% em 24h", 100)
    ]
    service.last_alert_cycle_id = 1
    screen = DashboardScreen(service=service)
    screen.notify = lambda message, **kwargs: None
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        for layout in ("professional", "compact", "comfortable"):
            assert screen._layout == layout
            screen.action_toggle_detail()
            await pilot.pause()
            assert screen.has_class("detail-open")
            assert screen._cards["bitcoin"].has_class("alert")
            assert screen._cards["bitcoin"].has_class("selected")
            assert not screen._cards["NVDA"].has_class("alert")
            assert not screen._cards["NVDA"].has_class("selected")
            screen.action_close_detail()
            await pilot.pause()
            assert not screen.has_class("detail-open")
            await screen.action_toggle_layout()
            await pilot.pause()


@pytest.mark.asyncio
async def test_dashboard_app_keys_move_selection_and_toggle_detail(monkeypatch):
    app = main_module.DashboardApp()

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(app._service, "start", noop)
    monkeypatch.setattr(app._service, "stop", noop)
    monkeypatch.setattr(app._service, "refresh_all", noop)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, DashboardScreen)
        footer = screen.query_one(Footer)
        assert footer.size.height == 1
        assert footer.size.width <= 80
        footer_keys = list(footer.query(FooterKey))
        history_key = next(key for key in footer_keys if key.key == "h")
        palette_key = next(
            key for key in footer_keys if "-command-palette" in key.classes
        )
        assert history_key.region.right <= palette_key.region.x
        assert "Histórico" in history_key.render().plain
        detail = screen.query_one("#asset-detail", Vertical)
        body = screen.query_one("#detail-body", Static)
        assert not screen.has_class("detail-open")
        assert screen.selected_key == "bitcoin"

        await pilot.press("j")
        await pilot.pause()
        assert screen.selected_key == "ethereum"
        await pilot.press("k")
        await pilot.pause()
        assert screen.selected_key == "bitcoin"
        await pilot.press("down")
        await pilot.pause()
        assert screen.selected_key == "ethereum"
        await pilot.press("up")
        await pilot.pause()
        assert screen.selected_key == "bitcoin"

        await pilot.press("enter")
        await pilot.pause()
        assert screen.has_class("detail-open")
        assert "BTC" in body.renderable.plain
        await pilot.press("down")
        await pilot.pause()
        assert screen.selected_key == "ethereum"
        assert "ETH" in body.renderable.plain
        await pilot.press("escape")
        await pilot.pause()
        assert not screen.has_class("detail-open")
        assert detail.size.height == 0
