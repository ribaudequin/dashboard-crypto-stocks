"""Yahoo Finance client — executed via run_in_executor to avoid blocking the UI."""

import asyncio
from datetime import datetime, timezone
from typing import Optional

import yfinance as yf

from dashboard.config import YAHOO_STOCK_SYMBOLS
from dashboard.models import Quote


def _fetch_one_symbol(symbol: str) -> Quote:
    """Fetch a single stock symbol synchronously (runs in executor)."""
    try:
        ticker = yf.Ticker(symbol)
        info = ticker.info or {}
        fast_info = ticker.fast_info or {}

        price = fast_info.get("last_price") or info.get("regularMarketPrice")
        change = fast_info.get("regular_market_change") or info.get("regularMarketChange")
        change_percent = (
            fast_info.get("regular_market_change_percent")
            or info.get("regularMarketChangePercent")
        )

        return Quote(
            symbol=symbol,
            name=info.get("shortName") or info.get("longName") or symbol,
            price=float(price) if price is not None else None,
            change_24h=float(change) if change is not None else None,
            change_percent_24h=float(change_percent) if change_percent is not None else None,
            updated_at=datetime.now(timezone.utc),
            source="yfinance",
            error=None if price is not None else "No price data returned",
        )
    except Exception as exc:  # noqa: BLE001
        return Quote(
            symbol=symbol,
            name=symbol,
            price=None,
            change_24h=None,
            change_percent_24h=None,
            updated_at=None,
            source="yfinance",
            error=str(exc),
        )


async def fetch_stock_quotes(
    delay_seconds: float = 1.0,
) -> dict[str, Quote]:
    """Fetch all configured stock quotes sequentially via run_in_executor.

    Each call is spaced by delay_seconds to respect Yahoo Finance limits.
    """
    loop = asyncio.get_running_loop()
    quotes: dict[str, Quote] = {}

    for symbol in YAHOO_STOCK_SYMBOLS:
        quote = await loop.run_in_executor(None, _fetch_one_symbol, symbol)
        quotes[symbol] = quote
        if symbol != YAHOO_STOCK_SYMBOLS[-1]:
            await asyncio.sleep(delay_seconds)

    return quotes
