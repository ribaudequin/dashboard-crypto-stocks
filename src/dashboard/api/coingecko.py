"""CoinGecko API client — batched single call for all crypto quotes."""

import asyncio
import logging
from typing import Optional

from dashboard.api.client import CircuitBreakerOpenError, HttpClient
from dashboard.config import (
    COINGECKO_BASE_URL,
    COINGECKO_CRYPTO_IDS,
    COINGECKO_TIMEOUT_SECONDS,
    COINGECKO_VS_CURRENCY,
)
from dashboard.models import Quote

logger = logging.getLogger(__name__)


async def fetch_crypto_quotes(
    client: HttpClient,
) -> dict[str, Quote]:
    """Fetch all configured crypto quotes in a single batched CoinGecko call.

    Returns a dict keyed by crypto id (e.g. "bitcoin") with Quote objects.
    On failure, returns quotes with error set and price None.
    """
    ids_param = ",".join(COINGECKO_CRYPTO_IDS)
    params = {
        "ids": ids_param,
        "vs_currencies": COINGECKO_VS_CURRENCY,
        "include_24hr_change": "true",
    }

    try:
        data = await client.get_json(
            "/simple/price", params=params
        )
    except CircuitBreakerOpenError as exc:
        logger.error("CoinGecko circuit breaker open: %s", exc)
        return {
            crypto_id: Quote(
                symbol=crypto_id.upper(),
                name=crypto_id.capitalize(),
                price=None,
                change_24h=None,
                change_percent_24h=None,
                updated_at=None,
                source="coingecko",
                error=str(exc),
            )
            for crypto_id in COINGECKO_CRYPTO_IDS
        }
    except Exception as exc:  # noqa: BLE001
        logger.error("CoinGecko request failed: %s", exc)
        return {
            crypto_id: Quote(
                symbol=crypto_id.upper(),
                name=crypto_id.capitalize(),
                price=None,
                change_24h=None,
                change_percent_24h=None,
                updated_at=None,
                source="coingecko",
                error=str(exc),
            )
            for crypto_id in COINGECKO_CRYPTO_IDS
        }

    # Parse response inside try to catch malformed responses
    try:
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected response type: {type(data).__name__}")

        quotes: dict[str, Quote] = {}
        for crypto_id in COINGECKO_CRYPTO_IDS:
            entry = data.get(crypto_id, {})
            if not isinstance(entry, dict):
                quotes[crypto_id] = Quote(
                    symbol=crypto_id.upper(),
                    name=crypto_id.capitalize(),
                    price=None,
                    change_24h=None,
                    change_percent_24h=None,
                    updated_at=None,
                    source="coingecko",
                    error="Malformed entry in response",
                )
                continue

            price = entry.get(COINGECKO_VS_CURRENCY)
            change_percent_24h = entry.get(f"{COINGECKO_VS_CURRENCY}_24h_change")

            # change_24h absolute is NOT provided by simple/price endpoint — leave as None.
            # Only change_percent_24h is available from CoinGecko.
            quotes[crypto_id] = Quote(
                symbol=crypto_id.upper(),
                name=crypto_id.capitalize(),
                price=float(price) if price is not None else None,
                change_24h=None,
                change_percent_24h=float(change_percent_24h) if change_percent_24h is not None else None,
                updated_at=None,
                source="coingecko",
                error=None if price is not None else "No price data returned",
            )
        return quotes

    except (ValueError, AttributeError, TypeError) as exc:
        logger.error("CoinGecko response parsing failed: %s", exc)
        return {
            crypto_id: Quote(
                symbol=crypto_id.upper(),
                name=crypto_id.capitalize(),
                price=None,
                change_24h=None,
                change_percent_24h=None,
                updated_at=None,
                source="coingecko",
                error=f"Parse error: {exc}",
            )
            for crypto_id in COINGECKO_CRYPTO_IDS
        }


async def fetch_crypto_quotes_with_delay(
    client: HttpClient,
    delay_seconds: float = 0.5,
) -> dict[str, Quote]:
    """Fetch crypto quotes with a small delay to be gentle on the rate limit."""
    await asyncio.sleep(delay_seconds)
    return await fetch_crypto_quotes(client)
