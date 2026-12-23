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
from dashboard.models import Quote, to_finite_float
from dashboard.series import SOURCE_INTERVALS, PricePoint, PriceSeries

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


def _empty_series() -> PriceSeries:
    return PriceSeries(
        points=[],
        interval_seconds=SOURCE_INTERVALS["yfinance"],
        synthetic_ts=False,
    )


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
        volume=None,
        day_high=None,
        day_low=None,
    )


def _parse_yahoo_series(entry: dict) -> PriceSeries:
    """Parse Yahoo timestamp/close/high/low arrays with index alignment.

    Entries with a missing/non-finite close are skipped, while high/low keep
    the same index as their close. High and low are left as None when absent
    or non-finite; canonical resampling decides whether a bar has OHLC.
    """
    timestamps = entry.get("timestamp")
    indicators = entry.get("indicators") or {}
    quote_series = indicators.get("quote") or []
    block = (
        quote_series[0]
        if quote_series and isinstance(quote_series[0], dict)
        else {}
    )
    closes = block.get("close")
    highs = block.get("high")
    lows = block.get("low")
    if not isinstance(timestamps, list) or not isinstance(closes, list):
        return _empty_series()

    points: list[PricePoint] = []
    for index in range(min(len(timestamps), len(closes))):
        raw_ts = timestamps[index]
        if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
            continue
        ts_value = to_finite_float(raw_ts)
        if ts_value is None:
            continue
        price = to_finite_float(closes[index])
        if price is None:
            continue
        high = (
            to_finite_float(highs[index])
            if isinstance(highs, list) and index < len(highs)
            else None
        )
        low = (
            to_finite_float(lows[index])
            if isinstance(lows, list) and index < len(lows)
            else None
        )
        points.append(
            PricePoint(
                ts=int(ts_value),
                price=price,
                high=high,
                low=low,
                synthetic_ts=False,
            )
        )
    return PriceSeries(
        points=points,
        interval_seconds=SOURCE_INTERVALS["yfinance"],
        synthetic_ts=False,
    )


def _fetch_one_symbol(symbol: str, include_history: bool = True) -> tuple[Quote, PriceSeries]:
    """Fetch a single stock quote plus optional 5-day price history from Yahoo Finance.

    Uses range=5d&interval=15m for history seeding, or range=1d&interval=5m
    when `include_history` is false (meta only). History uses Yahoo's real
    timestamps aligned by index with close/high/low. A new requests.Session
    is created per symbol and always closed via try/finally to avoid socket
    leaks on every return path.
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
                    return _error_quote(symbol, "No data in response"), _empty_series()

                entry = result[0]
                meta = entry.get("meta", {})
                name = meta.get("longName") or meta.get("shortName") or symbol
                price_raw = meta.get("regularMarketPrice")
                change_raw = meta.get("regularMarketChange")
                change_percent_raw = meta.get("regularMarketChangePercent")
                volume = to_finite_float(meta.get("regularMarketVolume"))
                day_high = to_finite_float(meta.get("regularMarketDayHigh"))
                day_low = to_finite_float(meta.get("regularMarketDayLow"))

                price = to_finite_float(price_raw)
                if price_raw is not None and price is None:
                    return _error_quote(symbol, "invalid price", name), _empty_series()
                change = to_finite_float(change_raw)
                if change_raw is not None and change is None:
                    return _error_quote(symbol, "invalid change", name), _empty_series()
                change_percent = to_finite_float(change_percent_raw)
                if change_percent_raw is not None and change_percent is None:
                    return _error_quote(symbol, "invalid change", name), _empty_series()

                history = (
                    _parse_yahoo_series(entry) if include_history else _empty_series()
                )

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
                    volume=volume,
                    day_high=day_high,
                    day_low=day_low,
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

    return _error_quote(symbol, last_error or "Unknown error"), _empty_series()


async def fetch_stock_quotes(
    symbols: Optional[Sequence[str]] = None,
    delay_seconds: float = 2.0,
    *,
    include_history: bool = True,
) -> tuple[dict[str, Quote], dict[str, PriceSeries]]:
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
    histories: dict[str, PriceSeries] = {}

    for index, symbol in enumerate(requested_symbols):
        quote, history = await loop.run_in_executor(
            None, _fetch_one_symbol, symbol, include_history
        )
        quotes[symbol] = quote
        if history.points:
            histories[symbol] = history
        if index < len(requested_symbols) - 1:
            await asyncio.sleep(delay_seconds)

    return quotes, histories
