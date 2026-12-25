"""Tests for dashboard widgets (sparkline, formatting)."""

from datetime import datetime, timedelta, timezone

from dashboard import i18n
from dashboard.models import Quote
from dashboard.watchlist import currency_symbol
from dashboard.widgets import (
    _quote_status,
    _status_marker,
    render_sparkline,
    sparkline_style,
    format_price,
    format_change,
    format_volume,
    countdown_seconds,
)


def test_render_sparkline_flat():
    """Flat prices produce a flat sparkline."""
    result = render_sparkline([100.0, 100.0, 100.0, 100.0], width=8)
    assert result == "▄" * 8


def test_render_sparkline_rising():
    """Rising prices produce an ascending sparkline."""
    result = render_sparkline([10.0, 20.0, 30.0, 40.0], width=4)
    assert len(result) == 4
    assert result[0] == "▁"  # lowest
    assert result[-1] == "█"  # highest


def test_render_sparkline_empty():
    """Empty history returns flat line."""
    result = render_sparkline([], width=5)
    assert result == "▁" * 5


def test_render_sparkline_single():
    """Single value returns flat line."""
    result = render_sparkline([42.0], width=5)
    assert result == "▁" * 5


def test_render_sparkline_width():
    """Output width matches the requested width."""
    result = render_sparkline([1.0, 2.0, 3.0, 4.0, 5.0], width=10)
    assert len(result) == 10


def test_render_sparkline_resamples_full_series_to_width():
    """A 21-point seeded series keeps its first and last points at width 14/10."""
    prices = [0.0] + [50.0] * 19 + [100.0]
    for width in (14, 10):
        result = render_sparkline(prices, width=width)
        assert len(result) == width
        assert result[0] == "▁"  # first point of the window is shown
        assert result[-1] == "█"  # last point of the window is shown


def test_render_sparkline_stretches_short_series_without_low_padding():
    """A short saddle series is stretched, not padded with fake low bars."""
    result = render_sparkline([10.0, 10.0, 10.0, 20.0], width=8)
    assert len(result) == 8
    assert result[0] == "▁"
    assert result[-1] == "█"


def test_sparkline_style_rising():
    """Rising trend returns price-up style."""
    assert sparkline_style([10.0, 20.0]) == "price-up"


def test_sparkline_style_falling():
    """Falling trend returns price-down style."""
    assert sparkline_style([20.0, 10.0]) == "price-down"


def test_sparkline_style_flat():
    """Flat trend returns price-neutral style."""
    assert sparkline_style([10.0, 10.0]) == "price-neutral"


def test_sparkline_style_insufficient():
    """Too few samples returns price-neutral."""
    assert sparkline_style([10.0]) == "price-neutral"


def test_format_price_none():
    """None price returns 'N/D'."""
    assert format_price(None) == "N/D"


def test_format_price_value():
    """Numeric price is formatted with $ and commas."""
    assert format_price(1234.5) == "$1,234.50"


def test_format_price_with_euro_currency():
    """Currency symbol can be overridden for Lisbon stocks."""
    assert format_price(5.54, "€") == "€5.54"
    assert format_price(None, "€") == "N/D"


def test_format_price_keeps_precision_below_ten_cents():
    """Low prices use four decimals so Pharol is not rounded to €0.10."""
    assert format_price(0.0964, "€") == "€0.0964"
    assert format_price(0.0999, "$") == "$0.0999"
    assert format_price(0.10, "€") == "€0.10"
    assert format_price(0.0, "€") == "€0.00"
    assert format_price(0.5, "€") == "€0.50"


def test_format_price_rounds_before_choosing_decimals():
    """A value that rounds to 0.10 is shown with two decimals."""
    assert format_price(0.09996, "€") == "€0.10"
    assert format_price(0.0964, "€") == "€0.0964"
    assert format_price(0.0999, "$") == "$0.0999"


def test_cached_quote_after_failed_refresh_is_shown_stale():
    """A cached quote whose live refresh failed shows stale/antigo, not cache."""
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=49000.0,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=None,
        source="coingecko",
        error="API down",
        cached=True,
    )
    assert _quote_status(quote)[0].startswith("antigo")
    assert "rede" in _quote_status(quote)[0]
    assert _status_marker(quote)[2] == " antigo"

    cached_only = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=49000.0,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=None,
        source="coingecko",
        cached=True,
    )
    assert _quote_status(cached_only)[0] == "cache"
    assert _status_marker(cached_only)[2] == " cache"


def test_failed_quote_status_shows_age_and_reason_in_pt_and_en():
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=49000.0,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=now - timedelta(minutes=12),
        source="coingecko",
        error="Timeout: read timed out",
        cached=True,
    )
    assert _quote_status(quote, now=now)[0] == (
        "antigo · falha há 12 min · tempo esgotado"
    )
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert _quote_status(quote, now=now)[0] == (
            "stale · failed 12 min ago · timeout"
        )
        assert _quote_status(
            quote, age_seconds=3 * 86400, now=now
        )[0].startswith("stale · failed 3 d ago")
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


def test_compact_table_status_fits_status_column_pt_and_en():
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=49000.0,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=now - timedelta(minutes=12),
        source="coingecko",
        error="Rate limited (429)",
        cached=True,
    )
    assert _quote_status(quote, now=now, compact=True)[0] == "!12m limite"
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert _quote_status(quote, now=now, compact=True)[0] == "!12m limit"
        quote.error = "Request error: connection reset"
        assert _quote_status(quote, now=now, compact=True)[0] == "!12m network"
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


def test_currency_symbol_uses_euro_only_for_ls_symbols():
    assert currency_symbol("CTT.LS") == "€"
    assert currency_symbol("edp.ls") == "€"
    assert currency_symbol("NVDA") == "$"
    assert currency_symbol("bitcoin") == "$"


def test_format_change_none():
    """None change returns em-dash."""
    assert format_change(None, None) == "—"


def test_format_change_positive():
    """Positive change shows plus sign."""
    assert format_change(10.0, 2.5) == "+10.00 (+2.50%)"


def test_format_change_negative():
    """Negative change shows minus sign."""
    assert format_change(-5.0, -1.2) == "-5.00 (-1.20%)"


def test_countdown_never_shows_zero():
    """Countdown stays at 1s or more, even after a slow or overdue cycle."""
    assert countdown_seconds(0.0, 60) == 60
    assert countdown_seconds(17.4, 60) == 43
    assert countdown_seconds(59.2, 60) == 1
    assert countdown_seconds(70.0, 60) == 1
    assert countdown_seconds(0.05, 60) == 60


def test_format_volume_cases():
    """Volume uses compact human-readable suffixes with safe guards."""
    assert format_volume(None) == "—"
    assert format_volume(0) == "0"
    assert format_volume(0.0) == "0"
    assert format_volume(999) == "999"
    assert format_volume(12_000) == "12K"
    assert format_volume(450_000_000) == "450M"
    assert format_volume(1_200_000_000) == "1.2B"
    assert format_volume(-1_200_000_000) == "-1.2B"
    assert format_volume(float("nan")) == "—"
    assert format_volume(float("inf")) == "—"
