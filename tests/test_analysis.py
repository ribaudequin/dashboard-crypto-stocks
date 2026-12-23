"""Tests for the composite technical analysis signal."""

import pytest

from dashboard.analysis import (
    ICON_BUY,
    ICON_HOLD,
    ICON_SELL,
    MIN_HISTORY,
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    ema,
    ema_gap_percent,
    rsi,
    technical_signal,
)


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
