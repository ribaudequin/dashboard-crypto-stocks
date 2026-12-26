"""Tests for quote health in the status bar (plan v3, Phase 6)."""

from datetime import datetime, timezone

import pytest
from textual.app import App
from textual.widgets import Static

from dashboard import i18n
from dashboard.models import Quote
from dashboard.screens import DashboardScreen
from dashboard.widgets import (
    COLOR_DOWN,
    COLOR_FLAT,
    COLOR_UP,
    QuoteHealth,
    build_quote_health_text,
    summarize_quote_health,
)
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist


def _quote(price=100.0, error=None, cached=False):
    return Quote(
        symbol="BTC",
        name="Bitcoin",
        price=price,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=datetime(2026, 12, 26, 14, 23, 5, tzinfo=timezone.utc),
        source="coingecko",
        error=error,
        cached=cached,
    )


def _live():
    return _quote()


def _cached():
    return _quote(cached=True)


def _stale():
    return _quote(error="timeout")


def _offline():
    return _quote(price=None, error="timeout")


def test_summarize_quote_health_groups_statuses():
    assert summarize_quote_health({}) == QuoteHealth(0, 0, 0)
    assert summarize_quote_health(None) == QuoteHealth(0, 0, 0)
    health = summarize_quote_health(
        {
            "a": _live(),
            "b": _live(),
            "c": _cached(),
            "d": _stale(),
            "e": _offline(),
            "f": None,
            "g": _quote(price=None),
        }
    )
    assert health == QuoteHealth(live=2, cached=1, failed=2)
    assert health.total == 5


def test_health_text_pt_and_en_with_styles():
    line = build_quote_health_text(QuoteHealth(16, 1, 1))
    assert line is not None
    assert line.plain == "dados: 16 direto · 1 cache · 1 falha"
    styles = " ".join(str(span.style) for span in line.spans)
    assert COLOR_UP in styles and COLOR_FLAT in styles and COLOR_DOWN in styles

    assert build_quote_health_text(QuoteHealth(0, 0, 1)).plain == (
        "dados: 1 falha"
    )
    assert build_quote_health_text(QuoteHealth(0, 0, 2)).plain == (
        "dados: 2 falhas"
    )
    assert build_quote_health_text(QuoteHealth(18, 0, 0)).plain == (
        "dados: 18 direto"
    )
    assert build_quote_health_text(QuoteHealth(0, 0, 0)) is None

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        english = build_quote_health_text(QuoteHealth(16, 1, 1))
        assert english.plain == "data: 16 live · 1 cached · 1 failed"
        assert build_quote_health_text(QuoteHealth(0, 0, 1)).plain == (
            "data: 1 failed"
        )
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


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


class _HeadlessApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


class _Service:
    def __init__(self, quotes=None):
        self.watchlist = _watchlist()
        self.quotes = quotes or {}
        self.in_progress = False
        self.last = None

    async def refresh_all(self):
        pass

    def all_quotes(self):
        return dict(self.quotes)

    def get_price_history(self, key, n=None):
        return []

    def is_cycle_in_progress(self):
        return self.in_progress

    def last_cycle_end(self):
        return self.last


def _status_text(screen) -> str:
    return screen.query_one("#status-bar", Static).renderable.plain


@pytest.mark.asyncio
async def test_status_bar_shows_health_and_updates():
    service = _Service({"bitcoin": _live(), "ethereum": _cached()})
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = _status_text(screen)
        assert "dados: 1 direto · 1 cache" in text

        service.quotes["ethereum"] = _offline()
        screen._update_status()
        text = _status_text(screen)
        assert "dados: 1 direto · 1 falha" in text

        service.quotes = {}
        screen._update_status()
        assert "dados:" not in _status_text(screen)


@pytest.mark.asyncio
async def test_status_bar_health_fits_and_drops_first_when_narrow():
    service = _Service({"bitcoin": _live(), "ethereum": _live()})
    screen = DashboardScreen(service=service)
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert "dados: 2 direto" in _status_text(screen)
        assert len(screen.query_one("#status-bar", Static).renderable.plain) <= 78

        screen._sort = "percent"
        screen._filter = "x"
        screen._update_status()
        text = _status_text(screen)
        assert "dados:" not in text
        assert "ordem: variação 24h" in text
        assert "filtro: x" in text

        await pilot.resize_terminal(160, 40)
        await pilot.pause()
        screen._update_status()
        text = _status_text(screen)
        assert "dados: 2 direto" in text
        assert "ordem: variação 24h" in text
        assert "filtro: x" in text
