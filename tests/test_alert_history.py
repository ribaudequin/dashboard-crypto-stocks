"""Tests for the alert history view (plan v3, Phase 9)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from textual.app import App
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Static

from dashboard import i18n
from dashboard.alerts import KIND_PERCENT_CHANGE, Alert
from dashboard.alert_history import (
    build_alert_history_lines,
    build_alert_history_screen,
    format_alert_timestamp,
)
from dashboard.config import ALERT_HISTORY_LIMIT
from dashboard.screens import DashboardScreen
from dashboard.service import DashboardService
from dashboard.storage import HistoryStore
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


def _alert(asset="bitcoin", message="BTC subiu", ts=1000):
    return Alert(asset, KIND_PERCENT_CHANGE, message, ts)


def _local_now():
    return datetime.now().astimezone().replace(hour=15, minute=0, second=0, microsecond=0)


def _ts(moment):
    return int(moment.timestamp())


# --- service passthrough -------------------------------------------------


@pytest.mark.asyncio
async def test_service_recent_alerts_newest_first_limit_and_disabled(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    svc = DashboardService(watchlist=_watchlist())
    executor = ThreadPoolExecutor(max_workers=1)
    svc._history_store = store
    svc._history_executor = executor
    try:
        assert svc.history_available is True
        assert await svc.recent_alerts() == []

        for index in range(55):
            store.upsert_alert_event(
                _alert("bitcoin", f"msg {index:02d}", 1000 + index)
            )
        alerts = await svc.recent_alerts()
        assert len(alerts) == 50
        assert [item.message for item in alerts[:3]] == ["msg 54", "msg 53", "msg 52"]
        assert alerts[-1].message == "msg 05"

        limited = await svc.recent_alerts(limit=3)
        assert [item.message for item in limited] == ["msg 54", "msg 53", "msg 52"]
        assert await svc.recent_alerts(limit=0) == []

        count_before = len(store.recent_alerts(limit=1000))
        await svc.recent_alerts()
        assert len(store.recent_alerts(limit=1000)) == count_before

        svc._history_store = None
        assert svc.history_available is False
        assert await svc.recent_alerts() == []
    finally:
        svc._history_store = None
        executor.shutdown(wait=True)
        store.close()


# --- renderer ------------------------------------------------------------


def test_format_alert_timestamp_today_older_and_invalid():
    now = _local_now()
    today = now.replace(hour=10, minute=0, second=0)
    older = (now - timedelta(days=1)).replace(hour=9, minute=30, second=0)
    assert format_alert_timestamp(_ts(today), now=now) == "10:00:00"
    assert (
        format_alert_timestamp(_ts(older), now=now)
        == older.strftime("%d/%m") + " 09:30"
    )
    assert format_alert_timestamp("bad", now=now) == "—"
    assert format_alert_timestamp(None, now=now) == "—"


def test_history_lists_newest_first_with_times_and_asset_fallback_pt():
    now = _local_now()
    today = now.replace(hour=10, minute=0, second=0)
    older = (now - timedelta(days=1)).replace(hour=9, minute=30, second=0)
    alerts = [
        _alert("bitcoin", "BTC subiu 5%", _ts(today)),
        _alert("gone", "Removed asset alert", _ts(older)),
    ]
    text = build_alert_history_screen(alerts, _watchlist(), 80, 20, now=now)
    plain = text.plain
    lines = plain.splitlines()
    assert all(len(line) <= 80 for line in lines)
    assert "HISTÓRICO DE ALERTAS" in plain
    assert "10:00:00" in plain
    assert "BTC Bitcoin" in plain
    assert "BTC subiu 5%" in plain
    assert older.strftime("%d/%m") + " 09:30" in plain
    assert "GONE" in plain and "Removed asset alert" in plain
    assert plain.index("BTC subiu 5%") < plain.index("Removed asset alert")


def test_history_empty_and_unavailable_states_pt_and_en():
    now = _local_now()
    empty_pt = build_alert_history_screen([], _watchlist(), 80, 20, now=now).plain
    assert "Sem alertas registados" in empty_pt
    assert "HISTÓRICO DE ALERTAS" in empty_pt

    unavailable_pt = build_alert_history_screen(
        [], _watchlist(), 80, 20, now=now, available=False
    ).plain
    assert "Histórico indisponível" in unavailable_pt
    assert "Sem alertas registados" not in unavailable_pt

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        empty_en = build_alert_history_screen([], _watchlist(), 80, 20, now=now).plain
        unavailable_en = build_alert_history_screen(
            [], _watchlist(), 80, 20, now=now, available=False
        ).plain
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)

    assert "ALERT HISTORY" in empty_en
    assert "No alerts recorded" in empty_en
    assert "History unavailable" in unavailable_en
    assert "No alerts recorded" not in unavailable_en


def test_history_wraps_long_messages_at_80_100_and_160():
    now = _local_now()
    message = " ".join(f"palavra{i:02d}" for i in range(35)) + " fim."
    alerts = [_alert("bitcoin", message, _ts(now.replace(hour=10)))]
    for width in (80, 100, 160):
        text = build_alert_history_screen(
            alerts, _watchlist(), width, 40, now=now
        )
        assert all(len(line) <= width for line in text.plain.splitlines())
        normalized = " ".join(text.plain.split())
        assert " ".join(message.split()) in normalized


def test_history_lines_keep_patched_style_on_wrapped_rows():
    now = _local_now()
    alerts = [_alert("bitcoin", "BTC subiu 5%", _ts(now.replace(hour=10)))]
    lines = build_alert_history_lines(alerts, _watchlist(), 80, now=now)
    row = next(line for line in lines if "BTC subiu 5%" in line.plain)
    styles = [str(span.style) for span in row.spans]
    assert "bold #22d3ee" in styles
    assert "#e2e8f0" in styles


# --- screen integration --------------------------------------------------


class _HeadlessApp(App):
    BINDINGS = [
        Binding("h", "toggle_alert_history", "History"),
        Binding("escape", "close_detail", "Close"),
    ]

    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)

    async def action_toggle_alert_history(self):
        await self.screen.action_toggle_alert_history()

    def action_close_detail(self):
        self.screen.action_close_detail()


class _DummyScreen(Screen):
    pass


class _FakeService:
    def __init__(self, alerts=None, *, available=True):
        self.watchlist = _watchlist()
        self.alerted_assets = frozenset()
        self.recent_alert_assets = frozenset()
        self.last_cycle_alerts = []
        self.last_alert_cycle_id = 0
        self.history_available = available
        self.alerts = list(alerts or [])
        self.recent_calls = []

    async def refresh_all(self):
        pass

    async def recent_alerts(self, limit=ALERT_HISTORY_LIMIT):
        self.recent_calls.append(limit)
        return list(self.alerts[:limit])

    def all_quotes(self):
        return {}

    def get_price_history(self, key, n=None):
        return []

    def is_cycle_in_progress(self):
        return False

    def last_cycle_end(self):
        return None


@pytest.mark.asyncio
async def test_screen_opens_history_with_h_and_closes_with_h_or_escape():
    now = _local_now()
    alerts = [_alert("bitcoin", "BTC subiu 5%", _ts(now.replace(hour=10)))]
    service = _FakeService(alerts)
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("h")
        await pilot.pause()
        assert screen.has_class("history-open")
        assert not screen.has_class("detail-open")
        assert service.recent_calls == [ALERT_HISTORY_LIMIT]
        body = screen.query_one("#history-body", Static)
        text = body.renderable.plain
        assert "HISTÓRICO DE ALERTAS" in text
        assert "BTC Bitcoin" in text
        assert "BTC subiu 5%" in text
        assert screen.query_one("#history-back", Static).renderable.plain.startswith(
            "← Voltar [Esc]"
        )

        await pilot.press("h")
        await pilot.pause()
        assert not screen.has_class("history-open")

        await pilot.press("h")
        await pilot.pause()
        assert screen.has_class("history-open")
        await pilot.press("escape")
        await pilot.pause()
        assert not screen.has_class("history-open")
        assert not screen.has_class("detail-open")


@pytest.mark.asyncio
async def test_screen_history_caps_at_50_and_scrolls_without_changing_selection():
    alerts = [
        _alert("bitcoin", f"alert {index:02d}", 1000 + index)
        for index in range(59, -1, -1)
    ]
    service = _FakeService(alerts)
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)
    selected_before = None

    async with app.run_test(size=(80, 12)) as pilot:
        await pilot.pause()
        selected_before = screen.selected_key
        await screen.action_toggle_alert_history()
        await pilot.pause()
        assert len(screen._history_alerts) == 50
        body = screen.query_one("#history-body", Static)
        plain = body.renderable.plain
        assert all(len(line) <= 78 for line in plain.splitlines())
        assert "alert 59" in plain
        assert "alert 00" not in plain

        screen.action_select_next()
        await pilot.pause()
        assert screen._history_scroll == 1
        assert screen.selected_key == selected_before
        assert len(service.recent_calls) == 1

        screen.action_select_previous()
        await pilot.pause()
        assert screen._history_scroll == 0
        assert screen.selected_key == selected_before


@pytest.mark.asyncio
async def test_screen_history_ignored_in_detail_filter_and_modal_contexts():
    service = _FakeService([_alert()])
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        screen.action_toggle_detail()
        await pilot.pause()
        await screen.action_toggle_alert_history()
        await pilot.pause()
        assert not screen.has_class("history-open")
        assert screen.has_class("detail-open")
        screen.action_close_detail()
        await pilot.pause()

        await screen.action_open_filter()
        await pilot.pause()
        await screen.action_toggle_alert_history()
        await pilot.pause()
        assert not screen.has_class("history-open")
        screen.action_close_detail()
        await pilot.pause()

        await screen.action_toggle_alert_history()
        await pilot.pause()
        assert screen.has_class("history-open")
        # Another screen on top (modal editor) blocks the toggle.
        dummy = _DummyScreen()
        await app.push_screen(dummy)
        await pilot.pause()
        await screen.action_toggle_alert_history()
        await pilot.pause()
        assert screen.has_class("history-open")
        assert service.recent_calls == [ALERT_HISTORY_LIMIT]


@pytest.mark.asyncio
async def test_screen_history_empty_and_unavailable_notes():
    empty_service = _FakeService([])
    empty_screen = DashboardScreen(service=empty_service)
    app = _HeadlessApp(empty_screen)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        await empty_screen.action_toggle_alert_history()
        await pilot.pause()
        text = empty_screen.query_one("#history-body", Static).renderable.plain
        assert "Sem alertas registados" in text

    unavailable_service = _FakeService([_alert()], available=False)
    unavailable_screen = DashboardScreen(service=unavailable_service)
    app = _HeadlessApp(unavailable_screen)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        await unavailable_screen.action_toggle_alert_history()
        await pilot.pause()
        text = unavailable_screen.query_one("#history-body", Static).renderable.plain
        assert "Histórico indisponível" in text
        assert unavailable_service.recent_calls == []
