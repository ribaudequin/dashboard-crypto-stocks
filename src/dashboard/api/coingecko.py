"""CoinGecko API client — batched single call for all crypto quotes."""

import asyncio
from typing import Optional

from dashboard.api.client import CircuitBreakerOpenError, HttpClient
from dashboard.config import (
    COINGECKO_BASE_URL,
    COINGECKO_CRYPTO_IDS,
    COINGECKO_TIMEOUT_SECONDS,
    COINGECKO_VS_CURRENCY,
)
from dashboard.models import Quote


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

    quotes: dict[str, Quote] = {}
    for crypto_id in COINGECKO_CRYPTO_IDS:
        entry = data.get(crypto_id, {})
        price = entry.get(COINGECKO_VS_CURRENCY)
        change_24h = entry.get(f"{COINGECKO_VS_CURRENCY}_24h_change")
        quotes[crypto_id] = Quote(
            symbol=crypto_id.upper(),
            name=crypto_id.capitalize(),
            price=price,
            change_24h=change_24h,
            change_percent_24h=change_24h,
            updated_at=None,
            source="coingecko",
            error=None if price is not None else "No data returned",
        )
    return quotes


async def fetch_crypto_quotes_with_delay(
    client: HttpClient,
    delay_seconds: float = 0.5,
) -> dict[str, Quote]:
    """Fetch crypto quotes with a small delay to be gentle on the rate limit."""
    await asyncio.sleep(delay_seconds)
    return await fetch_crypto_quotes(client)
