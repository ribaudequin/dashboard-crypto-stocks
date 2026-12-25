"""Tests for the professional table layout (default view)."""

import time
from datetime import datetime, timedelta, timezone

from dashboard import i18n
from dashboard.analysis import ema_gap_percent
from dashboard.logos import asset_accent
from dashboard.models import Quote
from dashboard.watchlist import AssetSpec
from dashboard.screens import (
    LAYOUT_COMPACT,
    LAYOUT_CYCLE,
    LAYOUT_ICONS,
    LAYOUT_PROFESSIONAL,
    DashboardScreen,
)
from dashboard.widgets import (
    PRO_COLUMN_WIDTHS,
    PRO_EXTENDED_COLUMNS,
    PRO_EXTENDED_MIN_WIDTH,
    PRO_FULL_COLUMNS,
    PRO_FULL_MIN_WIDTH,
    PRO_MID_MIN_WIDTH,
    PRO_NARROW_COLUMNS,
    pro_column_widths,
    pro_columns_for_width,
    build_table_header,
    build_table_row,
)


def _quote(**overrides) -> Quote:
    data = dict(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=datetime(2026, 12, 23, 14, 32, 5, tzinfo=timezone.utc),
        source="coingecko",
    )
    data.update(overrides)
    return Quote(**data)


def _row_width(columns, widths) -> int:
    return sum(widths) + 2 * (len(columns) - 1)


def test_professional_is_default_and_c_layout_cycles_three_modes():
    """Default mode is the professional table; 'c' order is pro -> compact -> icons."""
    screen = DashboardScreen(service=object())
    assert LAYOUT_PROFESSIONAL == "professional"
    assert LAYOUT_CYCLE == (LAYOUT_PROFESSIONAL, LAYOUT_COMPACT, LAYOUT_ICONS)
    assert screen._layout == LAYOUT_PROFESSIONAL


def test_pro_columns_shrink_with_width():
    """Thresholds derive from base widths: 136 extended, 117 full, 96 mid, 80 narrow."""
    assert (PRO_EXTENDED_MIN_WIDTH, PRO_FULL_MIN_WIDTH, PRO_MID_MIN_WIDTH) == (
        136,
        117,
        96,
    )
    assert PRO_EXTENDED_COLUMNS == (
        "asset",
        "price",
        "percent",
        "signal",
        "rsi",
        "ema",
        "macd",
        "vol",
        "spark",
        "source",
        "updated",
        "status",
    )
    assert pro_columns_for_width(PRO_EXTENDED_MIN_WIDTH) == PRO_EXTENDED_COLUMNS
    assert pro_columns_for_width(PRO_EXTENDED_MIN_WIDTH - 1) == PRO_FULL_COLUMNS
    assert pro_columns_for_width(PRO_FULL_MIN_WIDTH) == PRO_FULL_COLUMNS
    assert pro_columns_for_width(PRO_FULL_MIN_WIDTH - 1) == pro_columns_for_width(
        PRO_MID_MIN_WIDTH
    )
    mid = pro_columns_for_width(PRO_MID_MIN_WIDTH)
    assert "spark" in mid and "ema" in mid
    assert "source" not in mid and "updated" not in mid
    assert "macd" not in mid and "vol" not in mid
    assert pro_columns_for_width(PRO_MID_MIN_WIDTH - 1) == PRO_NARROW_COLUMNS
    assert pro_columns_for_width(80) == PRO_NARROW_COLUMNS


def test_extended_header_and_row_show_macd_and_volume():
    """At 136+ columns, MACD histogram % and compact volume render right-aligned."""
    quote = _quote(volume=1_200_000_000.0)
    history = [100.0 + i for i in range(40)]
    columns = PRO_EXTENDED_COLUMNS
    widths = pro_column_widths(columns, 136 - 4)
    header = build_table_header(columns, widths).plain
    row = build_table_row("bitcoin", quote, history, columns, widths).plain

    assert len(header) == len(row) == 132
    assert "MACD" in header and "VOL" in header
    assert "1.2B" in row
    macd_index = columns.index("macd")
    start = sum(widths[:macd_index]) + 2 * macd_index
    macd_cell = row[start:start + widths[macd_index]]
    assert macd_cell.strip().endswith("%")
    assert macd_cell == macd_cell.rstrip()

    short_row = build_table_row(
        "bitcoin", quote, [100.0 + i for i in range(33)], columns, widths
    ).plain
    short_cell = short_row[start:start + widths[macd_index]]
    assert short_cell.strip() == "—"


def test_pro_column_widths_fill_the_available_width():
    """Extra table width is shared by all columns, never shrinking below base."""
    for screen_width in (140, 120, 117, 116, 104, 96, 95, 80):
        columns = pro_columns_for_width(screen_width)
        total = screen_width - 4  # board padding (1 each side) + row padding (1 each side)
        widths = pro_column_widths(columns, total)
        assert _row_width(columns, widths) == total
        assert all(w >= PRO_COLUMN_WIDTHS[c] for c, w in zip(columns, widths))
        assert min(widths) >= min(PRO_COLUMN_WIDTHS[c] for c in columns)


def test_pro_column_widths_extra_share_remainder():
    """Remainder columns are the first ones; tiny widths keep the base widths."""
    columns = ("asset", "price", "percent")
    base = sum(PRO_COLUMN_WIDTHS[c] for c in columns) + 4
    widths = pro_column_widths(columns, base + 5)
    assert widths == (
        PRO_COLUMN_WIDTHS["asset"] + 2,
        PRO_COLUMN_WIDTHS["price"] + 2,
        PRO_COLUMN_WIDTHS["percent"] + 1,
    )
    assert pro_column_widths(columns, base - 10) == tuple(
        PRO_COLUMN_WIDTHS[c] for c in columns
    )


def test_header_and_row_share_exact_full_width():
    """Header and row fill the full content width for every breakpoint."""
    quote = _quote()
    history = [100.0 + i for i in range(40)]
    for screen_width in (160, 140, 136, 120, 117, 104, 96, 80):
        columns = pro_columns_for_width(screen_width)
        total = screen_width - 4
        widths = pro_column_widths(columns, total)
        header = build_table_header(columns, widths).plain
        row = build_table_row("bitcoin", quote, history, columns, widths).plain
        assert len(header) == total
        assert len(row) == total
        assert "\n" not in row


def test_pro_row_shows_all_fields_without_icons_or_logos():
    """Row shows coloured text layout fields and no ▲/▼/■ signal icons."""
    quote = _quote()
    history = [100.0 + i * 2.0 for i in range(25)]
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", quote, history, columns, widths)
    plain = row.plain
    assert "▌ " in plain
    assert "BTC Bitcoin" in plain
    assert "$50,000.00" in plain
    assert "+2.00%" in plain
    assert "COMPRA" in plain
    assert "CoinGecko" in plain
    assert "14:32:05" in plain
    assert "direto" in plain
    assert "▲" not in plain and "▼" not in plain and "■" not in plain
    assert "100.0" in plain
    gap = ema_gap_percent(history)
    assert gap is not None and gap > 0
    assert f"+{gap:.2f}%" in plain


def test_pro_row_uses_euro_for_lisbon_stock():
    """PSI-20 (.LS) symbols show their price in euros."""
    quote = _quote(
        symbol="CTT",
        name="CTT",
        price=5.54,
        change_24h=0.1,
        change_percent_24h=1.84,
        source="yfinance",
    )
    spec = AssetSpec("CTT.LS", "stock", "CTT", "CTT")
    history = [5.0 + i * 0.01 for i in range(25)]
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("CTT.LS", quote, history, columns, widths, spec=spec).plain
    assert "€5.54" in row
    assert "$5.54" not in row


def test_pro_row_keeps_low_pharol_price_precise():
    quote = _quote(
        symbol="PHR",
        name="Pharol",
        price=0.0964,
        change_24h=0.001,
        change_percent_24h=1.05,
        source="yfinance",
    )
    spec = AssetSpec("PHR.LS", "stock", "PHR", "Pharol")
    history = [0.09 + i * 0.0001 for i in range(25)]
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    plain = build_table_row("PHR.LS", quote, history, columns, widths, spec=spec).plain
    assert "€0.0964" in plain
    assert "€0.10" not in plain


def test_value_columns_are_right_aligned_in_header_and_row():
    """Every non-asset cell ends at its column's right edge (no trailing spaces)."""
    quote = _quote(volume=1_200_000_000.0)
    history = [100.0 + i for i in range(40)]

    def slices(line, widths):
        pos = 0
        cells = []
        for width in widths:
            cells.append(line[pos:pos + width])
            pos += width + 2
        return cells

    for screen_width in (120, 136, 160):
        columns = pro_columns_for_width(screen_width)
        widths = pro_column_widths(columns, screen_width - 4)
        header = build_table_header(columns, widths).plain
        row = build_table_row("bitcoin", quote, history, columns, widths).plain
        for column, h_cell, r_cell in zip(
            columns, slices(header, widths), slices(row, widths)
        ):
            if column == "asset":
                assert h_cell.startswith("  ATIVO")
                assert r_cell.startswith("▌ BTC Bitcoin")
            else:
                assert h_cell == h_cell.rstrip(), (column, h_cell)
                assert r_cell == r_cell.rstrip(), (column, r_cell)


def test_pro_row_assets_keep_their_colour():
    """Ticker and name use the asset accent colour; bar comes before them."""
    quote = _quote()
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", quote, [1.0, 2.0, 3.0], columns, widths)
    accent = asset_accent("bitcoin")
    styled = {span.style for span in row.spans}
    assert any(accent in (style or "") for style in styled)
    assert row.plain.startswith("▌ BTC Bitcoin")


def test_pro_row_missing_data_shows_dashes_and_status():
    """Short history and missing values fall back to em-dashes."""
    quote = _quote(
        price=None,
        change_percent_24h=None,
        source="coingecko",
        error="offline",
        updated_at=None,
    )
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("bitcoin", quote, [], columns, widths)
    plain = row.plain
    assert "N/D" in plain
    assert "offline" in plain
    assert "COMPRA" not in plain and "VENDA" not in plain and "MANTER" not in plain
    assert PRO_COLUMN_WIDTHS["status"] >= len("offline")


def test_table_failed_quote_shows_age_and_reason_pt_and_en():
    """Failed quotes show compact age and reason in the table status column."""
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=49000.0,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=datetime.now(timezone.utc) - timedelta(minutes=12),
        source="coingecko",
        error="Timeout: HTTPSConnectionPool secret detail",
        cached=True,
    )
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    pt_row = build_table_row("bitcoin", quote, [], columns, widths).plain
    assert "!12m tempo" in pt_row
    assert "HTTPSConnectionPool" not in pt_row
    assert len(pt_row) == 116
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        en_row = build_table_row("bitcoin", quote, [], columns, widths).plain
        assert "!12m timeout" in en_row
        assert "HTTPSConnectionPool" not in en_row
        assert len(en_row) == 116
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


def test_header_includes_ema_gap_column():
    """Header shows EMA GAP; short history shows a dash in that column."""
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    header = build_table_header(columns, widths).plain
    row = build_table_row("bitcoin", _quote(), [1.0, 2.0, 3.0], columns, widths).plain
    idx = columns.index("ema")
    start = sum(widths[:idx]) + 2 * idx
    assert header[start:start + widths[idx]].strip() == "GAP EMA"
    assert row[start:start + widths[idx]].strip() == "—"


def test_populate_assets_passes_full_history_for_indicators():
    """Screen must not trim history below MIN_HISTORY (21) when populating rows."""
    history = [100.0 + i for i in range(21)]
    captured = {}

    class FakeService:
        def all_quotes(self):
            return {"bitcoin": _quote()}

        def get_price_history(self, key, n=None):
            return history[-n:] if n is not None else list(history)

    class Recorder:
        def update_quote(self, quote, prices):
            captured["history"] = list(prices)

    screen = DashboardScreen(service=FakeService())
    screen._cards = {"bitcoin": Recorder()}
    screen._populate_assets()
    assert len(captured["history"]) == 21
    assert captured["history"][-1] == history[-1]


def test_update_status_states_have_no_duplicate_key_hints():
    """Status bar shows progress only; footer keeps the r/c/q key legend."""
    class FakeStatus:
        def __init__(self):
            self.text = ""

        def update(self, content):
            self.text = content.plain

    class FakeService:
        def __init__(self):
            self.in_progress = True
            self.last = None

        def is_cycle_in_progress(self):
            return self.in_progress

        def last_cycle_end(self):
            return self.last

    service = FakeService()
    screen = DashboardScreen(service=service)
    screen._status = FakeStatus()

    screen._update_status()
    assert screen._status.text == "⟳ a atualizar dados de mercado…"

    service.in_progress = False
    screen._update_status()
    assert screen._status.text == "inativo — à espera de dados de mercado"

    service.last = time.monotonic() - 5
    screen._update_status()
    assert "próxima atualização em" in screen._status.text
    assert "última atualização há" in screen._status.text
    assert "r atualizar" not in screen._status.text
    assert "c disposição" not in screen._status.text


def test_pro_row_cached_quote_shows_cache_status():
    quote = _quote(cached=True)
    history = [100.0 + i for i in range(25)]
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    plain = build_table_row("bitcoin", quote, history, columns, widths).plain
    assert "cache" in plain
    assert "direto" not in plain


def test_pro_row_stock_source_maps_to_yahoo():
    """yfinance source is shown as Yahoo."""
    quote = _quote(symbol="NVDA", name="NVIDIA", source="yfinance")
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    row = build_table_row("nvda", quote, [1.0, 2.0, 3.0], columns, widths)
    assert "Yahoo" in row.plain


def test_table_row_custom_spec_truncates_ticker_and_name_exactly():
    """Spec metadata wins; overlong ticker/name still keep exact row width."""
    quote = _quote()
    spec = AssetSpec(
        key="bitcoin",
        kind="crypto",
        ticker="ABCDEFGHIJK",  # 11 chars - widgets still truncate to 10
        name="A Very Long Custom Name That Exceeds Limit",
    )
    columns = pro_columns_for_width(116)
    widths = pro_column_widths(columns, 112)
    row = build_table_row("bitcoin", quote, [1.0, 2.0, 3.0], columns, widths, spec=spec)
    plain = row.plain
    assert len(plain) == 112
    assert "▌ ABCDEFGHIJ" in plain
    assert "A Very" in plain
    assert "ABCDEFGHIJK" not in plain
    assert "Exceeds Limit" not in plain


def test_table_row_spec_with_zero_name_width_shows_bar_and_ticker_only():
    """A narrow asset cell drops the name but still fills the column exactly."""
    quote = _quote()
    spec = AssetSpec("bitcoin", "crypto", "LONGTICKER", "Long Name")
    columns = ("asset", "price")
    widths = (12, 12)
    row = build_table_row("bitcoin", quote, [], columns, widths, spec=spec)
    assert len(row.plain) == 12 + 2 + 12
    assert row.plain.startswith("▌ LONGTICKER  ")
    assert "Long" not in row.plain
