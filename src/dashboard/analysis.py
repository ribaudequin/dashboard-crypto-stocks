"""Technical analysis signal from price history.

Composite score (informational only, not financial advice):
- RSI(14): below 30 = +1, above 70 = -1
- EMA(9) vs EMA(21): fast above slow = +1, below = -1
- Momentum: price change over the last 20% of the history window
- Trend: last price vs first price of the window

Score >= +2 = COMPRA, <= -2 = VENDA, otherwise MANTER.
"""

import math
from dataclasses import dataclass
from statistics import pstdev
from typing import Any, Sequence

from dashboard.i18n import t

RSI_PERIOD = 14
EMA_FAST = 9
EMA_SLOW = 21
SIGNAL_WINDOW = EMA_SLOW
MIN_HISTORY = SIGNAL_WINDOW  # also >= RSI_PERIOD + 1, so RSI is always defined

SIGNAL_BUY = "COMPRA"
SIGNAL_SELL = "VENDA"
SIGNAL_HOLD = "MANTER"

ICON_BUY = "▲"
ICON_SELL = "▼"
ICON_HOLD = "■"

RSI_OVERSOLD = 30.0
RSI_OVERBOUGHT = 70.0
SCORE_THRESHOLD = 2

MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
MACD_MIN_HISTORY = MACD_SLOW + MACD_SIGNAL - 1  # 34
BOLLINGER_PERIOD = 20
BOLLINGER_STDDEV = 2.0
BOLLINGER_MIN_HISTORY = BOLLINGER_PERIOD
ATR_PERIOD = 14
ATR_MIN_HISTORY = ATR_PERIOD + 1  # 15


@dataclass(frozen=True)
class TechnicalSignal:
    """Composite technical analysis result for one asset."""

    label: str
    icon: str
    score: int
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class MacdResult:
    """MACD line, signal line and histogram for the canonical window."""

    macd: float
    signal: float
    histogram: float
    histogram_pct: float | None


@dataclass(frozen=True)
class Bollinger:
    """Bollinger middle, upper and lower bands."""

    mid: float
    upper: float
    lower: float


@dataclass(frozen=True)
class AtrResult:
    """ATR as a percent of close, with whether OHLC was available."""

    value_percent: float
    is_proxy: bool


@dataclass(frozen=True)
class IndicatorSet:
    """Indicators shared by the table, cards, detail view and alerts."""

    signal: TechnicalSignal | None = None
    rsi: float | None = None
    ema_gap: float | None = None
    macd: MacdResult | None = None
    bollinger: Bollinger | None = None
    atr: AtrResult | None = None


def _ema_series(values: list[float], period: int) -> list[float]:
    """EMA values for each input point, seeded with the first value."""
    multiplier = 2.0 / (period + 1)
    result = values[0]
    series = [result]
    for value in values[1:]:
        result = value * multiplier + result * (1.0 - multiplier)
        series.append(result)
    return series


def ema(values: list[float], period: int) -> float:
    """Exponential moving average, seeded with the first value."""
    return _ema_series(values, period)[-1]


def rsi(values: list[float], period: int = RSI_PERIOD) -> float | None:
    """Simple RSI over the last `period` price changes, or None if too short."""
    if len(values) < period + 1:
        return None
    deltas = [
        values[i] - values[i - 1]
        for i in range(len(values) - period, len(values))
    ]
    avg_gain = sum(d for d in deltas if d > 0) / period
    avg_loss = sum(-d for d in deltas if d < 0) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _sign(value: float) -> int:
    """Return +1 for positive, -1 for negative, 0 for zero."""
    return (value > 0) - (value < 0)


def ema_gap_percent(history: list[float]) -> float | None:
    """Percent distance of the fast EMA above/below the slow EMA."""
    if len(history) < MIN_HISTORY:
        return None
    slow = ema(history, EMA_SLOW)
    if slow == 0:
        return None
    return (ema(history, EMA_FAST) - slow) / slow * 100.0


def technical_signal(history: list[float]) -> TechnicalSignal | None:
    """Compute the composite buy/sell/hold signal, or None with too little data.

    Only the last SIGNAL_WINDOW (21) prices are used so the score is stable
    across the table, cards, detail view, alerts and backtest.
    """
    if len(history) < MIN_HISTORY:
        return None
    window = history[-SIGNAL_WINDOW:]

    rsi_value = rsi(window, RSI_PERIOD)
    score = 0
    reasons: list[str] = []
    if rsi_value < RSI_OVERSOLD:
        rsi_contrib = 1
    elif rsi_value > RSI_OVERBOUGHT:
        rsi_contrib = -1
    else:
        rsi_contrib = 0
    score += rsi_contrib
    reasons.append(f"RSI {rsi_value:.1f}:{rsi_contrib:+d}")

    ema_contrib = _sign(ema(window, EMA_FAST) - ema(window, EMA_SLOW))
    score += ema_contrib
    reasons.append(f"EMA:{ema_contrib:+d}")

    lookback = max(1, len(window) // 5)
    base = window[-1 - lookback]
    momentum_contrib = _sign((window[-1] - base) / base) if base else 0
    score += momentum_contrib
    reasons.append(f"Momentum:{momentum_contrib:+d}")

    trend_contrib = _sign(window[-1] - window[0])
    score += trend_contrib
    reasons.append(t("reason_trend", value=trend_contrib))

    if score >= SCORE_THRESHOLD:
        label, icon = SIGNAL_BUY, ICON_BUY
    elif score <= -SCORE_THRESHOLD:
        label, icon = SIGNAL_SELL, ICON_SELL
    else:
        label, icon = SIGNAL_HOLD, ICON_HOLD

    return TechnicalSignal(
        label=label, icon=icon, score=score, reasons=tuple(reasons)
    )


def _closes(bars: Sequence[Any]) -> list[float]:
    """Return closes from canonical bars (or plain numbers for compatibility)."""
    closes: list[float] = []
    for item in bars:
        value = getattr(item, "close", item)
        closes.append(float(value))
    return closes


def macd(
    bars: Sequence[Any],
    fast: int = MACD_FAST,
    slow: int = MACD_SLOW,
    signal: int = MACD_SIGNAL,
) -> MacdResult | None:
    """MACD over the last 34 bars, or None below that minimum.

    EMA12/EMA26 are seeded with the first close in the window. The signal
    line is EMA9 over the MACD values, seeded with the first MACD value.
    The histogram is normalised by the latest close for table display.
    """
    required = slow + signal - 1
    if len(bars) < required:
        return None
    window = _closes(bars[-required:])
    fast_values = _ema_series(window, fast)
    slow_values = _ema_series(window, slow)
    macd_values = [f - s for f, s in zip(fast_values, slow_values)]
    signal_values = _ema_series(macd_values, signal)
    line = macd_values[-1]
    signal_line = signal_values[-1]
    histogram = line - signal_line
    histogram_pct = None
    if window[-1] != 0:
        histogram_pct = histogram / window[-1] * 100.0
    return MacdResult(
        macd=line,
        signal=signal_line,
        histogram=histogram,
        histogram_pct=histogram_pct,
    )


def bollinger(
    bars: Sequence[Any],
    period: int = BOLLINGER_PERIOD,
    k: float = BOLLINGER_STDDEV,
) -> Bollinger | None:
    """Bollinger bands with population standard deviation, or None if short."""
    if len(bars) < period:
        return None
    window = _closes(bars[-period:])
    mid = sum(window) / period
    deviation = pstdev(window)
    return Bollinger(mid=mid, upper=mid + k * deviation, lower=mid - k * deviation)


def _has_true_range(item: Any) -> bool:
    """Whether one item has finite OHLC values for a true ATR bar."""
    if not getattr(item, "has_ohlc", False):
        return False
    high = getattr(item, "high", None)
    low = getattr(item, "low", None)
    return (
        high is not None
        and low is not None
        and math.isfinite(high)
        and math.isfinite(low)
    )


def atr_percent(
    bars: Sequence[Any], period: int = ATR_PERIOD
) -> AtrResult | None:
    """Wilder ATR percent, or a close-to-close proxy when OHLC is incomplete."""
    required = period + 1
    if len(bars) < required:
        return None
    window = bars[-required:]
    closes = _closes(window)
    if not closes or not math.isfinite(closes[-1]) or closes[-1] == 0:
        return None

    if all(_has_true_range(item) for item in window):
        ranges: list[float] = []
        for index in range(1, required):
            high = float(window[index].high)
            low = float(window[index].low)
            previous_close = closes[index - 1]
            ranges.append(
                max(
                    high - low,
                    abs(high - previous_close),
                    abs(low - previous_close),
                )
            )
        atr = sum(ranges) / period
        is_proxy = False
    else:
        changes = [
            abs(closes[index] - closes[index - 1])
            for index in range(1, required)
        ]
        atr = sum(changes) / period
        is_proxy = True

    return AtrResult(value_percent=atr / closes[-1] * 100.0, is_proxy=is_proxy)


def compute_indicators(bars: Sequence[Any]) -> IndicatorSet:
    """Compute the shared indicator set from canonical bars without raising."""
    closes = _closes(bars)
    return IndicatorSet(
        signal=technical_signal(closes),
        rsi=rsi(closes),
        ema_gap=ema_gap_percent(closes),
        macd=macd(bars),
        bollinger=bollinger(bars),
        atr=atr_percent(bars),
    )
