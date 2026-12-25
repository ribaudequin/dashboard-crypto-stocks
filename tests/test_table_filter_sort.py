"""Tests for table/card filter, search and sort (plan Phase 7)."""

from datetime import datetime, timezone

import pytest
from textual.app import App
from textual.widgets import Input, Static

from dashboard import i18n
from dashboard import main as main_module
from dashboard.analysis import compute_indicators
from dashboard.models import Quote
from dashboard.screens import (
    SORT_PERCENT,
    SORT_SIGNAL,
    SORT_TICKER,
    SORT_WATCHLIST,
    DashboardScreen,
)
from dashboard.series import Bar
from dashboard.service import DetailData
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist, default_watchlist


class _HeadlessApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


def _bars(base: float = 100.0, count: int = 40):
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


def _quote(symbol: str, name: str, change) -> Quote:
    return Quote(
        symbol=symbol,
        name=name,
        price=100.0,
        change_24h=1.0,
        change_percent_24h=change,
        updated_at=datetime(2026, 12, 24, 14, 23, 5, tzinfo=timezone.utc),
        source="coingecko",
    )


def _watchlist() -> Watchlist:
    return Watchlist(
        crypto=(
            AssetSpec("ALPHA", "crypto", "ALP", "Alpha Coin"),
            AssetSpec("MID", "crypto", "MID", "Mid Coin"),
            AssetSpec("ZED", "crypto", "ZED", "Zed Coin"),
            AssetSpec("NONE", "crypto", "NON", "No Data"),
        ),
        stocks=(
            AssetSpec("NVDA", "stock", "NVDA", "NVIDIA Corporation"),
            AssetSpec("AMD", "stock", "AMD", "Advanced Micro Devices"),
        ),
        alerts=AlertRules(),
        source="file",
    )


class _Service:
    def __init__(self, watchlist=None, quotes=None, histories=None):
        self.watchlist = watchlist or _watchlist()
        self.quotes = quotes or {}
        self.histories = histories or {}
        self.bars = _bars()

    async def refresh_all(self):
        pass

    def all_quotes(self):
        return dict(self.quotes)

    def get_price_history(self, key, n=None):
        history = list(self.histories.get(key, []))
        return history[-n:] if n is not None else history

    def is_cycle_in_progress(self):
        return False

    def last_cycle_end(self):
        return None

    def get_detail_data(self, key, bars=None):
        spec = next(
            (spec for spec in self.watchlist.all_specs() if spec.key == key),
            None,
        )
        limit = max(1, int(bars)) if bars else 60
        selected = list(self.bars)[-limit:]
        return DetailData(
            spec=spec,
            quote=self.quotes.get(key),
            bars=selected,
            indicators=compute_indicators(selected),
            period=limit,
        )


def _status_text(screen: DashboardScreen) -> str:
    return screen.query_one("#status-bar", Static).renderable.plain


@pytest.mark.asyncio
async def test_headless_filter_matches_ticker_and_name_case_insensitive() -> None:
    service = _Service()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        assert len(screen._cards) == 6

        await screen.action_open_filter()
        await pilot.pause()
        filter_input = screen.query_one("#filter-input", Input)
        assert filter_input.display
        assert screen.focused is filter_input

        filter_input.value = "aLp"
        await pilot.pause()
        assert set(screen._cards) == {"ALPHA"}
        assert screen.selected_key == "ALPHA"
        assert not screen.query_one("#stocks-title", Static).display
        assert not screen.query_one("#empty-state", Static).display
        assert "filtro: aLp" in _status_text(screen)

        filter_input.value = "nViDiA"
        await pilot.pause()
        assert set(screen._cards) == {"NVDA"}
        assert screen.selected_key == "NVDA"
        assert not screen.query_one("#crypto-title", Static).display
        assert "1 ativo" in screen.query_one("#stocks-title", Static).renderable.plain
        assert "filtro: nViDiA" in _status_text(screen)

        filter_input.value = "a"
        await pilot.pause()
        assert "NVDA" in screen._cards
        assert screen.selected_key == "NVDA"

        filter_input.value = "zed"
        await pilot.pause()
        assert set(screen._cards) == {"ZED"}

        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._layout == "compact"
        assert screen._filter == "zed"
        assert set(screen._cards) == {"ZED"}

        await pilot.resize_terminal(80, 24)
        await pilot.pause()
        assert screen._filter == "zed"
        assert set(screen._cards) == {"ZED"}

        screen.action_close_detail()
        await pilot.pause()
        assert screen._filter == ""
        assert filter_input.value == ""
        assert not filter_input.display
        assert not filter_input.can_focus
        assert len(screen._cards) == 6
        assert "filtro:" not in _status_text(screen)


@pytest.mark.asyncio
async def test_headless_filter_empty_result_state_and_escape_clear() -> None:
    service = _Service()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        await screen.action_open_filter()
        await pilot.pause()
        filter_input = screen.query_one("#filter-input", Input)
        filter_input.value = "zzzz"
        await pilot.pause()

        empty = screen.query_one("#empty-state", Static)
        assert screen._cards == {}
        assert screen.selected_key is None
        assert empty.display
        assert "zzzz" in empty.renderable.plain
        assert "Sem resultados" in empty.renderable.plain
        assert not screen.query_one("#crypto-title", Static).display
        assert not screen.query_one("#stocks-title", Static).display
        assert "filtro: zzzz" in _status_text(screen)

        screen.action_close_detail()
        await pilot.pause()
        assert not empty.display
        assert len(screen._cards) == 6
        assert screen.selected_key == "ALPHA"
        assert "filtro:" not in _status_text(screen)


@pytest.mark.asyncio
async def test_headless_sort_cycle_missing_last_and_selection_detail_follow() -> None:
    histories = {
        "ZED": [100.0 + index for index in range(30)],
        "MID": [100.0] * 30,
        "ALPHA": [130.0 - index for index in range(30)],
    }
    quotes = {
        "ALPHA": _quote("ALP", "Alpha Coin", -2.0),
        "ZED": _quote("ZED", "Zed Coin", 5.0),
        "MID": _quote("MID", "Mid Coin", None),
    }
    watchlist = Watchlist(
        crypto=_watchlist().crypto,
        stocks=(),
        alerts=AlertRules(),
        source="file",
    )
    service = _Service(watchlist=watchlist, quotes=quotes, histories=histories)
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert screen.selected_key == "ALPHA"
        screen.action_toggle_detail()
        await pilot.pause()
        body = screen.query_one("#detail-body", Static)
        assert "Alpha Coin" in body.renderable.plain

        await screen.action_cycle_sort()
        await pilot.pause()
        assert screen._sort == SORT_PERCENT
        assert list(screen._cards) == ["ZED", "ALPHA", "MID", "NONE"]
        assert screen.selected_key == "ALPHA"
        assert "Alpha Coin" in body.renderable.plain
        assert "ordem: variação 24h" in _status_text(screen)

        await screen.action_cycle_sort()
        await pilot.pause()
        assert screen._sort == SORT_SIGNAL
        ordered = list(screen._cards)
        assert ordered[0] == "ZED"
        assert ordered[-1] == "NONE"
        assert ordered.index("MID") < ordered.index("ALPHA")
        assert screen.selected_key == "ALPHA"
        assert "Alpha Coin" in body.renderable.plain
        assert "ordem: sinal" in _status_text(screen)

        await screen.action_cycle_sort()
        await pilot.pause()
        assert screen._sort == SORT_TICKER
        assert list(screen._cards) == ["ALPHA", "MID", "NONE", "ZED"]
        assert screen.selected_key == "ALPHA"
        assert "Alpha Coin" in body.renderable.plain
        assert "ordem: ticker" in _status_text(screen)

        await screen.action_cycle_sort()
        await pilot.pause()
        assert screen._sort == SORT_WATCHLIST
        assert list(screen._cards) == ["ALPHA", "MID", "ZED", "NONE"]
        assert screen.selected_key == "ALPHA"
        assert "Alpha Coin" in body.renderable.plain
        assert "ordem:" not in _status_text(screen)

        screen.action_close_detail()
        await pilot.pause()
        assert screen._cards["ALPHA"].has_class("selected")


@pytest.mark.asyncio
async def test_headless_19_assets_filter_sort_at_80x24() -> None:
    service = _Service(watchlist=default_watchlist())
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert len(screen._cards) == 19

        await screen.action_cycle_sort()
        await pilot.pause()
        assert screen._sort == SORT_PERCENT
        assert len(screen._cards) == 19
        row = next(iter(screen._cards.values()))
        assert row.size.height == 1
        assert len(row.renderable.plain) == 76

        await screen.action_open_filter()
        await pilot.pause()
        filter_input = screen.query_one("#filter-input", Input)
        filter_input.value = "bit"
        await pilot.pause()
        assert screen._filter == "bit"
        assert set(screen._cards) == {"bitcoin"}
        assert "filtro: bit" in _status_text(screen)

        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._filter == "bit"
        assert set(screen._cards) == {"bitcoin"}

        await pilot.resize_terminal(80, 24)
        await pilot.pause()
        assert screen._filter == "bit"
        assert set(screen._cards) == {"bitcoin"}

        screen.action_close_detail()
        await pilot.pause()
        assert len(screen._cards) == 19
        await screen.action_toggle_layout()
        await screen.action_toggle_layout()
        await pilot.pause()
        assert screen._layout == "professional"
        assert screen._sort == SORT_PERCENT
        assert len(screen._cards) == 19


def test_filter_and_sort_labels_pt_and_en() -> None:
    assert i18n.t("footer_filter") == "Filtrar"
    assert i18n.t("footer_sort") == "Ordenar"
    assert i18n.t("filter_placeholder") == "Filtrar por ticker ou nome…"
    assert i18n.t("filter_empty", query="xyz") == "Sem resultados para «xyz»"
    assert i18n.t("status_filter", query="btc") == "filtro: btc"
    assert i18n.t("sort_watchlist") == "lista"
    assert i18n.t("sort_percent") == "variação 24h"
    assert i18n.t("sort_signal") == "sinal"
    assert i18n.t("sort_ticker") == "ticker"
    assert i18n.t("status_sort", sort="sinal") == "ordem: sinal"

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert i18n.t("footer_filter") == "Filter"
        assert i18n.t("footer_sort") == "Sort"
        assert i18n.t("filter_placeholder") == "Filter by ticker or name…"
        assert i18n.t("filter_empty", query="xyz") == "No results for “xyz”"
        assert i18n.t("status_filter", query="btc") == "filter: btc"
        assert i18n.t("sort_watchlist") == "watchlist"
        assert i18n.t("sort_percent") == "24h change"
        assert i18n.t("sort_signal") == "signal"
        assert i18n.t("sort_ticker") == "ticker"
        assert i18n.t("status_sort", sort="signal") == "sort: signal"
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


@pytest.mark.asyncio
async def test_headless_filter_and_sort_status_switch_to_english() -> None:
    service = _Service()
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        await screen.action_open_filter()
        await pilot.pause()
        filter_input = screen.query_one("#filter-input", Input)
        filter_input.value = "zed"
        await pilot.pause()
        screen.action_close_detail()
        await screen.action_cycle_sort()
        await pilot.pause()

        i18n.set_language(i18n.LANGUAGE_EN)
        await screen.refresh_language()
        await pilot.pause()
        assert filter_input.placeholder == "Filter by ticker or name…"
        assert "sort: 24h change" in _status_text(screen)

        await screen.action_open_filter()
        await pilot.pause()
        filter_input.value = "zed"
        await pilot.pause()
        assert "filter: zed" in _status_text(screen)
        assert "sort: 24h change" in _status_text(screen)


def test_main_binds_filter_and_sort_keys() -> None:
    bindings = {binding.key: binding for binding in main_module.DashboardApp.BINDINGS}
    assert bindings["/"].action == "open_filter"
    assert bindings["/"].show is True
    assert bindings["s"].action == "cycle_sort"
    assert bindings["s"].show is True


@pytest.mark.asyncio
async def test_dashboard_app_keys_open_filter_type_escape_and_sort(monkeypatch) -> None:
    app = main_module.DashboardApp()

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(app._service, "start", noop)
    monkeypatch.setattr(app._service, "stop", noop)
    monkeypatch.setattr(app._service, "refresh_all", noop)

    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        screen = app.screen
        await pilot.press("/")
        await pilot.pause()
        filter_input = screen.query_one("#filter-input", Input)
        assert filter_input.display
        assert screen.focused is filter_input

        await pilot.press("b", "i", "t")
        await pilot.pause()
        assert screen._filter == "bit"
        assert set(screen._cards) == {"bitcoin"}
        assert "filtro: bit" in _status_text(screen)

        await pilot.press("s")
        await pilot.pause()
        assert screen._filter == "bits"
        assert screen._sort == SORT_WATCHLIST
        await pilot.press("backspace")
        await pilot.pause()
        assert screen._filter == "bit"

        await pilot.press("enter")
        await pilot.pause()
        assert not filter_input.display
        assert screen._filter == "bit"
        assert not screen.has_class("detail-open")

        await pilot.press("escape")
        await pilot.pause()
        assert screen._filter == ""
        assert not filter_input.display
        assert len(screen._cards) == 19
        assert "filtro:" not in _status_text(screen)

        await pilot.press("s")
        await pilot.pause()
        assert screen._sort == SORT_PERCENT
        assert "ordem: variação 24h" in _status_text(screen)
