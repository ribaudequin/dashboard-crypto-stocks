"""Stocks client — Yahoo Finance chart API (free, no key), executed via run_in_executor.

Uses Yahoo Finance v8/finance/chart endpoint which returns JSON with market data.
Symbols are fetched sequentially with a delay to respect free rate limits.
Each symbol uses its own requests Session, always closed after use.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional, Sequence

import requests

from dashboard.api.client import parse_retry_after
from dashboard.config import YAHOO_STOCK_SYMBOLS
from dashboard.models import Quote, finite_floats, to_finite_float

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


def _error_quote(symbol: str, error: str, name: Optional[str] = None) -> Quote:
    return Quote(
        symbol=symbol,
        name=name or symbol,
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="yfinance",
        error=error,
    )


def _fetch_one_symbol(symbol: str, include_history: bool = True) -> tuple[Quote, list[float]]:
    """Fetch a single stock quote plus optional 5-day price history from Yahoo Finance.

    Uses range=5d&interval=15m for history seeding, or range=1d&interval=5m
    when `include_history` is false (meta only). A new requests.Session is
    created per symbol and always closed via try/finally to avoid socket leaks
    on every return path.
    """
    session = requests.Session()
    session.headers.update(_YAHOO_HEADERS)
    last_error: Optional[str] = None

    try:
        for attempt in range(_MAX_RETRIES + 1):
            try:
                url = _YAHOO_CHART_URL.format(symbol=symbol.upper())
                params = {
                    "range": "5d" if include_history else "1d",
                    "interval": "15m" if include_history else "5m",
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
                    retry_after = parse_retry_after(response.headers.get("Retry-After"))
                    wait = (
                        retry_after
                        if retry_after is not None
                        else _BACKOFF_BASE_SECONDS * (2 ** attempt)
                    )
                    last_error = f"Rate limited (429) — retry after {wait:.0f}s"
                    logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
                    if attempt < _MAX_RETRIES:
                        time.sleep(wait)
                    continue

                response.raise_for_status()
                data = response.json()

                result = data.get("chart", {}).get("result", [])
                if not result:
                    return _error_quote(symbol, "No data in response"), []

                meta = result[0].get("meta", {})
                name = meta.get("longName") or meta.get("shortName") or symbol
                price_raw = meta.get("regularMarketPrice")
                change_raw = meta.get("regularMarketChange")
                change_percent_raw = meta.get("regularMarketChangePercent")

                price = to_finite_float(price_raw)
                if price_raw is not None and price is None:
                    return _error_quote(symbol, "invalid price", name), []
                change = to_finite_float(change_raw)
                if change_raw is not None and change is None:
                    return _error_quote(symbol, "invalid change", name), []
                change_percent = to_finite_float(change_percent_raw)
                if change_percent_raw is not None and change_percent is None:
                    return _error_quote(symbol, "invalid change", name), []

                history: list[float] = []
                if include_history:
                    indicators = result[0].get("indicators") or {}
                    quote_series = indicators.get("quote") or []
                    closes = quote_series[0].get("close") if quote_series and isinstance(quote_series[0], dict) else None
                    history = finite_floats(closes)

                # Yahoo Finance returns change_percent in percentage points (e.g. 2.5 = +2.5%).
                quote = Quote(
                    symbol=symbol,
                    name=name,
                    price=price,
                    change_24h=change,
                    change_percent_24h=change_percent,
                    updated_at=datetime.now(timezone.utc),
                    source="yfinance",
                    error=None if price is not None else "No price data returned",
                )
                return quote, history

            except requests.Timeout as exc:
                last_error = f"Timeout: {exc}"
                logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
                if attempt < _MAX_RETRIES:
                    time.sleep(_BACKOFF_BASE_SECONDS * (2 ** attempt))
            except requests.RequestException as exc:
                last_error = f"Request error: {exc}"
                logger.warning("%s: %s (attempt %d/%d)", symbol, last_error, attempt + 1, _MAX_RETRIES + 1)
                if attempt < _MAX_RETRIES:
                    time.sleep(_BACKOFF_BASE_SECONDS * (2 ** attempt))
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                logger.error("%s: unexpected error: %s", symbol, exc)
                break
    finally:
        session.close()

    return _error_quote(symbol, last_error or "Unknown error"), []


async def fetch_stock_quotes(
    symbols: Optional[Sequence[str]] = None,
    delay_seconds: float = 2.0,
    *,
    include_history: bool = True,
) -> tuple[dict[str, Quote], dict[str, list[float]]]:
    """Fetch the requested stock quotes and optional 5-day history sequentially.

    `symbols=None` uses the built-in defaults. Each symbol is fetched
    individually with delay_seconds between calls to respect Yahoo Finance
    free rate limits; no delay runs after the last requested symbol. One
    failing symbol does not abort the remaining symbols.
    """
    requested_symbols = list(YAHOO_STOCK_SYMBOLS if symbols is None else symbols)
    if not requested_symbols:
        return {}, {}

    loop = asyncio.get_running_loop()
    quotes: dict[str, Quote] = {}
    histories: dict[str, list[float]] = {}

    for index, symbol in enumerate(requested_symbols):
        quote, history = await loop.run_in_executor(
            None, _fetch_one_symbol, symbol, include_history
        )
        quotes[symbol] = quote
        if history:
            histories[symbol] = history
        if index < len(requested_symbols) - 1:
            await asyncio.sleep(delay_seconds)

    return quotes, histories
