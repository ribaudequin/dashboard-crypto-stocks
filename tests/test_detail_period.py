"""Tests for the detail period label and 80x24 legibility (plan v3, Phase 7)."""

from datetime import datetime, timezone

from dashboard import i18n
from dashboard.analysis import compute_indicators
from dashboard.detail import build_detail_screen
from dashboard.models import Quote
from dashboard.series import Bar
from dashboard.service import DetailData
from dashboard.watchlist import AssetSpec

UPDATED = datetime(2026, 12, 26, 14, 23, 5, tzinfo=timezone.utc)


def _quote() -> Quote:
    return Quote(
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
    )


def _data(closes=None, period=None) -> DetailData:
    values = closes if closes is not None else [47000.0 + i * 50.0 for i in range(60)]
    bars = [
        Bar(
            ts=index * 3600,
            close=float(value),
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=True,
        )
        for index, value in enumerate(values)
    ]
    kwargs = {} if period is None else {"period": period}
    return DetailData(
        spec=AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
        quote=_quote(),
        bars=bars,
        indicators=compute_indicators(bars),
        **kwargs,
    )


def _assert_fits(text, width, height):
    lines = text.plain.splitlines()
    assert len(lines) == height
    assert all(len(line) <= width for line in lines)
    return lines


def test_header_shows_period_label_pt_and_en():
    pt = build_detail_screen(_data(), 78, 23)
    _assert_fits(pt, 78, 23)
    assert "Período 60 barras · só fecho" in pt.plain

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        en = build_detail_screen(_data(), 78, 23)
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    _assert_fits(en, 78, 23)
    assert "Period 60 bars · close-only" in en.plain


def test_header_period_label_with_underfilled_history():
    short = build_detail_screen(
        _data(closes=[47000.0 + i * 50.0 for i in range(80)], period=240),
        78,
        23,
    )
    _assert_fits(short, 78, 23)
    assert "Período 80/240 barras" in short.plain
    assert "GRÁFICO · 80/240 barras" in short.plain


def test_compact_80x24_keeps_key_fields_without_ellipsis():
    pt_fields = (
        "BTC",
        "Bitcoin",
        "$50,000.00",
        "24h",
        "+3.09%",
        "COMPRA",
        "CoinGecko",
        "direto",
        "Período 60 barras",
        "GRÁFICO · 60 barras",
        "Sinal",
        "Razões",
        "RSI(14)",
        "EMA(9)",
        "EMA(21)",
        "GAP",
        "MACD",
        "hist",
        "Bollinger méd",
        "superior",
        "inferior",
        "ATR%",
        "Vol. 24h",
        "Máx/Mín 24h",
        "min $47,000.00 · max $49,950.00",
        "não é aconselhamento financeiro",
    )
    en_fields = (
        "Period 60 bars",
        "CHART · 60 bars",
        "Signal",
        "Reasons",
        "RSI(14)",
        "GAP",
        "MACD",
        "hist",
        "Bollinger mid",
        "ATR%",
        "24h Vol.",
        "24h High/Low",
        "not financial advice",
    )

    pt = build_detail_screen(_data(), 78, 23)
    _assert_fits(pt, 78, 23)
    assert "…" not in pt.plain
    for field in pt_fields:
        assert field in pt.plain, field

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        en = build_detail_screen(_data(), 78, 23)
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)
    _assert_fits(en, 78, 23)
    assert "…" not in en.plain
    for field in en_fields:
        assert field in en.plain, field


def _standard_data() -> DetailData:
    quote = Quote(
        symbol="BTC",
        name="Bitcoin",
        price=159.0,
        change_24h=5.0,
        change_percent_24h=3.25,
        updated_at=UPDATED,
        source="coingecko",
        volume=1_200_000_000.0,
        day_high=165.0,
        day_low=150.0,
    )
    bars = [
        Bar(
            ts=index * 3600,
            close=100.0 + index,
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=True,
        )
        for index in range(60)
    ]
    return DetailData(
        spec=AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
        quote=quote,
        bars=bars,
        indicators=compute_indicators(bars),
    )


def test_wide_120x40_keeps_full_report_and_period_label():
    text = build_detail_screen(_standard_data(), 118, 39)
    lines = _assert_fits(text, 118, 39)
    plain = text.plain
    assert "…" not in plain
    for field in (
        "Período 60 barras",
        "RELATÓRIO DO ATIVO",
        "RSI(14)",
        "100.0 (sobrecomprado)",
        "EMA(9)",
        "EMA(21)",
        "GAP",
        "MACD sinal",
        "Bollinger méd",
        "ATR%",
        "Vol. 24h",
        "DADOS",
        "não é aconselhamento financeiro",
    ):
        assert field in plain, field
    assert len(lines) == 39
