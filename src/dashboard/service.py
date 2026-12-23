"""Service layer: orchestrate refresh, cache last known values, per-asset error state."""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Optional

from dashboard.api.coingecko import fetch_crypto_quotes
from dashboard.api.yfinance import fetch_stock_quotes
from dashboard.config import REFRESH_INTERVAL_SECONDS
from dashboard.models import Quote

MAX_PRICE_HISTORY = 60  # keep last 60 price samples per asset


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
    _cycle_in_progress: bool = False
    _auto_refresh_task: Optional[asyncio.Task] = None


class DashboardService:
    """Orchestrates data refresh across CoinGecko and Yahoo Finance."""

    def __init__(self) -> None:
        self._state = ServiceState()
        self._lock = asyncio.Lock()
        self._http_client = None  # set in start()

    async def start(self) -> None:
        """Initialise the HTTP client."""
        from dashboard.api.client import HttpClient
        from dashboard.config import COINGECKO_BASE_URL

        self._http_client = HttpClient(
            base_url=COINGECKO_BASE_URL,
            timeout_seconds=10.0,
        )
        await self._http_client.__aenter__()

    async def stop(self) -> None:
        """Close the HTTP client and cancel auto-refresh."""
        await self.stop_auto_refresh()
        if self._http_client is not None:
            await self._http_client.__aexit__(None, None, None)

    async def refresh_all(self) -> None:
        """Run one full refresh cycle: crypto (batched) then stocks (sequential).

        If a cycle is already in progress, this returns immediately (no overlap).
        """
        async with self._lock:
            if self._state._cycle_in_progress:
                return
            self._state._cycle_in_progress = True
            self._state._last_cycle_start = time.monotonic()

        try:
            # Crypto — single batched call
            crypto_quotes = await fetch_crypto_quotes(self._http_client)
            for crypto_id, quote in crypto_quotes.items():
                self._update_asset(crypto_id, quote)

            # Stocks — sequential via run_in_executor inside fetch_stock_quotes
            stock_quotes = await fetch_stock_quotes(
                delay_seconds=1.0
            )
            for symbol, quote in stock_quotes.items():
                self._update_asset(symbol, quote)
        finally:
            async with self._lock:
                self._state._cycle_in_progress = False

    def _update_asset(self, key: str, quote: Quote) -> None:
        """Update or create asset state, keeping last known value on failure."""
        existing = self._state.assets.get(key)
        now = time.monotonic()

        if quote.is_live:
            history = existing.price_history if existing else []
            history.append(quote.price)
            if len(history) > MAX_PRICE_HISTORY:
                history = history[-MAX_PRICE_HISTORY:]
            self._state.assets[key] = AssetState(
                quote=quote,
                last_successful_update=now,
                consecutive_failures=0,
                price_history=history,
            )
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
            else:
                self._state.assets[key] = AssetState(
                    quote=quote,
                    last_successful_update=None,
                    consecutive_failures=1,
                )

    def get_quote(self, key: str) -> Optional[Quote]:
        """Return the current quote for an asset (last known value on failure)."""
        asset = self._state.assets.get(key)
        return asset.quote if asset else None

    def all_quotes(self) -> dict[str, Quote]:
        """Return all current quotes."""
        return {key: asset.quote for key, asset in self._state.assets.items()}

    def get_price_history(self, key: str, n: Optional[int] = None) -> list[float]:
        """Return the price history for an asset, optionally limited to n samples."""
        asset = self._state.assets.get(key)
        if asset is None:
            return []
        history = asset.price_history
        if n is not None:
            history = history[-n:]
        return history

    def is_cycle_in_progress(self) -> bool:
        """Whether a refresh cycle is currently running."""
        return self._state._cycle_in_progress

    def last_cycle_start(self) -> Optional[float]:
        """Monotonic timestamp of the last cycle start, if any."""
        return self._state._last_cycle_start

    async def start_auto_refresh(self, interval_seconds: float = REFRESH_INTERVAL_SECONDS) -> None:
        """Start a background auto-refresh loop at the given interval."""
        await self.stop_auto_refresh()

        async def _loop() -> None:
            while True:
                await asyncio.sleep(interval_seconds)
                await self.refresh_all()

        self._state._auto_refresh_task = asyncio.create_task(_loop())

    async def stop_auto_refresh(self) -> None:
        """Cancel the auto-refresh loop if running."""
        if self._state._auto_refresh_task is not None:
            self._state._auto_refresh_task.cancel()
            try:
                await self._state._auto_refresh_task
            except asyncio.CancelledError:
                pass
            self._state._auto_refresh_task = None
