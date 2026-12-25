"""CoinGecko API client — batched single call for all crypto quotes and 7d history."""

import logging
import os
from datetime import datetime, timezone
from typing import Optional, Sequence

from dashboard.api.client import CircuitBreakerOpenError, HttpClient
from dashboard.config import COINGECKO_CRYPTO_IDS, COINGECKO_VS_CURRENCY
from dashboard.models import Quote, finite_floats, to_finite_float
from dashboard.series import SOURCE_INTERVALS, PricePoint, PriceSeries

logger = logging.getLogger(__name__)


def coingecko_headers() -> Optional[dict[str, str]]:
    """Return the optional CoinGecko demo API key header from the environment."""
    api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    return {"x-cg-demo-api-key": api_key} if api_key else None


def _error_quote(crypto_id: str, error: str) -> Quote:
    return Quote(
        symbol=crypto_id.upper(),
        name=crypto_id.capitalize(),
        price=None,
        change_24h=None,
        change_percent_24h=None,
        updated_at=None,
        source="coingecko",
        error=error,
        volume=None,
        day_high=None,
        day_low=None,
    )


def _error_quotes(ids: Sequence[str], error: str) -> dict[str, Quote]:
    return {crypto_id: _error_quote(crypto_id, error) for crypto_id in ids}


async def fetch_crypto_quotes(
    client: HttpClient,
    ids: Optional[Sequence[str]] = None,
    *,
    include_history: bool = True,
    now: Optional[datetime] = None,
) -> tuple[dict[str, Quote], dict[str, PriceSeries]]:
    """Fetch crypto quotes and optionally 7-day sparkline history in one call.

    Uses /coins/markets with sparkline=true, which returns up to 168 hourly
    prices for the last 7 days. CoinGecko does not provide timestamps for
    these points: they are mapped to synthetic hourly UTC timestamps ending
    at `now` (or the current UTC time), with ``synthetic_ts=True``.

    `ids=None` uses the built-in defaults. Returns (quotes, histories) keyed
    by crypto id (e.g. "bitcoin"). On failure, returns error quotes for
    exactly the requested ids and empty histories.
    """
    requested_ids = list(COINGECKO_CRYPTO_IDS if ids is None else ids)
    if not requested_ids:
        return {}, {}

    ids_param = ",".join(requested_ids)
    params = {
        "ids": ids_param,
        "vs_currency": COINGECKO_VS_CURRENCY,  # singular on /coins/markets
        "order": "market_cap_desc",
        "sparkline": "true" if include_history else "false",
        "price_change_percentage": "24h",
    }

    try:
        data = await client.get_json(
            "/coins/markets", params=params, headers=coingecko_headers()
        )
    except CircuitBreakerOpenError as exc:
        logger.error("CoinGecko circuit breaker open: %s", exc)
        return _error_quotes(requested_ids, str(exc)), {}
    except Exception as exc:  # noqa: BLE001
        logger.error("CoinGecko request failed: %s", exc)
        return _error_quotes(requested_ids, str(exc)), {}

    if not isinstance(data, list):
        logger.error(
            "CoinGecko response parsing failed: unexpected type %s",
            type(data).__name__,
        )
        return _error_quotes(
            requested_ids, f"Parse error: unexpected response type {type(data).__name__}"
        ), {}

    requested_set = set(requested_ids)
    by_id: dict[str, dict] = {}
    for entry in data:
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("id"), str)
            and entry["id"] in requested_set
        ):
            by_id[entry["id"]] = entry

    quotes: dict[str, Quote] = {}
    histories: dict[str, PriceSeries] = {}
    timestamp = now or datetime.now(timezone.utc)
    base_ts = int(timestamp.timestamp())

    for crypto_id in requested_ids:
        entry = by_id.get(crypto_id)
        if entry is None:
            quotes[crypto_id] = _error_quote(crypto_id, "No data returned")
            continue

        try:
            price_raw = entry.get("current_price")
            price = to_finite_float(price_raw)
            if price_raw is not None and price is None:
                quotes[crypto_id] = _error_quote(crypto_id, "invalid price")
                continue

            change_raw = entry.get("price_change_percentage_24h")
            if change_raw is None:
                change_raw = entry.get("price_change_percentage_24h_in_currency")
            change_percent_24h = to_finite_float(change_raw)
            if change_raw is not None and change_percent_24h is None:
                quotes[crypto_id] = _error_quote(crypto_id, "invalid change")
                continue

            volume = to_finite_float(entry.get("total_volume"))
            day_high = to_finite_float(entry.get("high_24h"))
            day_low = to_finite_float(entry.get("low_24h"))

            if include_history:
                sparkline = entry.get("sparkline_in_7d")
                raw_prices = sparkline.get("price") if isinstance(sparkline, dict) else None
                history = finite_floats(raw_prices)
                if history:
                    count = len(history)
                    points = [
                        PricePoint(
                            ts=base_ts - (count - 1 - index) * SOURCE_INTERVALS["coingecko"],
                            price=value,
                            synthetic_ts=True,
                        )
                        for index, value in enumerate(history)
                    ]
                    histories[crypto_id] = PriceSeries(
                        points=points,
                        interval_seconds=SOURCE_INTERVALS["coingecko"],
                        synthetic_ts=True,
                    )

            # change_24h absolute is not provided by /coins/markets.
            quotes[crypto_id] = Quote(
                symbol=crypto_id.upper(),
                name=crypto_id.capitalize(),
                price=price,
                change_24h=None,
                change_percent_24h=change_percent_24h,
                updated_at=timestamp if price is not None else None,
                source="coingecko",
                error=None if price is not None else "No price data returned",
                volume=volume,
                day_high=day_high,
                day_low=day_low,
            )
        except Exception as exc:  # noqa: BLE001 - isolate malformed entries
            logger.error("CoinGecko parsing failed for %s: %s", crypto_id, exc)
            quotes[crypto_id] = _error_quote(crypto_id, f"Parse error: {exc}")

    return quotes, histories
