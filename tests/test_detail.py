"""Tests for the full-screen asset detail view."""

from datetime import datetime, timezone

from dashboard import i18n
from dashboard.analysis import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    compute_indicators,
    technical_signal,
)
from dashboard.detail import build_detail_screen
from dashboard.models import Quote
from dashboard.series import Bar
from dashboard.service import DetailData
from dashboard.watchlist import AssetSpec
from dashboard.widgets import COLOR_DOWN, COLOR_UP

UPDATED = datetime(2026, 12, 24, 14, 23, 5, tzinfo=timezone.utc)


def _bars(closes, *, ohlc=False):
    return [
        Bar(
            ts=index * 3600,
            close=float(value),
            high=float(value) + 2.0 if ohlc else None,
            low=float(value) - 1.0 if ohlc else None,
            has_ohlc=ohlc,
            synthetic_ts=True,
        )
        for index, value in enumerate(closes)
    ]


def _quote(
    symbol="BTC",
    name="Bitcoin",
    price=159.0,
    *,
    source="coingecko",
    change_24h=5.0,
    change_percent_24h=3.25,
    volume=1_200_000_000.0,
    day_high=165.0,
    day_low=150.0,
):
    return Quote(
        symbol=symbol,
        name=name,
        price=price,
        change_24h=change_24h,
        change_percent_24h=change_percent_24h,
        updated_at=UPDATED,
        source=source,
        volume=volume,
        day_high=day_high,
        day_low=day_low,
    )


def _data(*, spec=None, quote=None, closes=None, ohlc=False, period=None):
    bars = _bars(
        closes if closes is not None else [100.0 + i for i in range(60)],
        ohlc=ohlc,
    )
    kwargs = {} if period is None else {"period": period}
    return DetailData(
        spec=spec or AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
        quote=quote or _quote(),
        bars=bars,
        indicators=compute_indicators(bars),
        **kwargs,
    )


def _assert_fits(text, width, height):
    lines = text.plain.splitlines()
    assert len(lines) <= height
    assert all(len(line) <= width for line in lines)
    return lines


def _has_braille(text: str) -> bool:
    return any("\u2801" <= character <= "\u28ff" for character in text)


def test_detail_wide_has_header_braille_chart_and_full_report():
    text = build_detail_screen(_data(), 118, 39)
    lines = _assert_fits(text, 118, 39)
    plain = text.plain

    for expected in (
        "BTC",
        "Bitcoin",
        "CRIPTO",
        "CoinGecko",
        "direto",
        "14:23:05",
        "$159.00",
        "24h",
        "+3.25%",
        "(+5.00)",
        "COMPRA",
        "(+2)",
        "60 barras",
        "só fecho",
        "tempos sintéticos",
        "GRÁFICO · 60 barras · só fecho · 1h · tempos sintéticos",
        "RELATÓRIO DO ATIVO",
        "Sinal",
        "RSI 100.0:-1",
        "EMA:+1",
        "Momentum:+1",
        "Tendência:+1",
        "PREÇO & SESSÃO",
        "Preço",
        "Máx/Mín 24h",
        "$165.00 / $150.00",
        "Vol. 24h",
        "1.2B",
        "Mín/Máx 60b",
        "min $100.00 · max $159.00",
        "INDICADORES",
        "RSI(14)",
        "100.0 (sobrecomprado)",
        "EMA(9)",
        "EMA(21)",
        "GAP",
        "MACD sinal",
        "MACD hist",
        "Bollinger méd",
        "superior",
        "inferior",
        "ATR% (aprox.)",
        "DADOS",
        "Fonte",
        "Estado",
        "Tempos",
        "sintéticos",
        "não é aconselhamento financeiro",
        "01/01 00:00",
        "02/01 06:00",
        "03/01 11:00",
        "$159.00 │",
        "$100.00 │",
        "└───",
    ):
        assert expected in plain, expected
    assert any(character in lines[0] for character in "▀▄█")
    assert _has_braille(plain)
    assert len(lines) == 39
    assert any(COLOR_UP in str(span.style) for span in text.spans)


def test_detail_compact_stacks_chart_and_report_at_80x24():
    text = build_detail_screen(_data(), 78, 23)
    lines = _assert_fits(text, 78, 23)
    plain = text.plain

    for expected in (
        "BTC",
        "Bitcoin",
        "$159.00",
        "COMPRA",
        "Razões RSI 100.0:-1 · EMA:+1 · Momentum:+1 · Tendência:+1",
        "RSI(14) 100.0 · EMA(9)",
        "GAP",
        "MACD",
        "sinal",
        "hist",
        "Bollinger méd",
        "superior",
        "inferior",
        "ATR% (aprox.)",
        "Vol. 24h",
        "Máx/Mín 24h",
        "$165.00 / $150.00",
        "min $100.00 · max $159.00",
        "não é aconselhamento financeiro",
        "GRÁFICO · 60 barras · só fecho · 1h · tempos sintéticos",
    ):
        assert expected in plain, expected
    assert _has_braille(plain)
    assert "└" in plain
    assert "RELATÓRIO DO ATIVO" not in plain
    assert len(lines) == 23


def test_detail_uses_euro_for_psi20_stock():
    """PSI-20 (.LS) detail view shows euro prices in header, chart and report."""
    spec = AssetSpec("EDP.LS", "stock", "EDP", "EDP")
    quote = _quote(
        "EDP",
        "EDP",
        5.08,
        source="yfinance",
        change_24h=0.02,
        change_percent_24h=0.4,
        volume=1000.0,
        day_high=5.10,
        day_low=5.00,
    )
    closes = [5.0 + i * 0.01 for i in range(60)]
    text = build_detail_screen(
        _data(spec=spec, quote=quote, closes=closes, ohlc=True), 118, 39
    )
    _assert_fits(text, 118, 39)
    plain = text.plain
    assert "€5.08" in plain
    assert "€5.10 / €5.00" in plain
    assert "€5.00 │" in plain
    assert "$" not in plain


def test_detail_keeps_low_pharol_price_precise():
    spec = AssetSpec("PHR.LS", "stock", "PHR", "Pharol")
    quote = _quote(
        "PHR",
        "Pharol",
        0.0964,
        source="yfinance",
        change_24h=0.001,
        change_percent_24h=1.05,
        volume=1000.0,
        day_high=0.0980,
        day_low=0.0950,
    )
    closes = [0.094 + i * 0.00004 for i in range(60)]
    text = build_detail_screen(
        _data(spec=spec, quote=quote, closes=closes, ohlc=True), 118, 39
    )
    _assert_fits(text, 118, 39)
    plain = text.plain
    assert "€0.0964" in plain
    assert "€0.10" not in plain


def test_detail_shows_selected_period_and_underfilled_count():
    full = _data(closes=[100.0 + i for i in range(240)], period=240)
    text = build_detail_screen(full, 118, 39)
    _assert_fits(text, 118, 39)
    plain = text.plain
    assert "GRÁFICO · 240 barras" in plain
    assert "240 barras · " in plain
    assert "Mín/Máx 240b" in plain

    short = _data(closes=[100.0 + i for i in range(80)], period=240)
    short_text = build_detail_screen(short, 118, 39)
    _assert_fits(short_text, 118, 39)
    short_plain = short_text.plain
    assert "GRÁFICO · 80/240 barras" in short_plain
    assert "80/240 barras · " in short_plain
    assert "Mín/Máx 80b" in short_plain


def test_detail_stock_uses_source_labels_and_ohlc_mode():
    spec = AssetSpec("NVDA", "stock", "NVDA", "NVIDIA")
    quote = _quote("NVDA", "NVIDIA", 200.0, source="yfinance")
    text = build_detail_screen(_data(spec=spec, quote=quote, ohlc=True), 118, 39)
    _assert_fits(text, 118, 39)
    plain = text.plain

    assert "NVDA" in plain and "NVIDIA" in plain and "AÇÃO" in plain
    assert "Yahoo" in plain
    assert "Vol. dia" in plain and "Máx/Mín dia" in plain
    assert "Vol. 24h" not in plain and "Máx/Mín 24h" not in plain
    assert "CoinGecko" not in plain
    assert "ATR% " in plain and "ATR% (aprox.)" not in plain
    assert "GRÁFICO · 60 barras · OHLC · 1h" in plain
    assert "60 barras · OHLC" in plain


def test_detail_falling_series_uses_down_colours():
    data = _data(closes=[200.0 - i * 2.0 for i in range(60)])
    text = build_detail_screen(data, 118, 39)
    _assert_fits(text, 118, 39)
    assert "VENDA" in text.plain
    assert _has_braille(text.plain)
    assert any(COLOR_DOWN in str(span.style) for span in text.spans)


def test_detail_missing_data_and_empty_asset_show_dashes():
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="coingecko",
        error="timeout",
        volume=None,
        day_high=None,
        day_low=None,
    )
    text = build_detail_screen(_data(quote=quote, closes=[1.0, 2.0, 3.0, 4.0, 5.0]), 118, 39)
    _assert_fits(text, 118, 39)
    plain = text.plain

    assert "offline" in plain
    assert "N/D" not in plain
    assert "Sinal" in plain and "—" in plain
    assert "RSI(14)" in plain and "EMA(9)" in plain and "EMA(21)" in plain
    assert "GAP" in plain and "MACD" in plain and "sinal" in plain and "hist" in plain
    assert "Bollinger méd" in plain and "superior" in plain and "inferior" in plain
    assert "ATR%" in plain and "Vol. 24h" in plain
    assert "não é aconselhamento financeiro" in plain

    failed_data = _data(
        quote=Quote(
            symbol="BTC",
            name="Bitcoin",
            price=159.0,
            change_24h=5.0,
            change_percent_24h=3.25,
            updated_at=UPDATED,
            source="coingecko",
            error="Timeout: HTTPSConnectionPool secret detail",
            cached=True,
        ),
        closes=[1.0, 2.0, 3.0, 4.0, 5.0],
    )
    failed_data = DetailData(
        spec=failed_data.spec,
        quote=failed_data.quote,
        bars=failed_data.bars,
        indicators=failed_data.indicators,
        period=failed_data.period,
        last_successful_age_seconds=720.0,
    )
    pt_text = build_detail_screen(failed_data, 118, 39).plain
    assert "antigo · falha há 12 min · tempo esgotado" in pt_text
    assert "HTTPSConnectionPool" not in pt_text
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        en_text = build_detail_screen(failed_data, 118, 39).plain
        assert "stale · failed 12 min ago · timeout" in en_text
        assert "HTTPSConnectionPool" not in en_text
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)

    empty = DetailData(
        spec=None,
        quote=None,
        bars=[],
        indicators=compute_indicators([]),
    )
    for width, height in ((118, 39), (78, 23), (40, 12)):
        empty_text = build_detail_screen(empty, width, height)
        _assert_fits(empty_text, width, height)
        assert "sem barras para o gráfico" in empty_text.plain
    assert "não é aconselhamento financeiro" in build_detail_screen(empty, 78, 23).plain


def test_detail_custom_spec_and_short_history():
    spec = AssetSpec("custom", "crypto", "LONGTICKER", "Very Long Custom Name")
    quote = _quote("LONGTICKER", "Very Long Custom Name", 130.0)
    data = _data(spec=spec, quote=quote, closes=[100.0 + i for i in range(30)])
    text = build_detail_screen(data, 78, 23)
    _assert_fits(text, 78, 23)
    plain = text.plain

    assert "LONGTICKER" in plain and "Very Long Custom Name" in plain
    assert "MACD — · sinal — · hist — (—)" in plain
    assert "Bollinger méd $" in plain
    assert "COMPRA" in plain


def test_detail_renders_at_multiple_terminal_sizes():
    data = _data()
    for width, height in ((78, 23), (100, 30), (118, 39), (140, 45), (40, 12)):
        text = build_detail_screen(data, width, height)
        _assert_fits(text, width, height)
        assert _has_braille(text.plain)


def test_signal_reasons_match_score():
    cases = [
        ([100.0 + i for i in range(30)], SIGNAL_BUY),
        ([200.0 - i * 2.0 for i in range(30)], SIGNAL_SELL),
        ([100.0] * 25, SIGNAL_HOLD),
    ]
    for series, expected_label in cases:
        signal = technical_signal(series)
        assert signal is not None
        assert signal.label == expected_label
        assert len(signal.reasons) == 4
        contributions = [
            int(reason.rsplit(":", 1)[1]) for reason in signal.reasons
        ]
        assert sum(contributions) == signal.score
        assert signal.reasons[0].startswith("RSI ")
        assert signal.reasons[1].startswith("EMA:")
        assert signal.reasons[2].startswith("Momentum:")
        assert signal.reasons[3].startswith("Tendência:")
