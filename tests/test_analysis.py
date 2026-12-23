"""Tests for the composite technical analysis signal."""

from statistics import pstdev

import pytest

from dashboard.analysis import (
    ICON_BUY,
    ICON_HOLD,
    ICON_SELL,
    MIN_HISTORY,
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    atr_percent,
    bollinger,
    compute_indicators,
    ema,
    ema_gap_percent,
    macd,
    rsi,
    technical_signal,
)
from dashboard.series import Bar


def test_ema_constant_series():
    """EMA of a constant series equals that constant."""
    assert ema([5.0] * 10, 9) == pytest.approx(5.0)


def test_ema_rising_series_trails_between_first_and_last():
    """EMA of a rising series is above the first value and below the last."""
    values = [float(i) for i in range(1, 31)]
    result = ema(values, 9)
    assert values[0] < result < values[-1]


def test_rsi_extremes_and_flat():
    """Rising series gives RSI 100, falling gives 0, flat gives 50."""
    assert rsi([float(i) for i in range(1, 20)], 14) == pytest.approx(100.0)
    assert rsi([float(i) for i in range(20, 1, -1)], 14) == pytest.approx(0.0)
    assert rsi([10.0] * 20, 14) == pytest.approx(50.0)


def test_rsi_requires_enough_data():
    """RSI returns None when there are fewer than period + 1 values."""
    assert rsi([1.0] * 14, 14) is None
    assert rsi([], 14) is None


def test_technical_signal_requires_min_history():
    """No signal is produced with less than 21 data points."""
    assert MIN_HISTORY == 21
    assert technical_signal([]) is None
    assert technical_signal([100.0 + i for i in range(20)]) is None


def test_technical_signal_buy_on_rising_series():
    """Strong uptrend gives ▲ COMPRA: +1 EMA, +1 momentum, +1 trend, -1 RSI."""
    history = [100.0 + i * 2.0 for i in range(30)]
    signal = technical_signal(history)
    assert signal is not None
    assert signal.label == SIGNAL_BUY
    assert signal.icon == ICON_BUY
    assert signal.score == 2


def test_technical_signal_sell_on_falling_series():
    """Strong downtrend gives ▼ VENDA: +1 RSI, -1 EMA, -1 momentum, -1 trend."""
    history = [200.0 - i * 2.0 for i in range(30)]
    signal = technical_signal(history)
    assert signal is not None
    assert signal.label == SIGNAL_SELL
    assert signal.icon == ICON_SELL
    assert signal.score == -2


def test_technical_signal_hold_on_flat_series():
    """Flat prices give ■ MANTER with a zero score."""
    signal = technical_signal([100.0] * 25)
    assert signal is not None
    assert signal.label == SIGNAL_HOLD
    assert signal.icon == ICON_HOLD
    assert signal.score == 0


def test_ema_gap_percent_sign_and_guards():
    """Fast EMA above slow gives a positive gap; short/zero series give None."""
    rising = [100.0 + i * 2.0 for i in range(30)]
    falling = [200.0 - i * 2.0 for i in range(30)]
    assert ema_gap_percent(rising) > 0
    assert ema_gap_percent(falling) < 0
    assert ema_gap_percent([100.0] * 25) == pytest.approx(0.0)
    assert ema_gap_percent([100.0] * 20) is None
    assert ema_gap_percent([0.0] * 25) is None


def _bars(closes, *, ohlc=True):
    return [
        Bar(
            ts=i * 900,
            close=float(value),
            high=float(value) + 2.0 if ohlc else None,
            low=float(value) - 1.0 if ohlc else None,
            has_ohlc=ohlc,
            synthetic_ts=False,
        )
        for i, value in enumerate(closes)
    ]


def test_macd_minimum_and_flat_series():
    """MACD needs 34 bars; a flat series gives zero line, signal and histogram."""
    assert macd([100.0] * 33) is None
    result = macd([100.0] * 34)
    assert result is not None
    assert result.macd == pytest.approx(0.0)
    assert result.signal == pytest.approx(0.0)
    assert result.histogram == pytest.approx(0.0)
    assert result.histogram_pct == pytest.approx(0.0)


def test_macd_rising_series_and_normalised_histogram():
    """Rising closes give a positive line, histogram and close-normalised percent."""
    closes = [100.0 + i for i in range(34)]
    result = macd(closes)
    assert result is not None
    assert result.macd > 0
    assert result.histogram == pytest.approx(result.macd - result.signal)
    assert result.histogram_pct == pytest.approx(
        result.histogram / closes[-1] * 100.0
    )
    assert macd(closes, fast=5, slow=10, signal=3) is not None


def test_macd_crosses_below_zero_on_trend_reversal():
    """A rise followed by a fall moves the MACD line and histogram below zero."""
    crossing = [100.0 + i for i in range(20)] + [119.0 - i for i in range(14)]
    result = macd(crossing)
    assert result is not None
    assert result.macd < 0
    assert result.histogram < 0
    assert result.histogram_pct is not None and result.histogram_pct < 0


def test_bollinger_population_bands_and_minimum():
    """Bollinger uses a 20-bar SMA and population standard deviation."""
    closes = [float(i) for i in range(1, 21)]
    result = bollinger(closes)
    expected_mid = sum(closes) / 20
    expected_dev = pstdev(closes)
    assert result is not None
    assert result.mid == pytest.approx(expected_mid)
    assert result.upper == pytest.approx(expected_mid + 2 * expected_dev)
    assert result.lower == pytest.approx(expected_mid - 2 * expected_dev)
    assert bollinger(closes[:19]) is None
    flat = bollinger([10.0] * 20)
    assert flat is not None and flat.upper == flat.lower == flat.mid == 10.0


def test_atr_true_ohlc_and_percent():
    """Complete OHLC gives a true Wilder ATR, not a proxy."""
    result = atr_percent(_bars([100.0] * 15))
    assert result is not None
    assert result.is_proxy is False
    assert result.value_percent == pytest.approx(3.0)  # TR = 102 - 99 each bar


def test_atr_proxy_for_close_only_and_mixed_ohlc():
    """Close-only and mixed/missing OHLC use the close-to-close proxy."""
    closes = [100.0 + i for i in range(15)]
    proxy = atr_percent(_bars(closes, ohlc=False))
    assert proxy is not None
    assert proxy.is_proxy is True
    assert proxy.value_percent == pytest.approx(1.0 / closes[-1] * 100.0)

    mixed = _bars([100.0] * 15)
    mixed[-1] = Bar(
        ts=14 * 900,
        close=100.0,
        high=102.0,
        low=98.0,
        has_ohlc=False,
        synthetic_ts=False,
    )
    proxy = atr_percent(mixed)
    assert proxy is not None
    assert proxy.is_proxy is True
    assert proxy.value_percent == pytest.approx(0.0)


def test_atr_minimum_and_zero_close_guards():
    """ATR needs 15 bars and returns None for a zero close."""
    assert atr_percent(_bars([100.0] * 14)) is None
    assert atr_percent(_bars([0.0] * 15)) is None


def test_compute_indicators_returns_all_indicators_and_guards():
    """Compute all shared indicators; short data returns None fields safely."""
    assert compute_indicators([]).macd is None
    assert compute_indicators([]).bollinger is None
    assert compute_indicators([]).atr is None

    indicators = compute_indicators(_bars([100.0 + i for i in range(34)]))
    assert indicators.signal is not None
    assert indicators.rsi is not None
    assert indicators.ema_gap is not None
    assert indicators.macd is not None
    assert indicators.bollinger is not None
    assert indicators.atr is not None
    assert indicators.atr.is_proxy is False
