"""Tests for the 8-bit asset logos and card text composition."""

from datetime import datetime, timezone

from dashboard.logos import ASSET_ACCENTS, LOGO_LINES, LOGO_WIDTH, asset_accent, logo_lines
from dashboard.models import Quote
from dashboard.watchlist import AssetSpec
from dashboard.widgets import build_card_lines, build_card_text


def test_every_asset_has_a_logo():
    """Each asset with an accent colour has a pixel-art logo."""
    for key in ASSET_ACCENTS:
        lines = logo_lines(key)
        assert len(lines) == LOGO_LINES
        assert all(len(line.plain) == LOGO_WIDTH for line in lines)
        assert any(ch.strip() for line in lines for ch in line.plain)


def test_psi20_logos_are_pixel_art_not_fallback():
    """The five PSI-20 stocks have dedicated 10x8 pixel-art logos."""
    for key in ("ctt.ls", "galp.ls", "phr.ls", "rene.ls", "edp.ls"):
        lines = logo_lines(key)
        assert len(lines) == LOGO_LINES
        assert all(len(line.plain) == LOGO_WIDTH for line in lines)
        assert all("░" not in line.plain for line in lines)
        assert any(any(ch in line.plain for ch in "▀▄█") for line in lines)


def test_sndk_has_dedicated_logo():
    """SanDisk uses its own red-and-white pixel-art logo, not the fallback."""
    lines = logo_lines("sndk")
    assert len(lines) == LOGO_LINES
    assert all(len(line.plain) == LOGO_WIDTH for line in lines)
    assert all("░" not in line.plain for line in lines)
    assert any(any(ch in line.plain for ch in "▀▄█") for line in lines)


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


def test_build_card_text_uses_euro_for_psi20_stock():
    quote = Quote(
        symbol="CTT",
        name="CTT",
        price=5.54,
        change_24h=0.1,
        change_percent_24h=1.84,
        updated_at=datetime.now(timezone.utc),
        source="yfinance",
    )
    lines = build_card_text("ctt.ls", quote, [5.0, 5.2, 5.5]).plain.splitlines()
    assert "€5.54" in lines[1]
    assert "$5.54" not in lines[1]


def test_build_card_text_keeps_low_pharol_price_precise():
    quote = Quote(
        symbol="PHR",
        name="Pharol",
        price=0.0964,
        change_24h=0.001,
        change_percent_24h=1.05,
        updated_at=datetime.now(timezone.utc),
        source="yfinance",
    )
    lines = build_card_text("phr.ls", quote, [0.09, 0.095, 0.0964]).plain.splitlines()
    assert "€0.0964" in lines[1]
    assert "€0.10" not in lines[1]


def test_build_card_text_without_quote():
    """Missing quote shows the loading placeholder instead of crashing."""
    lines = build_card_text("amd", None, []).plain.splitlines()
    assert len(lines) == LOGO_LINES
    assert "…" in lines[1]
    assert "…" in lines[2]
    assert "N/D" not in "".join(lines)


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


def test_build_card_text_shows_signal_in_both_layouts():
    """Rising history adds the ▲ COMPRA signal in comfortable and compact cards."""
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=datetime.now(timezone.utc),
        source="test",
    )
    history = [100.0 + i * 2.0 for i in range(25)]

    comfortable = build_card_text("bitcoin", quote, history).plain.splitlines()
    compact = build_card_text("bitcoin", quote, history, compact=True).plain.splitlines()

    assert "▲ COMPRA" in comfortable[2]
    assert "▲ COMPRA" in compact[2]


def test_build_card_text_hides_signal_with_short_history():
    """Too little history shows no buy/sell/hold signal."""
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
    assert "COMPRA" not in lines[2]
    assert "VENDA" not in lines[2]
    assert "MANTER" not in lines[2]


def test_compact_card_fits_104_columns_with_worst_case_text():
    """Compact card lines never exceed 31 columns (text width 31 at 104 cols)."""
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=123456.78,
        change_24h=None,
        change_percent_24h=-18.55,
        updated_at=datetime.now(timezone.utc),
        source="test",
        error="stale",
    )
    history = [1000.0 - i * 2.0 for i in range(25)]
    lines = build_card_text("bitcoin", quote, history, compact=True).plain.splitlines()
    assert "▼ VENDA" in lines[2]
    assert all(len(line) <= 31 for line in lines)


def test_card_uses_custom_spec_and_limits_header_widths():
    """Custom ticker/name propagate to cards; line 0 respects card limits."""
    quote = Quote(
        symbol="BTX",
        name="Bitcoin Custom",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=datetime.now(timezone.utc),
        source="test",
    )
    spec = AssetSpec(
        "bitcoin",
        "crypto",
        "LONGTICKER",
        "A Name That Is Much Longer Than The Header Allows",
    )
    compact_lines = build_card_lines("bitcoin", quote, [], compact=True, spec=spec)
    comfortable_lines = build_card_lines("bitcoin", quote, [], compact=False, spec=spec)
    assert len(compact_lines[0].plain) == 16
    assert len(comfortable_lines[0].plain) == 26
    assert "LONGTICKER" in compact_lines[0].plain
    assert "A N" in compact_lines[0].plain
    assert "A Name That I" in comfortable_lines[0].plain

    compact = build_card_text("bitcoin", quote, [], compact=True, spec=spec).plain
    comfortable = build_card_text("bitcoin", quote, [], compact=False, spec=spec).plain
    assert "LONGTICKER" in compact
    assert "LONGTICKER" in comfortable
    assert "A Name That Is Much Longer" not in comfortable


def test_unknown_asset_gets_generic_accent():
    """Unknown keys use the generic fallback accent colour."""
    assert asset_accent("NOT-LISTED") == "#64748b"
