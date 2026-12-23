"""Service layer: orchestrate refresh, cache last known values, per-asset error state."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from dashboard.api.coingecko import fetch_crypto_quotes
from dashboard.api.yfinance import fetch_stock_quotes
from dashboard.config import (
    COINGECKO_BASE_URL,
    HTTP_TIMEOUT_SECONDS,
    MAX_RETRIES,
    BACKOFF_BASE_SECONDS,
    CIRCUIT_BREAKER_THRESHOLD,
    CIRCUIT_BREAKER_RESET_SECONDS,
    YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS,
)
from dashboard.models import Quote
from dashboard.watchlist import AssetSpec, Watchlist, default_watchlist

MAX_PRICE_HISTORY = 60  # keep last 60 price samples per asset
SEED_HISTORY_POINTS = 20  # historical points kept for the sparkline
REFRESH_CYCLE_TIMEOUT_SECONDS = 120  # watchdog: abort cycle if it takes longer

logger = logging.getLogger(__name__)


@dataclass
class AssetState:
    """Tracks the live state of a single asset."""

    quote: Quote
    last_successful_update: Optional[float] = None  # monotonic timestamp
    consecutive_failures: int = 0
    price_history: list[float] = field(default_factory=list)


@dataclass
class ServiceState:
    """Holds all asset states and refresh coordination."""

    assets: dict[str, AssetState] = field(default_factory=dict)
    _last_cycle_start: Optional[float] = None
    _last_cycle_end: Optional[float] = None
    _cycle_in_progress: bool = False


def _downsample(values: list[float], target: int) -> list[float]:
    """Reduce a price series to `target` evenly spaced points (keeps endpoints)."""
    if len(values) <= target:
        return list(values)
    if target <= 1:
        return [values[-1]]
    step = (len(values) - 1) / (target - 1)
    return [values[round(i * step)] for i in range(target)]


class DashboardService:
    """Orchestrates data refresh across CoinGecko and Yahoo Finance."""

    def __init__(self, watchlist: Optional[Watchlist] = None) -> None:
        self._state = ServiceState()
        self._lock = asyncio.Lock()
        self._http_client = None  # set in start()
        self._watchlist = watchlist or default_watchlist()
        self._cycle_done = asyncio.Event()
        self._cycle_done.set()

    @property
    def watchlist(self) -> Watchlist:
        """Return the active watchlist."""
        return self._watchlist

    def _apply_spec_metadata(self, spec: Optional[AssetSpec], quote: Quote) -> Quote:
        """Copy display ticker/name from the watchlist onto a quote."""
        if spec is None:
            return quote
        if quote.symbol == spec.ticker and quote.name == spec.name:
            return quote
        return Quote(
            symbol=spec.ticker,
            name=spec.name,
            price=quote.price,
            change_24h=quote.change_24h,
            change_percent_24h=quote.change_percent_24h,
            updated_at=quote.updated_at,
            source=quote.source,
            error=quote.error,
        )

    async def start(self) -> None:
        """Initialise the HTTP client."""
        from dashboard.api.client import HttpClient

        self._http_client = HttpClient(
            base_url=COINGECKO_BASE_URL,
            timeout_seconds=HTTP_TIMEOUT_SECONDS,
            max_retries=MAX_RETRIES,
            backoff_base_seconds=BACKOFF_BASE_SECONDS,
            circuit_breaker_threshold=CIRCUIT_BREAKER_THRESHOLD,
            circuit_breaker_reset_seconds=CIRCUIT_BREAKER_RESET_SECONDS,
        )
        await self._http_client.__aenter__()

    async def stop(self) -> None:
        """Close the HTTP client."""
        if self._http_client is not None:
            await self._http_client.__aexit__(None, None, None)

    async def refresh_all(self) -> None:
        """Run one full refresh cycle: crypto (batched) then stocks (sequential).

        If a cycle is already in progress, this returns immediately (no overlap).
        A watchdog timeout prevents a stuck cycle from blocking all future refreshes.
        """
        async with self._lock:
            if self._state._cycle_in_progress:
                logger.warning("Refresh cycle already in progress, skipping")
                return
            self._state._cycle_in_progress = True
            self._state._last_cycle_start = time.monotonic()
            self._cycle_done.clear()

        try:
            # Watchdog: abort if cycle takes too long
            async with asyncio.timeout(REFRESH_CYCLE_TIMEOUT_SECONDS):
                watchlist = self._watchlist
                specs_by_key = {spec.key: spec for spec in watchlist.all_specs()}

                # Crypto — single batched call with 7-day sparkline history
                if watchlist.crypto:
                    logger.info("Fetching crypto quotes")
                    crypto_quotes, crypto_history = await fetch_crypto_quotes(
                        self._http_client,
                        ids=[spec.key for spec in watchlist.crypto],
                    )
                    for crypto_id, quote in crypto_quotes.items():
                        self._update_asset(
                            crypto_id,
                            self._apply_spec_metadata(specs_by_key.get(crypto_id), quote),
                            history=crypto_history.get(crypto_id),
                        )

                # Stocks — sequential via run_in_executor inside fetch_stock_quotes
                if watchlist.stocks:
                    logger.info("Fetching stock quotes")
                    stock_quotes, stock_history = await fetch_stock_quotes(
                        symbols=[spec.key for spec in watchlist.stocks],
                        delay_seconds=YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS,
                    )
                    for symbol, quote in stock_quotes.items():
                        self._update_asset(
                            symbol,
                            self._apply_spec_metadata(specs_by_key.get(symbol), quote),
                            history=stock_history.get(symbol),
                        )
        except asyncio.TimeoutError:
            logger.error("Refresh cycle timed out after %ds", REFRESH_CYCLE_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001
            logger.error("Refresh cycle failed: %s", exc)
        finally:
            async with self._lock:
                self._state._cycle_in_progress = False
                self._state._last_cycle_end = time.monotonic()
                self._cycle_done.set()

    async def set_watchlist(self, watchlist: Watchlist) -> None:
        """Swap the watchlist after any in-flight cycle, prune removed assets, refresh.

        DB history is owned by Phase 3; here only in-memory state for removed
        keys is dropped. Kept assets receive the new display metadata and all
        active assets are refreshed immediately.
        """
        while True:
            async with self._lock:
                if not self._state._cycle_in_progress:
                    self._watchlist = watchlist
                    specs_by_key = {spec.key: spec for spec in watchlist.all_specs()}
                    self._state.assets = {
                        key: state
                        for key, state in self._state.assets.items()
                        if key in specs_by_key
                    }
                    for key, state in self._state.assets.items():
                        state.quote = self._apply_spec_metadata(
                            specs_by_key[key], state.quote
                        )
                    break
                done = self._cycle_done
            await done.wait()
        await self.refresh_all()

    def _update_asset(
        self,
        key: str,
        quote: Quote,
        history: Optional[list[float]] = None,
    ) -> None:
        """Update or create asset state, keeping last known value on failure.

        When `history` is provided (7-day crypto / 5-day stock series), it is
        downsampled and used as the sparkline base, with the live price appended.
        """
        existing = self._state.assets.get(key)
        now = time.monotonic()

        if quote.is_live:
            if history:
                price_history = _downsample(history, SEED_HISTORY_POINTS)
                if quote.price is not None:
                    price_history.append(quote.price)
            else:
                price_history = existing.price_history if existing else []
                if quote.price is not None:
                    price_history.append(quote.price)
            if len(price_history) > MAX_PRICE_HISTORY:
                price_history = price_history[-MAX_PRICE_HISTORY:]
            self._state.assets[key] = AssetState(
                quote=quote,
                last_successful_update=now,
                consecutive_failures=0,
                price_history=price_history,
            )
            logger.debug("Updated %s: price=%s", key, quote.price)
        else:
            # Failure: keep last known price if we have one, but record error state
            if existing is not None:
                existing.quote = Quote(
                    symbol=existing.quote.symbol,
                    name=existing.quote.name,
                    price=existing.quote.price,
                    change_24h=existing.quote.change_24h,
                    change_percent_24h=existing.quote.change_percent_24h,
                    updated_at=existing.quote.updated_at,
                    source=existing.quote.source,
                    error=quote.error,
                )
                existing.consecutive_failures += 1
                logger.warning("Asset %s failed: %s (consecutive failures: %d)", key, quote.error, existing.consecutive_failures)
            else:
                self._state.assets[key] = AssetState(
                    quote=quote,
                    last_successful_update=None,
                    consecutive_failures=1,
                )
                logger.warning("Asset %s failed on first attempt: %s", key, quote.error)

    def get_quote(self, key: str) -> Optional[Quote]:
        """Return the current quote for an asset (last known value on failure)."""
        asset = self._state.assets.get(key)
        return asset.quote if asset else None

    def all_quotes(self) -> dict[str, Quote]:
        """Return all current quotes."""
        return {key: asset.quote for key, asset in self._state.assets.items()}

    def get_price_history(self, key: str, n: Optional[int] = None) -> list[float]:
        """Return a copy of the price history for an asset, optionally limited to n samples."""
        asset = self._state.assets.get(key)
        if asset is None:
            return []
        history = list(asset.price_history)  # return a copy, not the internal list
        if n is not None:
            history = history[-n:]
        return history

    def is_cycle_in_progress(self) -> bool:
        """Whether a refresh cycle is currently running."""
        return self._state._cycle_in_progress

    def last_cycle_start(self) -> Optional[float]:
        """Monotonic timestamp of the last cycle start, if any."""
        return self._state._last_cycle_start

    def last_cycle_end(self) -> Optional[float]:
        """Monotonic timestamp of when the last cycle finished, if any."""
        return self._state._last_cycle_end
