"""Tests for the 8-bit asset logos and card text composition."""

from datetime import datetime, timezone

from dashboard.logos import ASSET_ACCENTS, LOGO_LINES, LOGO_WIDTH, logo_lines
from dashboard.models import Quote
from dashboard.widgets import build_card_text


def test_every_asset_has_a_logo():
    """Each asset with an accent colour has a pixel-art logo."""
    for key in ASSET_ACCENTS:
        lines = logo_lines(key)
        assert len(lines) == LOGO_LINES
        assert all(len(line.plain) == LOGO_WIDTH for line in lines)
        assert any(ch.strip() for line in lines for ch in line.plain)


def test_logo_key_is_case_insensitive():
    """Upper-case stock symbols resolve to the same logo."""
    assert [l.plain for l in logo_lines("AMD")] == [l.plain for l in logo_lines("amd")]


def test_unknown_asset_gets_fallback_logo():
    """Unknown keys render a placeholder logo with the right size."""
    lines = logo_lines("NOPE")
    assert len(lines) == LOGO_LINES
    assert all(len(line.plain) == LOGO_WIDTH for line in lines)


def test_build_card_text_contains_price_and_change():
    """Card text has four lines with logo, price and signed percentage."""
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=datetime.now(timezone.utc),
        source="test",
    )
    lines = build_card_text("bitcoin", quote, [1.0, 2.0, 3.0]).plain.splitlines()
    assert len(lines) == LOGO_LINES
    assert "BTC" in lines[0]
    assert "$50,000.00" in lines[1]
    assert "+2.00%" in lines[2]


def test_build_card_text_without_quote():
    """Missing quote shows N/D and an em-dash instead of crashing."""
    lines = build_card_text("amd", None, []).plain.splitlines()
    assert len(lines) == LOGO_LINES
    assert "N/D" in lines[1]
    assert "—" in lines[2]


def test_build_card_text_compact_has_accent_bar_and_short_time():
    """Compact cards keep 4 lines, add the accent bar and a short clock."""
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=datetime.now(timezone.utc),
        source="test",
    )
    lines = build_card_text("bitcoin", quote, [1.0, 2.0, 3.0], compact=True).plain.splitlines()
    assert len(lines) == LOGO_LINES
    assert all(line.startswith("▌ ") for line in lines)
    assert "$50,000.00" in lines[1]
    assert "+2.00%" in lines[2]
    assert lines[3].strip().endswith(quote.updated_at.strftime("%H:%M"))
