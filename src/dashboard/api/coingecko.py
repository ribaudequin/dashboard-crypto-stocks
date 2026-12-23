"""CoinGecko API client — batched single call for all crypto quotes and 7d history."""

import asyncio
import logging
from datetime import datetime, timezone

from dashboard.api.client import CircuitBreakerOpenError, HttpClient
from dashboard.config import (
    COINGECKO_BASE_URL,
    COINGECKO_CRYPTO_IDS,
    COINGECKO_TIMEOUT_SECONDS,
    COINGECKO_VS_CURRENCY,
)
from dashboard.models import Quote

logger = logging.getLogger(__name__)


def _error_quotes(error: str) -> dict[str, Quote]:
    return {
        crypto_id: Quote(
            symbol=crypto_id.upper(),
            name=crypto_id.capitalize(),
            price=None,
            change_24h=None,
            change_percent_24h=None,
            updated_at=None,
            source="coingecko",
            error=error,
        )
        for crypto_id in COINGECKO_CRYPTO_IDS
    }


async def fetch_crypto_quotes(
    client: HttpClient,
) -> tuple[dict[str, Quote], dict[str, list[float]]]:
    """Fetch crypto quotes and 7-day sparkline history in one batched call.

    Uses /coins/markets with sparkline=true, which returns the current price,
    the 24h change percentage and up to 168 hourly prices for the last 7 days
    for every configured coin in a single request.

    Returns (quotes, histories) keyed by crypto id (e.g. "bitcoin").
    On failure, returns quotes with error set and empty histories.
    """
    ids_param = ",".join(COINGECKO_CRYPTO_IDS)
    params = {
        "ids": ids_param,
        "vs_currency": COINGECKO_VS_CURRENCY,  # singular on /coins/markets
        "order": "market_cap_desc",
        "sparkline": "true",
        "price_change_percentage": "24h",
    }

    try:
        data = await client.get_json("/coins/markets", params=params)
    except CircuitBreakerOpenError as exc:
        logger.error("CoinGecko circuit breaker open: %s", exc)
        return _error_quotes(str(exc)), {}
    except Exception as exc:  # noqa: BLE001
        logger.error("CoinGecko request failed: %s", exc)
        return _error_quotes(str(exc)), {}

    # Parse response inside try to catch malformed responses
    try:
        if not isinstance(data, list):
            raise ValueError(f"Unexpected response type: {type(data).__name__}")

        by_id: dict[str, dict] = {}
        for entry in data:
            if isinstance(entry, dict) and entry.get("id") in COINGECKO_CRYPTO_IDS:
                by_id[entry["id"]] = entry

        quotes: dict[str, Quote] = {}
        histories: dict[str, list[float]] = {}
        now = datetime.now(timezone.utc)

        for crypto_id in COINGECKO_CRYPTO_IDS:
            entry = by_id.get(crypto_id)
            if entry is None:
                quotes[crypto_id] = _error_quotes("No data returned")[crypto_id]
                continue

            price = entry.get("current_price")
            change_percent_24h = entry.get("price_change_percentage_24h")
            if change_percent_24h is None:
                change_percent_24h = entry.get("price_change_percentage_24h_in_currency")

            sparkline = entry.get("sparkline_in_7d") or {}
            raw_prices = sparkline.get("price") if isinstance(sparkline, dict) else None
            if isinstance(raw_prices, list):
                histories[crypto_id] = [
                    float(p) for p in raw_prices if isinstance(p, (int, float))
                ]

            # change_24h absolute is not provided by /coins/markets.
            quotes[crypto_id] = Quote(
                symbol=crypto_id.upper(),
                name=crypto_id.capitalize(),
                price=float(price) if price is not None else None,
                change_24h=None,
                change_percent_24h=(
                    float(change_percent_24h) if change_percent_24h is not None else None
                ),
                updated_at=now if price is not None else None,
                source="coingecko",
                error=None if price is not None else "No price data returned",
            )
        return quotes, histories

    except (ValueError, AttributeError, TypeError) as exc:
        logger.error("CoinGecko response parsing failed: %s", exc)
        return _error_quotes(f"Parse error: {exc}"), {}


async def fetch_crypto_quotes_with_delay(
    client: HttpClient,
    delay_seconds: float = 0.5,
) -> tuple[dict[str, Quote], dict[str, list[float]]]:
    """Fetch crypto quotes with a small delay to be gentle on the rate limit."""
    await asyncio.sleep(delay_seconds)
    return await fetch_crypto_quotes(client)
