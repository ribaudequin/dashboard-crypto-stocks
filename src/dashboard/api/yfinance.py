"""Stocks client — Yahoo Finance chart API (free, no key), executed via run_in_executor.

Uses Yahoo Finance v8/finance/chart endpoint which returns JSON with market data.
Symbols are fetched sequentially with a delay to respect free rate limits.
Each symbol uses its own requests Session, properly closed after use.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional

import requests

from dashboard.config import YAHOO_STOCK_SYMBOLS
from dashboard.models import Quote

logger = logging.getLogger(__name__)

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

_MAX_RETRIES = 2
_BACKOFF_BASE_SECONDS = 2.0


def _fetch_one_symbol(symbol: str) -> Quote:
    """Fetch a single stock symbol from Yahoo Finance chart API.

    A new requests.Session is created per symbol and properly closed after use
    to avoid socket leaks.
    """
    session = requests.Session()
    session.headers.update(_YAHOO_HEADERS)

    last_error: Optional[str] = None

    for attempt in range(_MAX_RETRIES + 1):
        try:
            url = _YAHOO_CHART_URL.format(symbol=symbol.upper())
            params = {
                "range": "1d",
                "interval": "1d",
                "includePrePost": "false",
            }
            response = session.get(url, params=params, timeout=10)

            if response.status_code == 401:
                last_error = "Unauthorized — Yahoo requires authentication (crumb/cookies)"
                logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
                if attempt < _MAX_RETRIES:
                    time.sleep(_BACKOFF_BASE_SECONDS * (2 ** attempt))
                continue

            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                wait = float(retry_after) if retry_after else _BACKOFF_BASE_SECONDS * (2 ** attempt)
                last_error = f"Rate limited (429) — retry after {wait:.0f}s"
                logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
                if attempt < _MAX_RETRIES:
                    time.sleep(wait)
                continue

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

            # Yahoo Finance returns change_percent in percentage points (e.g. 2.5 = +2.5%)
            # No additional multiplication needed.
            return Quote(
                symbol=symbol,
                name=name,
                price=float(price) if price is not None else None,
                change_24h=float(change) if change is not None else None,
                change_percent_24h=float(change_percent) if change_percent is not None else None,
                updated_at=datetime.now(timezone.utc),
                source="yfinance",
                error=None if price is not None else "No price data returned",
            )

        except requests.Timeout as exc:
            last_error = f"Timeout: {exc}"
            logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
            if attempt < _MAX_RETRIES:
                time.sleep(_BACKOFF_BASE_SECONDS * (2 ** attempt))
        except requests.RequestError as exc:  # noqa: F821
            last_error = f"Request error: {exc}"
            logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
            if attempt < _MAX_RETRIES:
                time.sleep(_BACKOFF_BASE_SECONDS * (2 ** attempt))
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            logger.error("%s: unexpected error: %s", symbol, exc)
            break

    session.close()

    return Quote(
        symbol=symbol,
        name=symbol,
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="yfinance",
        error=last_error or "Unknown error",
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
