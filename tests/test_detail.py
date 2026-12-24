"""Tests for the asset detail panel text builder."""

from datetime import datetime, timezone

from dashboard.analysis import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    compute_indicators,
    technical_signal,
)
from dashboard.models import Quote
from dashboard.series import Bar
from dashboard.service import DetailData
from dashboard.watchlist import AssetSpec
from dashboard.widgets import build_detail_text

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


def _data(*, spec=None, quote=None, closes=None, ohlc=False):
    bars = _bars(
        closes if closes is not None else [100.0 + i for i in range(60)],
        ohlc=ohlc,
    )
    return DetailData(
        spec=spec or AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
        quote=quote or _quote(),
        bars=bars,
        indicators=compute_indicators(bars),
    )


def test_detail_text_contains_all_fields_and_reasons():
    data = _data()
    text = build_detail_text(data, 120)
    lines = text.plain.splitlines()

    assert len(lines) == 10
    assert all(len(line) <= 120 for line in lines)
    plain = text.plain
    assert "BTC" in plain and "Bitcoin" in plain
    assert "CoinGecko" in plain and "live" in plain and "14:23:05" in plain
    assert "$159.00" in plain and "+3.25%" in plain and "+5.00" in plain
    assert SIGNAL_BUY in plain and "(+2)" in plain
    assert "RSI 100.0:-1" in plain
    assert "EMA:+1" in plain and "Momentum:+1" in plain and "Tendência:+1" in plain
    assert "RSI(14)" in plain and "EMA(9)" in plain and "EMA(21)" in plain
    assert "GAP" in plain
    assert "MACD" in plain and "sinal" in plain and "hist" in plain
    assert "Bollinger mid" in plain and "upper" in plain and "lower" in plain
    assert "ATR% (proxy)" in plain
    assert "Vol. 24h" in plain and "1.2B" in plain
    assert "Máx/Mín 24h" in plain and "$165.00 / $150.00" in plain
    assert "min $100.00 · max $159.00" in plain
    assert "not financial advice" in lines[-1]
    assert any(
        ch in line for line in lines for ch in "▁▂▃▄▅▆▇█"
    )


def test_detail_text_source_aware_labels_for_stocks():
    spec = AssetSpec("NVDA", "stock", "NVDA", "NVIDIA")
    quote = _quote("NVDA", "NVIDIA", 200.0, source="yfinance")
    text = build_detail_text(_data(spec=spec, quote=quote), 120).plain

    assert "NVDA" in text and "NVIDIA" in text
    assert "Yahoo" in text
    assert "Vol. dia" in text and "Máx/Mín dia" in text
    assert "Vol. 24h" not in text
    assert "Máx/Mín 24h" not in text
    assert "CoinGecko" not in text


def test_detail_text_true_atr_label_with_ohlc():
    text = build_detail_text(_data(ohlc=True), 120).plain
    assert "ATR% " in text
    assert "ATR% (proxy)" not in text


def test_detail_text_missing_indicators_show_dashes():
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
    data = _data(quote=quote, closes=[1.0, 2.0, 3.0, 4.0, 5.0])
    text = build_detail_text(data, 120)
    plain = text.plain
    lines = plain.splitlines()

    assert len(lines) == 10
    assert "offline" in plain
    assert "N/D" not in plain
    assert "Sinal —" in plain
    assert "RSI(14) —" in plain
    assert "EMA(9) —" in plain and "EMA(21) —" in plain
    assert "GAP —" in plain
    assert "MACD — · sinal — · hist — (—)" in plain
    assert "Bollinger mid — · upper — · lower —" in plain
    assert "ATR% —" in plain
    assert "Vol. 24h —" in plain
    assert "Máx/Mín 24h — / —" in plain
    assert "not financial advice" in lines[-1]

    empty = DetailData(
        spec=None,
        quote=None,
        bars=[],
        indicators=compute_indicators([]),
    )
    empty_text = build_detail_text(empty, 80)
    assert len(empty_text.plain.splitlines()) == 10
    assert "min — · max —" in empty_text.plain
    assert "not financial advice" in empty_text.plain


def test_detail_sparkline_width_and_line_widths():
    data = _data()
    for width in (80, 100, 120, 140):
        lines = build_detail_text(data, width).plain.splitlines()
        assert len(lines) == 10
        assert all(len(line) <= width for line in lines)
        spark_line = lines[8]
        spark, separator, _suffix = spark_line.partition("  min ")
        assert separator == "  min "
        assert 40 <= len(spark) <= 60
        if width >= 100:
            assert len(spark) == 60

    narrow = build_detail_text(data, 40).plain.splitlines()
    assert len(narrow) == 10
    assert all(len(line) <= 40 for line in narrow)


def test_detail_text_custom_spec_and_short_history():
    spec = AssetSpec("custom", "crypto", "LONGTICKER", "Very Long Custom Name")
    quote = _quote("LONGTICKER", "Very Long Custom Name", 130.0)
    bars = _bars([100.0 + i for i in range(30)])
    data = DetailData(
        spec=spec,
        quote=quote,
        bars=bars,
        indicators=compute_indicators(bars),
    )
    lines = build_detail_text(data, 80).plain.splitlines()

    assert len(lines) == 10
    assert all(len(line) <= 80 for line in lines)
    plain = "\n".join(lines)
    assert "LONGTICKER" in plain
    assert "Very Long" in plain
    assert "MACD — · sinal — · hist — (—)" in plain
    assert "Bollinger mid $" in plain
    assert "Sinal" in plain and "COMPRA" in plain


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
