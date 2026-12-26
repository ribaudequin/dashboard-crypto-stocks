"""Tests for RSI zone markers and colours in table and detail (plan v3, Phase 3)."""

from datetime import datetime, timezone

import pytest

from dashboard import i18n
from dashboard.analysis import compute_indicators, rsi
from dashboard.detail import build_detail_screen
from dashboard.models import Quote
from dashboard.series import Bar
from dashboard.service import DetailData
from dashboard.watchlist import AssetSpec
from dashboard.widgets import (
    COLOR_ACCENT,
    COLOR_FLAT,
    COLOR_MUTED,
    COLOR_TEXT,
    PRO_COLUMN_WIDTHS,
    PRO_FULL_COLUMNS,
    build_table_row,
    format_rsi_cell,
    pro_column_widths,
    rsi_zone,
)

UPDATED = datetime(2026, 12, 26, 14, 23, 5, tzinfo=timezone.utc)
RISING = [100.0 + i * 2.0 for i in range(40)]
FALLING = [200.0 - i * 2.0 for i in range(40)]
NEUTRAL = [100.0 + (2.0 if i % 2 else 0.0) for i in range(40)]


def _quote() -> Quote:
    return Quote(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=UPDATED,
        source="coingecko",
    )


def _rsi_cell(row) -> tuple[str, str]:
    """Return the plain text and span styles of the RSI cell in a row."""
    widths = pro_column_widths(PRO_FULL_COLUMNS, 116)
    index = PRO_FULL_COLUMNS.index("rsi")
    start = sum(widths[:index]) + 2 * index
    end = start + widths[index]
    cell = row.plain[start:end].strip()
    styles = [
        span.style or ""
        for span in row.spans
        if span.start < end and span.end > start
    ]
    return cell, " ".join(styles)


def _detail(closes):
    bars = [
        Bar(
            ts=index * 3600,
            close=float(value),
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=True,
        )
        for index, value in enumerate(closes)
    ]
    return DetailData(
        spec=AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
        quote=_quote(),
        bars=bars,
        indicators=compute_indicators(bars),
    )


@pytest.mark.parametrize(
    "value, zone",
    [
        (None, None),
        (float("nan"), None),
        (30.0, "oversold"),
        (30.1, "neutral"),
        (69.9, "neutral"),
        (70.0, "overbought"),
        (100.0, "overbought"),
    ],
)
def test_rsi_zone_boundaries(value, zone):
    assert rsi_zone(value) == zone


def test_format_rsi_cell_markers_and_styles():
    assert format_rsi_cell(72.4) == ("!72.4", f"bold {COLOR_FLAT}")
    assert format_rsi_cell(28.1) == ("!28.1", f"bold {COLOR_ACCENT}")
    assert format_rsi_cell(54.2) == ("54.2", COLOR_TEXT)
    assert format_rsi_cell(None) == ("—", COLOR_MUTED)
    # Worst-case overbought value fits the column: decimal dropped at 100.
    text, _ = format_rsi_cell(100.0)
    assert text == "!100"
    assert len(text) <= PRO_COLUMN_WIDTHS["rsi"]


def test_table_rsi_cell_uses_zones():
    overbought = build_table_row(
        "bitcoin", _quote(), RISING, PRO_FULL_COLUMNS, pro_column_widths(PRO_FULL_COLUMNS, 116)
    )
    cell, styles = _rsi_cell(overbought)
    assert cell == "!100"
    assert COLOR_FLAT in styles

    oversold = build_table_row(
        "bitcoin", _quote(), FALLING, PRO_FULL_COLUMNS, pro_column_widths(PRO_FULL_COLUMNS, 116)
    )
    cell, styles = _rsi_cell(oversold)
    assert cell == "!0.0"
    assert COLOR_ACCENT in styles

    neutral_value = rsi(NEUTRAL)
    assert neutral_value is not None and 30.0 < neutral_value < 70.0
    neutral = build_table_row(
        "bitcoin", _quote(), NEUTRAL, PRO_FULL_COLUMNS, pro_column_widths(PRO_FULL_COLUMNS, 116)
    )
    cell, styles = _rsi_cell(neutral)
    assert cell == f"{neutral_value:.1f}"
    assert not cell.startswith("!")
    assert COLOR_TEXT in styles

    missing = build_table_row(
        "bitcoin", _quote(), [], PRO_FULL_COLUMNS, pro_column_widths(PRO_FULL_COLUMNS, 116)
    )
    cell, styles = _rsi_cell(missing)
    assert cell == "—"
    assert COLOR_MUTED in styles


def test_table_thresholds_unchanged_and_80_columns_fit():
    from dashboard.widgets import (
        PRO_EXTENDED_MIN_WIDTH,
        PRO_FULL_MIN_WIDTH,
        PRO_MID_MIN_WIDTH,
        PRO_NARROW_COLUMNS,
        pro_columns_for_width,
    )

    assert (PRO_EXTENDED_MIN_WIDTH, PRO_FULL_MIN_WIDTH, PRO_MID_MIN_WIDTH) == (
        136,
        117,
        96,
    )
    assert pro_columns_for_width(80) == PRO_NARROW_COLUMNS
    widths = pro_column_widths(PRO_NARROW_COLUMNS, 80 - 4)
    row_width = sum(widths) + 2 * (len(PRO_NARROW_COLUMNS) - 1)
    assert row_width == 76


def test_detail_rsi_value_colours_by_zone():
    over = build_detail_screen(_detail(RISING), 118, 39)
    assert "100.0 (sobrecomprado)" in over.plain
    assert any(COLOR_FLAT in str(span.style) for span in over.spans)

    under = build_detail_screen(_detail(FALLING), 118, 39)
    assert "0.0 (sobrevendido)" in under.plain
    assert any(COLOR_ACCENT in str(span.style) for span in under.spans)

    neutral = build_detail_screen(_detail(NEUTRAL), 118, 39)
    assert "(neutro)" in neutral.plain

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        english = build_detail_screen(_detail(RISING), 118, 39)
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    assert "100.0 (overbought)" in english.plain
