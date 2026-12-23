"""Technical analysis signal from price history.

Composite score (informational only, not financial advice):
- RSI(14): below 30 = +1, above 70 = -1
- EMA(9) vs EMA(21): fast above slow = +1, below = -1
- Momentum: price change over the last 20% of the history window
- Trend: last price vs first price of the window

Score >= +2 = COMPRA, <= -2 = VENDA, otherwise MANTER.
"""

from dataclasses import dataclass
from typing import Optional

RSI_PERIOD = 14
EMA_FAST = 9
EMA_SLOW = 21
MIN_HISTORY = EMA_SLOW  # also >= RSI_PERIOD + 1, so RSI is always defined

SIGNAL_BUY = "COMPRA"
SIGNAL_SELL = "VENDA"
SIGNAL_HOLD = "MANTER"

ICON_BUY = "▲"
ICON_SELL = "▼"
ICON_HOLD = "■"

RSI_OVERSOLD = 30.0
RSI_OVERBOUGHT = 70.0
SCORE_THRESHOLD = 2


@dataclass(frozen=True)
class TechnicalSignal:
    """Composite technical analysis result for one asset."""

    label: str
    icon: str
    score: int


def ema(values: list[float], period: int) -> float:
    """Exponential moving average, seeded with the first value."""
    multiplier = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = value * multiplier + result * (1.0 - multiplier)
    return result


def rsi(values: list[float], period: int = RSI_PERIOD) -> Optional[float]:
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


def ema_gap_percent(history: list[float]) -> Optional[float]:
    """Percent distance of the fast EMA above/below the slow EMA."""
    if len(history) < MIN_HISTORY:
        return None
    slow = ema(history, EMA_SLOW)
    if slow == 0:
        return None
    return (ema(history, EMA_FAST) - slow) / slow * 100.0


def technical_signal(history: list[float]) -> Optional[TechnicalSignal]:
    """Compute the composite buy/sell/hold signal, or None with too little data."""
    if len(history) < MIN_HISTORY:
        return None

    rsi_value = rsi(history, RSI_PERIOD)
    score = 0
    if rsi_value < RSI_OVERSOLD:
        score += 1
    elif rsi_value > RSI_OVERBOUGHT:
        score -= 1

    score += _sign(ema(history, EMA_FAST) - ema(history, EMA_SLOW))

    lookback = max(1, len(history) // 5)
    base = history[-1 - lookback]
    if base:
        score += _sign((history[-1] - base) / base)

    score += _sign(history[-1] - history[0])

    if score >= SCORE_THRESHOLD:
        label, icon = SIGNAL_BUY, ICON_BUY
    elif score <= -SCORE_THRESHOLD:
        label, icon = SIGNAL_SELL, ICON_SELL
    else:
        label, icon = SIGNAL_HOLD, ICON_HOLD

    return TechnicalSignal(label=label, icon=icon, score=score)
