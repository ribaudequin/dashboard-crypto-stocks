"""Tests for the loading placeholder state (plan v3, Phase 8)."""

from datetime import datetime, timezone

from dashboard import i18n
from dashboard.models import Quote
from dashboard.widgets import (
    COLOR_MUTED,
    LOADING_PLACEHOLDER,
    PRO_FULL_COLUMNS,
    build_card_lines,
    build_card_text,
    build_table_row,
    pro_column_widths,
    pro_columns_for_width,
)

UPDATED = datetime(2026, 12, 26, 14, 23, 5, tzinfo=timezone.utc)
HISTORY = [100.0 + i for i in range(40)]


def _live_quote(**overrides) -> Quote:
    values = dict(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1500.0,
        change_percent_24h=3.09,
        updated_at=UPDATED,
        source="coingecko",
        volume=1_200_000_000.0,
        day_high=51000.0,
        day_low=48000.0,
        cached=False,
        error=None,
    )
    values.update(overrides)
    return Quote(**values)


def _cells(row, widths):
    offset = 0
    cells = []
    for width in widths:
        cells.append(row[offset : offset + width])
        offset += width + 2
    return cells


def _style_at(text, index):
    for span in text.spans:
        if span.start <= index < span.end:
            return str(span.style)
    return ""


def test_table_without_quote_shows_muted_ellipsis_in_key_cells():
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", None, [], columns, widths)
    assert len(row.plain) == 116
    cells = dict(zip(columns, _cells(row.plain, widths)))

    for column in ("price", "percent", "signal"):
        cell = cells[column]
        assert cell.strip() == LOADING_PLACEHOLDER, column
        index = sum(widths[: columns.index(column)]) + 2 * columns.index(column)
        index += cell.index(LOADING_PLACEHOLDER)
        assert _style_at(row, index) == COLOR_MUTED, column

    assert "N/D" not in row.plain
    assert "COMPRA" not in row.plain and "VENDA" not in row.plain


def test_table_without_quote_keeps_loading_ellipsis_with_history():
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", None, HISTORY, columns, widths)
    cells = dict(zip(columns, _cells(row.plain, widths)))
    assert cells["price"].strip() == "…"
    assert cells["percent"].strip() == "…"
    assert cells["signal"].strip() == "…"


def test_table_loading_fits_80_columns_at_every_breakpoint():
    for screen_width in (80, 96, 117, 136):
        columns = pro_columns_for_width(screen_width)
        total = screen_width - 4
        widths = pro_column_widths(columns, total)
        row = build_table_row("bitcoin", None, [], columns, widths)
        assert len(row.plain) == total
        assert "\n" not in row.plain
        cells = dict(zip(columns, _cells(row.plain, widths)))
        for column in ("price", "percent", "signal"):
            assert cells[column].strip() == LOADING_PLACEHOLDER, (
                screen_width,
                column,
            )


def _is_muted(text) -> bool:
    if text.spans:
        return all(str(span.style) == COLOR_MUTED for span in text.spans)
    return str(text.style) == COLOR_MUTED


def test_cards_without_quote_show_muted_ellipsis_on_price_and_change_lines():
    for compact, text_width in ((False, 42), (True, 30)):
        lines = build_card_lines(
            "bitcoin", None, [], compact=compact, text_width=text_width
        )
        assert lines[1].plain == LOADING_PLACEHOLDER
        assert _is_muted(lines[1])
        assert lines[2].plain == LOADING_PLACEHOLDER
        assert _is_muted(lines[2])
        assert "N/D" not in "".join(line.plain for line in lines)
        assert "■" not in lines[2].plain

    card = build_card_text("bitcoin", None, [], text_width=42)
    assert len(card.plain.splitlines()) == 4
    assert "…" in card.plain


def test_error_quote_keeps_normal_dash_and_offline_status():
    quote = _live_quote(
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        error="timeout",
    )
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", quote, [], columns, widths)
    cells = dict(zip(columns, _cells(row.plain, widths)))
    assert cells["price"].strip() == "N/D"
    assert cells["percent"].strip() == "—"
    assert cells["signal"].strip() == "—"
    assert "offline" in cells["status"]
    assert "…" not in row.plain

    for compact in (False, True):
        lines = build_card_lines(
            "bitcoin", quote, [], compact=compact, text_width=30
        )
        plain = "".join(line.plain for line in lines)
        assert "…" not in plain
        assert "N/D" in lines[1].plain
        assert "—" in lines[2].plain
        if not compact:
            assert "offline" in lines[2].plain


def test_cached_quote_keeps_values_and_tag_without_placeholder():
    quote = _live_quote(cached=True)
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", quote, HISTORY, columns, widths)
    cells = dict(zip(columns, _cells(row.plain, widths)))
    assert cells["price"].strip() == "$50,000.00"
    assert cells["percent"].strip() == "+3.09%"
    assert cells["status"].strip() == "cache"
    assert "…" not in row.plain

    lines = build_card_lines("bitcoin", quote, HISTORY, text_width=42)
    assert lines[1].plain == "$50,000.00"
    assert "+3.09%" in lines[2].plain
    assert " cache" in lines[2].plain
    assert "…" not in "".join(line.plain for line in lines)


def test_live_quote_is_unchanged():
    quote = _live_quote()
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", quote, HISTORY, columns, widths)
    cells = dict(zip(columns, _cells(row.plain, widths)))
    assert cells["price"].strip() == "$50,000.00"
    assert cells["percent"].strip() == "+3.09%"
    assert cells["signal"].strip() != "…"
    assert "direto" in cells["status"]
    assert "…" not in row.plain

    lines = build_card_lines("bitcoin", quote, HISTORY, text_width=42)
    assert lines[1].plain == "$50,000.00"
    assert "…" not in "".join(line.plain for line in lines)


def test_loading_and_cached_text_in_pt_and_en():
    quote = _live_quote(cached=True)
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    pt_row = build_table_row("bitcoin", None, [], columns, widths).plain
    pt_cached = build_table_row("bitcoin", quote, HISTORY, columns, widths).plain
    assert "…" in pt_row
    assert "cache" in pt_cached

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        en_row = build_table_row("bitcoin", None, [], columns, widths).plain
        en_cached = build_table_row("bitcoin", quote, HISTORY, columns, widths).plain
        en_lines = build_card_lines("bitcoin", None, [], text_width=42)
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)

    assert "…" in en_row
    assert "cached" in en_cached
    assert en_lines[1].plain == "…"
    assert en_lines[2].plain == "…"
