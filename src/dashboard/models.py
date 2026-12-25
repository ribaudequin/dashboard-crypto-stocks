"""Data models for crypto and stock quotes."""

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


def to_finite_float(value: object) -> Optional[float]:
    """Convert a raw numeric value to a finite float, or None if invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def finite_floats(values: object) -> list[float]:
    """Extract finite numeric values from a raw JSON list."""
    if not isinstance(values, list):
        return []
    result: list[float] = []
    for value in values:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = to_finite_float(value)
            if number is not None:
                result.append(number)
    return result


@dataclass
class Quote:
    """A single price quote for an asset.

    CoinGecko volume/day_high/day_low are rolling 24 h values
    (total_volume/high_24h/low_24h). Yahoo values are regular-session day
    values (regularMarketVolume/regularMarketDayHigh/regularMarketDayLow),
    excluding pre/post market activity.
    """

    symbol: str
    name: str
    price: Optional[float]
    change_24h: Optional[float]
    change_percent_24h: Optional[float]
    updated_at: Optional[datetime]
    source: str  # "coingecko" or "yfinance"
    error: Optional[str] = None
    volume: Optional[float] = None
    day_high: Optional[float] = None
    day_low: Optional[float] = None
    cached: bool = False

    @property
    def is_live(self) -> bool:
        return self.price is not None and self.error is None and not self.cached

    @property
    def is_stale(self) -> bool:
        return self.price is not None and (self.error is not None or self.cached)

    @property
    def is_offline(self) -> bool:
        return self.price is None and self.error is not None
