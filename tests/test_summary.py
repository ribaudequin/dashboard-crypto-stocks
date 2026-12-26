"""Tests for the top market summary bar."""

from datetime import datetime, timezone

import pytest
from textual.app import App
from textual.widgets import Static

from dashboard import i18n
from dashboard.models import Quote
from dashboard.screens import DashboardScreen
from dashboard.widgets import build_summary_bar, summarize_market
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist


class _HeadlessApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


def _specs():
    return (
        AssetSpec("ALPHA", "crypto", "ALP", "Alpha Coin"),
        AssetSpec("MID", "crypto", "MID", "Mid Coin"),
        AssetSpec("ZED", "crypto", "ZED", "Zed Coin"),
    )


def _watchlist():
    return Watchlist(
        crypto=_specs(),
        stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA Corporation"),),
        alerts=AlertRules(),
        source="file",
    )


def _quote(percent, *, cached=False) -> Quote:
    return Quote(
        symbol="ALP",
        name="Alpha Coin",
        price=100.0,
        change_24h=1.0,
        change_percent_24h=percent,
        updated_at=datetime(2026, 12, 24, 14, 23, 5, tzinfo=timezone.utc),
        source="coingecko",
        cached=cached,
    )


def _service(quotes):
    class _Service:
        def __init__(self):
            self.watchlist = _watchlist()
            self.quotes = quotes

        async def refresh_all(self):
            pass

        def all_quotes(self):
            return dict(self.quotes)

        def get_price_history(self, key, n=None):
            return []

        def is_cycle_in_progress(self):
            return False

        def last_cycle_end(self):
            return None

        def get_detail_data(self, key, bars=None):
            return None

    return _Service()


def test_summarize_counts_average_best_worst():
    quotes = {
        "ALPHA": _quote(2.5),
        "MID": _quote(-1.0),
        "ZED": _quote(0.0),
    }
    summary = summarize_market(_specs(), quotes)
    assert summary.counted == 3
    assert (summary.up, summary.down, summary.flat) == (1, 1, 1)
    assert summary.average_percent == pytest.approx(0.5)
    assert summary.best == ("ALP", 2.5)
    assert summary.worst == ("MID", -1.0)


def test_summarize_skips_missing_and_invalid_percentages():
    quotes = {
        "ALPHA": _quote(float("nan")),
        "MID": _quote(True),  # bool is not a valid change
        "ZED": _quote(float("inf")),
    }
    assert summarize_market(_specs(), quotes).counted == 0
    quotes = {"ZED": _quote(-2.0)}
    summary = summarize_market(_specs(), quotes)
    assert summary.counted == 1
    assert (summary.up, summary.down, summary.flat) == (0, 1, 0)
    assert summary.average_percent == pytest.approx(-2.0)
    assert summary.best == ("ZED", -2.0)
    assert summary.worst == ("ZED", -2.0)
    assert summarize_market(_specs(), {}).counted == 0
    assert summarize_market(_specs(), None).counted == 0


def test_summarize_includes_cached_quotes_and_keeps_tie_order():
    quotes = {
        "ALPHA": _quote(1.5, cached=True),
        "MID": _quote(1.5),
        "ZED": _quote(None),
    }
    summary = summarize_market(_specs(), quotes)
    assert summary.counted == 2
    assert summary.up == 2
    assert summary.best == ("ALP", 1.5)
    assert summary.worst == ("ALP", 1.5)


def test_summary_bar_shows_only_best_when_best_equals_worst():
    single = summarize_market(_specs(), {"ALPHA": _quote(2.5)})
    single_bar = build_summary_bar(single, 200).plain
    assert "▲ 1 em alta" in single_bar
    assert "Melhor ALP +2.50%" in single_bar
    assert "Pior" not in single_bar

    quotes = {
        "ALPHA": _quote(1.5),
        "MID": _quote(1.5),
        "ZED": _quote(1.5),
    }
    tied = summarize_market(_specs(), quotes)
    tied_bar = build_summary_bar(tied, 200).plain
    assert "Melhor ALP +1.50%" in tied_bar
    assert "Pior" not in tied_bar

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        english = build_summary_bar(single, 200).plain
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    assert "Best ALP +2.50%" in english
    assert "Worst" not in english


def test_summary_bar_pt_and_en_text():
    quotes = {"ALPHA": _quote(2.5), "MID": _quote(-1.0), "ZED": _quote(0.0)}
    summary = summarize_market(_specs(), quotes)
    bar = build_summary_bar(summary, 200)
    plain = bar.plain
    assert "▲ 1 em alta" in plain
    assert "▼ 1 em baixa" in plain
    assert "■ 1 estável" in plain
    assert "Média 24h +0.50%" in plain
    assert "Melhor ALP +2.50%" in plain
    assert "Pior MID -1.00%" in plain
    assert "▲ 1 em alta · ▼ 1 em baixa · ■ 1 estável" in plain

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        english = build_summary_bar(summary, 200).plain
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    assert "▲ 1 up" in english
    assert "▼ 1 down" in english
    assert "■ 1 flat" in english
    assert "24h avg +0.50%" in english
    assert "Best ALP +2.50%" in english
    assert "Worst MID -1.00%" in english


def test_summary_bar_empty_state():
    summary = summarize_market(_specs(), {})
    bar = build_summary_bar(summary, 78)
    assert bar.plain == "Resumo de mercado: à espera de dados"

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        english = build_summary_bar(summary, 78).plain
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    assert english == "Market summary: waiting for data"


def test_summary_bar_drops_detail_when_narrow():
    quotes = {"ALPHA": _quote(2.5), "MID": _quote(-1.0), "ZED": _quote(0.0)}
    summary = summarize_market(_specs(), quotes)

    wide = build_summary_bar(summary, 78)
    assert wide.cell_len <= 78
    assert "▲ 1 em alta" in wide.plain
    assert "Média 24h +0.50%" in wide.plain

    medium = build_summary_bar(summary, 60)
    assert medium.cell_len <= 60
    assert "▲ 1 em alta" in medium.plain
    assert "Melhor" not in medium.plain

    narrow = build_summary_bar(summary, 20)
    assert narrow.cell_len <= 20


def _bar_text(screen: DashboardScreen) -> str:
    return screen.query_one("#summary-bar", Static).renderable.plain


@pytest.mark.asyncio
async def test_summary_bar_updates_and_fits_all_layouts():
    service = _service({"ALPHA": _quote(2.5), "MID": _quote(-1.0)})
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        for width in (80, 120, 160):
            await pilot.resize_terminal(width, 40)
            await pilot.pause()
            for _ in range(3):
                bar = screen.query_one("#summary-bar", Static)
                assert bar.size.height == 1
                assert bar.renderable.cell_len <= width - 2
                await screen.action_toggle_layout()
                await pilot.pause()
        assert "▲ 1 em alta" in _bar_text(screen)
        assert "▼ 1 em baixa" in _bar_text(screen)
        assert "Melhor ALP +2.50%" in _bar_text(screen)

        service.quotes["ZED"] = _quote(4.0)
        screen._populate_assets()
        assert "▲ 2 em alta" in _bar_text(screen)
        assert "Melhor ZED +4.00%" in _bar_text(screen)


@pytest.mark.asyncio
async def test_summary_bar_ignores_filter_and_hides_in_detail_view():
    service = _service({"ALPHA": _quote(2.5), "MID": _quote(-1.0)})
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        screen._filter = "zed"
        screen._populate_assets()
        assert "▲ 1 em alta" in _bar_text(screen)

        screen.action_toggle_detail()
        await pilot.pause()
        assert screen.has_class("detail-open")
        assert screen.query_one("#summary-bar", Static).size.height == 0

        screen.action_close_detail()
        await pilot.pause()
        assert screen.query_one("#summary-bar", Static).size.height == 1
