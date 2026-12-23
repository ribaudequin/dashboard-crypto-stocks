"""Stocks client — Yahoo Finance chart API (free, no key), executed via run_in_executor.

Uses Yahoo Finance v8/finance/chart endpoint which returns JSON with market data.
Symbols are fetched sequentially with a delay to respect free rate limits.
"""

import asyncio
import time
from datetime import datetime, timezone
from typing import Optional

import requests

from dashboard.config import YAHOO_STOCK_SYMBOLS
from dashboard.models import Quote

_YAHOO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

_YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


def _fetch_one_symbol(symbol: str) -> Quote:
    """Fetch a single stock symbol from Yahoo Finance chart API."""
    try:
        session = requests.Session()
        session.headers.update(_YAHOO_HEADERS)

        url = _YAHOO_CHART_URL.format(symbol=symbol.upper())
        params = {
            "range": "1d",
            "interval": "1m",
            "includePrePost": "false",
        }
        response = session.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()

        result = data.get("chart", {}).get("result", [])
        if not result:
            return Quote(
                symbol=symbol,
                name=symbol,
                price=None,
                change_24h=None,
                change_percent_24h=None,
                updated_at=None,
                source="yfinance",
                error="No data in response",
            )

        meta = result[0].get("meta", {})
        price = meta.get("regularMarketPrice")
        change = meta.get("regularMarketChange")
        change_percent = meta.get("regularMarketChangePercent")
        name = meta.get("longName") or meta.get("shortName") or symbol

        # Yahoo Finance returns change_percent as a decimal (e.g. 0.078 = 7.8%).
        # Convert to percentage points for consistency with CoinGecko.
        if change_percent is not None:
            change_percent = float(change_percent) * 100.0
        if change is not None:
            change = float(change)

        return Quote(
            symbol=symbol,
            name=name,
            price=float(price) if price is not None else None,
            change_24h=change,
            change_percent_24h=change_percent,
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
    delay_seconds: float = 2.0,
) -> dict[str, Quote]:
    """Fetch all configured stock quotes sequentially via run_in_executor.

    Each symbol is fetched individually with delay_seconds between calls
    to respect Yahoo Finance free rate limits.
    """
    loop = asyncio.get_running_loop()
    quotes: dict[str, Quote] = {}

    for symbol in YAHOO_STOCK_SYMBOLS:
        quote = await loop.run_in_executor(None, _fetch_one_symbol, symbol)
        quotes[symbol] = quote
        if symbol != YAHOO_STOCK_SYMBOLS[-1]:
            await asyncio.sleep(delay_seconds)

    return quotes
