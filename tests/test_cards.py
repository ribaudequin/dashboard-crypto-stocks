"""Tests for RSI and EMA gap on dashboard cards (plan v3, Phase 2)."""

from datetime import datetime, timezone

import pytest
from textual.app import App

from dashboard import i18n
from dashboard.models import Quote
from dashboard.screens import DashboardScreen
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist
from dashboard.widgets import AssetCard, build_card_lines, build_card_text


def _quote() -> Quote:
    return Quote(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=datetime(2026, 12, 26, 14, 23, 5, tzinfo=timezone.utc),
        source="test",
    )


_HISTORY = [100.0 + i * 2.0 for i in range(40)]


def test_comfortable_card_shows_rsi_and_gap_with_width():
    lines = build_card_lines(
        "bitcoin", _quote(), _HISTORY, text_width=42
    )
    line3 = lines[3].plain
    assert "RSI 100.0" in line3
    assert "GAP EMA +" in line3
    assert len(line3) <= 42


def test_card_gap_hidden_when_narrow_but_rsi_stays():
    lines = build_card_lines("bitcoin", _quote(), _HISTORY, text_width=22)
    line3 = lines[3].plain
    assert "RSI 100.0" in line3
    assert "GAP" not in line3
    assert len(line3) == 22
    assert line3.endswith("RSI 100.0")
    # Sparkline shortens from 14 to 11 to keep RSI visible at 80 columns.
    assert len(line3.split("  ")[0]) == 11


def test_card_rsi_missing_history_shows_dash_without_gap():
    lines = build_card_lines("bitcoin", _quote(), [], text_width=42)
    line3 = lines[3].plain
    assert "RSI —" in line3
    assert "GAP" not in line3


def test_card_omits_rsi_when_width_is_tiny():
    lines = build_card_lines("bitcoin", _quote(), _HISTORY, text_width=10)
    line3 = lines[3].plain
    assert "RSI" not in line3
    assert len(line3) <= 10 + 14


def test_card_text_default_keeps_previous_output_without_width():
    plain = build_card_text("bitcoin", _quote(), _HISTORY).plain
    assert "RSI" not in plain


def test_compact_card_adds_rsi_only_with_spare_width():
    narrow = build_card_lines(
        "bitcoin", _quote(), _HISTORY, compact=True, text_width=17
    )
    assert "RSI" not in narrow[3].plain

    wide = build_card_lines(
        "bitcoin", _quote(), _HISTORY, compact=True, text_width=35
    )
    assert "RSI 100.0" in wide[3].plain
    assert "GAP" not in wide[3].plain
    assert len(wide[3].plain) <= 35


def test_card_labels_follow_language():
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        lines = build_card_lines("bitcoin", _quote(), _HISTORY, text_width=42)
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    assert "RSI 100.0" in lines[3].plain
    assert "EMA GAP +" in lines[3].plain


class _HeadlessApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


class _Service:
    def __init__(self):
        self.watchlist = Watchlist(
            crypto=(
                AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
                AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
            ),
            stocks=(),
            psi20=(),
            alerts=AlertRules(),
            source="file",
        )
        self.quotes = {"bitcoin": _quote(), "ethereum": _quote()}
        self.history = _HISTORY

    async def refresh_all(self):
        pass

    def all_quotes(self):
        return dict(self.quotes)

    def get_price_history(self, key, n=None):
        values = list(self.history)
        return values[-n:] if n is not None else values

    def is_cycle_in_progress(self):
        return False

    def last_cycle_end(self):
        return None


def _card_lines(card: AssetCard) -> list[str]:
    return card.renderable.plain.splitlines()


@pytest.mark.asyncio
async def test_comfortable_cards_show_rsi_and_gap_across_widths():
    screen = DashboardScreen(service=_Service())
    app = _HeadlessApp(screen)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await screen.action_toggle_layout()  # compact
        await pilot.pause()
        await screen.action_toggle_layout()  # comfortable
        await pilot.pause()
        for width, expect_gap in ((80, False), (120, True), (160, True)):
            await pilot.resize_terminal(width, 40)
            await pilot.pause()
            card = screen._cards["bitcoin"]
            assert isinstance(card, AssetCard)
            lines = _card_lines(card)
            assert len(lines) == 4
            assert "RSI 100.0" in lines[3], (width, lines[3])
            assert ("GAP" in lines[3]) is expect_gap, (width, lines[3])
            inner = card.size.width - 16
            text_part = lines[3]
            # Text after the logo block (10 + 2 cell columns) fits the card.
            assert len(text_part) - 12 <= inner, (width, text_part, inner)
