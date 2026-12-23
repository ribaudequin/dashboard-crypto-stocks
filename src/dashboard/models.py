"""Data models for crypto and stock quotes."""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class Quote:
    """A single price quote for an asset."""

    symbol: str
    name: str
    price: Optional[float]
    change_24h: Optional[float]
    change_percent_24h: Optional[float]
    updated_at: Optional[datetime]
    source: str  # "coingecko" or "yfinance"
    error: Optional[str] = None

    @property
    def is_live(self) -> bool:
        return self.price is not None and self.error is None

    @property
    def is_stale(self) -> bool:
        return self.price is not None and self.error is not None

    @property
    def is_offline(self) -> bool:
        return self.price is None and self.error is not None
