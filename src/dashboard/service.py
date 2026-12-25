"""Service layer: refresh orchestration, canonical bars, SQLite history."""

import asyncio
import inspect
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Sequence

from dashboard.alerts import Alert, AlertEngine, AlertState
from dashboard.analysis import IndicatorSet, compute_indicators
from dashboard.api.coingecko import fetch_crypto_quotes
from dashboard.api.yfinance import fetch_stock_quotes
from dashboard.i18n import error_reason_key
from dashboard.config import (
    BACKOFF_BASE_SECONDS,
    CIRCUIT_BREAKER_RESET_SECONDS,
    CIRCUIT_BREAKER_THRESHOLD,
    COINGECKO_BASE_URL,
    HTTP_TIMEOUT_SECONDS,
    LATEST_QUOTES_MAX_AGE_SECONDS,
    DETAIL_DEFAULT_PERIOD,
    DETAIL_MAX_BARS,
    MAX_RETRIES,
    YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS,
)
from dashboard.markets import market_for_symbol, market_is_open
from dashboard.models import Quote
from dashboard.notifications import format_summary, send_desktop
from dashboard.series import (
    SOURCE_INTERVALS,
    Bar,
    PriceSeries,
    merge_live_bar,
    resample_bars,
)
from dashboard.storage import (
    HISTORY_RETENTION_DAYS,
    BarRecord,
    HistoryStore,
    PriceRecord,
    SnapshotRecord,
    open_default_store,
    seed_marker_is_due,
)
from dashboard.watchlist import AssetSpec, Watchlist, default_watchlist

MAX_PRICE_HISTORY = 60  # keep last 60 canonical bars per asset in memory
REFRESH_CYCLE_TIMEOUT_SECONDS = 120  # watchdog: abort cycle if it takes longer

_NO_STORE = object()

logger = logging.getLogger(__name__)


@dataclass
class AssetState:
    """Tracks the live state of a single asset."""

    quote: Optional[Quote] = None
    last_successful_update: Optional[float] = None  # monotonic timestamp
    consecutive_failures: int = 0
    bars: list[Bar] = field(default_factory=list)


@dataclass
class ServiceState:
    """Holds all asset states and refresh coordination."""

    assets: dict[str, AssetState] = field(default_factory=dict)
    _last_cycle_start: Optional[float] = None
    _last_cycle_end: Optional[float] = None
    _cycle_in_progress: bool = False


@dataclass(frozen=True)
class DetailData:
    """Detail view payload for one asset."""

    spec: Optional[AssetSpec]
    quote: Optional[Quote]
    bars: list[Bar]
    indicators: IndicatorSet
    period: int = DETAIL_DEFAULT_PERIOD
    last_successful_age_seconds: Optional[float] = None


def _source_for_spec(spec: Optional[AssetSpec]) -> str:
    if spec is not None and spec.kind == "crypto":
        return "coingecko"
    if spec is not None:
        return "yfinance"
    return "coingecko"


def _load_bars_sync(store: HistoryStore, keys: Sequence[str]) -> dict[str, list[Bar]]:
    return {key: store.recent_bars(key, DETAIL_MAX_BARS) for key in keys}


def _load_quotes_sync(store: HistoryStore, keys: Sequence[str]) -> dict[str, Quote]:
    return store.load_latest_quotes(
        keys, max_age_seconds=LATEST_QUOTES_MAX_AGE_SECONDS
    )


def _delete_latest_quotes_sync(store: HistoryStore, keys: Sequence[str]) -> int:
    return store.delete_latest_quotes(keys)


def _read_seed_due_sync(
    store: HistoryStore, keys: Sequence[str], cycle_ts: int
) -> dict[str, bool]:
    return {
        key: seed_marker_is_due(store.get_meta(f"seeded:{key}"), cycle_ts)
        for key in keys
    }


def _persist_cycle_sync(
    store: HistoryStore,
    results: dict[str, Quote],
    bar_records: Sequence[BarRecord],
    price_records: Sequence[PriceRecord],
    snapshots: dict[str, dict[str, Any]],
    cycle_ts: int,
    seed_markers: dict[str, dict[str, Any]],
    alerts: Sequence[Alert] = (),
    alert_states: Sequence[AlertState] = (),
) -> None:
    store.record_cycle(
        results,
        bar_records,
        price_records,
        snapshots,
        cycle_ts,
        alerts=alerts,
        alert_states=alert_states,
        quotes=results,
    )
    for key, marker in seed_markers.items():
        store.set_meta(f"seeded:{key}", json.dumps(marker, sort_keys=True))
    store.prune_if_due(cycle_ts, retention_days=HISTORY_RETENTION_DAYS)


def _read_alert_context_sync(
    store: HistoryStore, keys: Sequence[str], cycle_ts: int
) -> tuple[dict[str, Optional[SnapshotRecord]], list[AlertState]]:
    snapshots = {
        key: store.latest_snapshot_before(key, cycle_ts) for key in keys
    }
    states = store.get_alert_states(keys)
    return snapshots, states


def _prune_sync(store: HistoryStore, now_ts: int) -> None:
    store.prune_if_due(now_ts, retention_days=HISTORY_RETENTION_DAYS)


class DashboardService:
    """Orchestrates data refresh across CoinGecko and Yahoo Finance.

    Owns a single-worker history executor; all SQLite access runs through
    it. Persistence failures disable the store for the session without
    breaking the UI.
    """

    def __init__(
        self,
        watchlist: Optional[Watchlist] = None,
        *,
        notifier: Optional[Callable[[str, str], Any]] = None,
    ) -> None:
        self._state = ServiceState()
        self._lock = asyncio.Lock()
        self._http_client = None  # set in start()
        self._watchlist = watchlist or default_watchlist()
        self._cycle_done = asyncio.Event()
        self._cycle_done.set()
        self._history_store: Optional[HistoryStore] = None
        self._history_executor: Optional[ThreadPoolExecutor] = None
        self._persistence_error_logged = False
        self._notifier = notifier or send_desktop
        self._alert_engine = AlertEngine()
        self._detail_bars: dict[str, list[Bar]] = {}
        self._previous_snapshots: dict[str, SnapshotRecord] = {}
        self._last_cycle_alerts: list[Alert] = []
        self._alerted_assets: frozenset[str] = frozenset()
        self._last_alert_cycle_id = 0

    @property
    def watchlist(self) -> Watchlist:
        """Return the active watchlist."""
        return self._watchlist

    @property
    def history_store(self) -> Optional[HistoryStore]:
        """Return the active history store, or None when disabled."""
        return self._history_store

    @property
    def last_cycle_alerts(self) -> list[Alert]:
        """Alerts produced by the most recent evaluated cycle."""
        return list(self._last_cycle_alerts)

    @property
    def alerted_assets(self) -> frozenset[str]:
        """Asset keys that produced an alert in the most recent cycle."""
        return self._alerted_assets

    @property
    def last_alert_cycle_id(self) -> int:
        """Monotonic id of the most recent evaluated cycle (for toast dedupe)."""
        return self._last_alert_cycle_id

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
            volume=quote.volume,
            day_high=quote.day_high,
            day_low=quote.day_low,
            cached=quote.cached,
        )

    async def start(self) -> None:
        """Initialise the HTTP client, history store and startup bars."""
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

        if self._history_executor is None:
            self._history_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="history-store"
            )
        if self._history_store is None:
            loop = asyncio.get_running_loop()
            try:
                store = await loop.run_in_executor(
                    self._history_executor, open_default_store
                )
            except Exception as exc:  # noqa: BLE001 - persistence is optional
                store = None
                self._persistence_error_logged = True
                logger.error("History persistence disabled for this session: %s", exc)
            self._history_store = store
            if store is None:
                self._persistence_error_logged = True
            else:
                await self._load_startup_bars()
                await self._load_startup_quotes()
                await self._run_db(_prune_sync, int(time.time()))

    async def stop(self) -> None:
        """Close the HTTP client, history connection and executor."""
        if self._http_client is not None:
            await self._http_client.__aexit__(None, None, None)
            self._http_client = None

        store = self._history_store
        executor = self._history_executor
        if executor is not None:
            if store is not None:
                loop = asyncio.get_running_loop()
                try:
                    await loop.run_in_executor(executor, store.close)
                except Exception as exc:  # noqa: BLE001 - always close executor
                    logger.warning("Failed to close history store: %s", exc)
            executor.shutdown(wait=True)
        elif store is not None:
            try:
                store.close()
            except Exception as exc:  # noqa: BLE001 - executor is already gone
                logger.warning("Failed to close history store: %s", exc)
        self._history_executor = None
        self._history_store = None

    def _disable_history(self, exc: Exception) -> None:
        if not self._persistence_error_logged:
            logger.error("History persistence disabled after error: %s", exc)
            self._persistence_error_logged = True
        store = self._history_store
        self._history_store = None
        if store is not None:
            try:
                store.close()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass

    async def _run_db(self, fn, *args):
        store = self._history_store
        executor = self._history_executor
        if store is None or executor is None:
            return _NO_STORE
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(executor, lambda: fn(store, *args))
        except Exception as exc:  # noqa: BLE001 - persistence must not break UI
            self._disable_history(exc)
            return _NO_STORE

    async def _load_startup_bars(self, keys: Optional[Sequence[str]] = None) -> None:
        if self._history_store is None:
            return
        if keys is None:
            keys = [spec.key for spec in self._watchlist.all_specs()]
        keys = list(keys)
        if not keys:
            return
        loaded = await self._run_db(_load_bars_sync, keys)
        if loaded is _NO_STORE:
            return
        for key, bars in loaded.items():
            if not bars:
                continue
            full_bars = list(bars)
            self._detail_bars[key] = full_bars
            recent = full_bars[-MAX_PRICE_HISTORY:]
            existing = self._state.assets.get(key)
            if existing is None:
                self._state.assets[key] = AssetState(quote=None, bars=list(recent))
            else:
                existing.bars = list(recent)

    async def _load_startup_quotes(self, keys: Optional[Sequence[str]] = None) -> None:
        if self._history_store is None:
            return
        specs_by_key = {spec.key: spec for spec in self._watchlist.all_specs()}
        if keys is None:
            keys = list(specs_by_key)
        keys = list(keys)
        if not keys:
            return
        loaded = await self._run_db(_load_quotes_sync, keys)
        if loaded is _NO_STORE:
            return
        for key, quote in loaded.items():
            quote = self._apply_spec_metadata(specs_by_key.get(key), quote)
            existing = self._state.assets.get(key)
            if existing is None:
                self._state.assets[key] = AssetState(quote=quote)
            else:
                existing.quote = quote

    async def _seed_due_map(self, keys: Sequence[str], cycle_ts: int) -> dict[str, bool]:
        if not keys:
            return {}
        if self._history_store is None:
            return {key: True for key in keys}
        result = await self._run_db(_read_seed_due_sync, list(keys), cycle_ts)
        if result is _NO_STORE:
            return {key: True for key in keys}
        return result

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
            await asyncio.wait_for(
                self._run_cycle(), timeout=REFRESH_CYCLE_TIMEOUT_SECONDS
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

    async def _run_cycle(self) -> None:
        watchlist = self._watchlist
        specs_by_key = {spec.key: spec for spec in watchlist.all_specs()}
        cycle_now = datetime.now(timezone.utc)
        cycle_ts = int(cycle_now.timestamp())

        crypto_keys = [spec.key for spec in watchlist.crypto]
        stock_keys = []
        for spec in watchlist.stocks + watchlist.psi20:
            key = spec.key
            if market_is_open(market_for_symbol(key), cycle_now):
                stock_keys.append(key)
                continue
            if self.get_quote(key) is None:
                # First fetch for a closed market still gets its last close.
                stock_keys.append(key)
        crypto_due = await self._seed_due_map(crypto_keys, cycle_ts)
        stock_due = await self._seed_due_map(stock_keys, cycle_ts)
        due_by_key = {**crypto_due, **stock_due}

        results: dict[str, Quote] = {}
        histories: dict[str, PriceSeries] = {}

        if watchlist.crypto:
            need_history = any(crypto_due.get(key, True) for key in crypto_keys)
            logger.info("Fetching crypto quotes")
            crypto_quotes, crypto_history = await fetch_crypto_quotes(
                self._http_client,
                ids=crypto_keys,
                include_history=need_history,
                now=cycle_now,
            )
            for crypto_id, quote in crypto_quotes.items():
                results[crypto_id] = self._apply_spec_metadata(
                    specs_by_key.get(crypto_id), quote
                )
                series = crypto_history.get(crypto_id) if need_history else None
                if series is not None and due_by_key.get(crypto_id, True):
                    histories[crypto_id] = series

        if stock_keys:
            need_history = any(stock_due.get(key, True) for key in stock_keys)
            logger.info("Fetching stock quotes")
            stock_quotes, stock_history = await fetch_stock_quotes(
                symbols=stock_keys,
                delay_seconds=YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS,
                include_history=need_history,
            )
            for symbol, quote in stock_quotes.items():
                results[symbol] = self._apply_spec_metadata(
                    specs_by_key.get(symbol), quote
                )
                series = stock_history.get(symbol) if need_history else None
                if series is not None and due_by_key.get(symbol, True):
                    histories[symbol] = series

        bar_records: list[BarRecord] = []
        prices: list[PriceRecord] = []
        seed_markers: dict[str, dict[str, Any]] = {}

        for spec in watchlist.all_specs():
            key = spec.key
            quote = results.get(key)
            if quote is None:
                continue
            source = _source_for_spec(spec)
            series = histories.get(key)
            db_bars = self._update_asset(
                key,
                quote,
                series,
                source=source,
                now_ts=cycle_ts,
            )
            if db_bars:
                interval = (
                    series.interval_seconds
                    if series is not None
                    else SOURCE_INTERVALS[source]
                )
                bar_records.extend(
                    BarRecord(key, source, interval, bar) for bar in db_bars
                )
            if quote.is_live and quote.price is not None:
                prices.append(
                    PriceRecord(
                        asset=key,
                        source=source,
                        ts=cycle_ts,
                        kind="live",
                        price=quote.price,
                        synthetic_ts=False,
                    )
                )
            if series is not None and series.points:
                for point in series.points:
                    prices.append(
                        PriceRecord(
                            asset=key,
                            source=source,
                            ts=point.ts,
                            kind="seed",
                            price=point.price,
                            synthetic_ts=point.synthetic_ts,
                        )
                    )
                seed_markers[key] = {
                    "ts": cycle_ts,
                    "source": source,
                    "interval_seconds": series.interval_seconds,
                    "synthetic_ts": bool(series.synthetic_ts),
                }

        snapshots: dict[str, dict[str, Any]] = {}
        for spec in watchlist.all_specs():
            state = self._state.assets.get(spec.key)
            if state is None:
                continue
            indicators = compute_indicators(state.bars)
            signal = indicators.signal
            quote = state.quote
            snapshots[spec.key] = {
                "ts": cycle_ts,
                "signal": signal.label if signal is not None else None,
                "score": signal.score if signal is not None else None,
                "close": quote.price if quote is not None else None,
                "rsi": indicators.rsi,
                "ema_gap": indicators.ema_gap,
            }

        active_keys = [spec.key for spec in watchlist.all_specs()]
        previous_snapshots = await self._load_alert_context(active_keys, cycle_ts)
        alerts: list[Alert] = []
        alert_states: list[AlertState] = []
        rules = watchlist.alerts
        for spec in watchlist.all_specs():
            state = self._state.assets.get(spec.key)
            if state is None or state.quote is None:
                continue
            evaluation = self._alert_engine.evaluate(
                spec.key,
                state.quote,
                state.bars,
                previous_snapshots.get(spec.key),
                rules,
                cycle_ts,
            )
            alerts.extend(evaluation.alerts)
            alert_states.extend(evaluation.states)

        self._remember_snapshots(snapshots)

        if self._history_store is not None:
            await self._run_db(
                _persist_cycle_sync,
                results,
                bar_records,
                prices,
                snapshots,
                cycle_ts,
                seed_markers,
                alerts,
                alert_states,
            )

        self._last_cycle_alerts = alerts
        self._alerted_assets = frozenset(alert.asset for alert in alerts)
        self._last_alert_cycle_id += 1
        if alerts:
            await self._notify_alerts(alerts)

    async def _load_alert_context(
        self, keys: Sequence[str], cycle_ts: int
    ) -> dict[str, Optional[SnapshotRecord]]:
        """Read previous snapshots and alert state before any cycle writes."""
        key_list = list(keys)
        if self._history_store is not None and key_list:
            result = await self._run_db(
                _read_alert_context_sync, key_list, cycle_ts
            )
            if result is not _NO_STORE:
                snapshots, states = result
                self._alert_engine.replace_states(states)
                return snapshots
        return dict(self._previous_snapshots)

    def _remember_snapshots(
        self, snapshots: dict[str, dict[str, Any]]
    ) -> None:
        for asset, data in snapshots.items():
            self._previous_snapshots[asset] = SnapshotRecord(
                asset=asset,
                ts=int(data.get("ts", 0)),
                signal=data.get("signal"),
                score=data.get("score"),
                close=data.get("close"),
                rsi=data.get("rsi"),
                ema_gap=data.get("ema_gap"),
            )

    async def _notify_alerts(self, alerts: Sequence[Alert]) -> None:
        """Send one summary notification; failures never break the cycle."""
        title, body = format_summary(alerts)
        try:
            result = self._notifier(title, body)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:  # noqa: BLE001 - notifications are optional
            logger.warning("Alert notification failed: %s", exc)

    async def set_watchlist(self, watchlist: Watchlist) -> None:
        """Swap the watchlist after any in-flight cycle, prune removed in-memory state.

        DB history for removed assets is archived (never deleted). Newly
        active assets with stored bars load them before the refresh.
        """
        missing_bars: list[str] = []
        removed_keys: list[str] = []
        previous_keys = {spec.key for spec in self._watchlist.all_specs()}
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
                    active_keys = set(specs_by_key)
                    removed_keys = sorted(previous_keys - active_keys)
                    self._detail_bars = {
                        key: bars
                        for key, bars in self._detail_bars.items()
                        if key in active_keys
                    }
                    self._alert_engine.prune(active_keys)
                    self._previous_snapshots = {
                        key: snap
                        for key, snap in self._previous_snapshots.items()
                        if key in active_keys
                    }
                    self._last_cycle_alerts = [
                        alert
                        for alert in self._last_cycle_alerts
                        if alert.asset in active_keys
                    ]
                    self._alerted_assets = frozenset(
                        key
                        for key in self._alerted_assets
                        if key in active_keys
                    )
                    for key, state in self._state.assets.items():
                        if state.quote is not None:
                            state.quote = self._apply_spec_metadata(
                                specs_by_key[key], state.quote
                            )
                    missing_bars = [
                        spec.key
                        for spec in watchlist.all_specs()
                        if spec.key not in self._state.assets
                        or not self._state.assets[spec.key].bars
                    ]
                    break
                done = self._cycle_done
            await done.wait()
        if removed_keys and self._history_store is not None:
            removed = await self._run_db(
                _delete_latest_quotes_sync, removed_keys
            )
            if removed is not _NO_STORE and removed:
                logger.info(
                    "Removed %d cached quote(s) for assets removed from watchlist",
                    removed,
                )
        await self._load_startup_bars(missing_bars)
        missing_quotes = [
            spec.key
            for spec in watchlist.all_specs()
            if self.get_quote(spec.key) is None
        ]
        await self._load_startup_quotes(missing_quotes)
        await self.refresh_all()

    def _update_asset(
        self,
        key: str,
        quote: Quote,
        history: Optional[PriceSeries] = None,
        *,
        source: Optional[str] = None,
        now_ts: Optional[int] = None,
    ) -> list[Bar]:
        """Update or create asset state, keeping last known value on failure.

        Live prices merge into the current canonical bar bucket. Seed history
        is resampled and merged by bucket; the live bucket wins. Returns the
        bar rows that should be persisted for this update.
        """
        existing = self._state.assets.get(key)
        now_mono = time.monotonic()
        if now_ts is None:
            now_ts = int(datetime.now(timezone.utc).timestamp())
        if source is None:
            spec = next(
                (item for item in self._watchlist.all_specs() if item.key == key),
                None,
            )
            if spec is not None:
                source = _source_for_spec(spec)
            elif quote.source in SOURCE_INTERVALS:
                source = quote.source
            else:
                source = "coingecko"
        interval = SOURCE_INTERVALS.get(source, SOURCE_INTERVALS["coingecko"])

        if quote.is_live and quote.price is not None:
            bars = list(existing.bars) if existing is not None else []
            seed_bars: list[Bar] = []
            if history is not None and history.points:
                interval = history.interval_seconds or interval
                seed_bars = resample_bars(history.points, interval)
                current_bucket = now_ts - (now_ts % interval)
                merged_by_ts = {bar.ts: bar for bar in bars}
                for bar in seed_bars:
                    if bar.ts == current_bucket and bar.ts in merged_by_ts:
                        continue
                    merged_by_ts[bar.ts] = bar
                bars = sorted(merged_by_ts.values(), key=lambda bar: bar.ts)

            merged_bars = merge_live_bar(bars, quote.price, now_ts, interval)
            live_bucket = now_ts - (now_ts % interval)
            current_live_bar = next(
                bar for bar in merged_bars if bar.ts == live_bucket
            )
            bars = merged_bars[-MAX_PRICE_HISTORY:]
            detail_by_ts = {
                bar.ts: bar for bar in self._detail_bars.get(key, [])
            }
            for bar in merged_bars[-DETAIL_MAX_BARS:]:
                detail_by_ts[bar.ts] = bar
            self._detail_bars[key] = sorted(
                detail_by_ts.values(), key=lambda bar: bar.ts
            )[-DETAIL_MAX_BARS:]

            if seed_bars:
                db_bars = merge_live_bar(
                    seed_bars, quote.price, now_ts, interval
                )
            else:
                db_bars = [current_live_bar]

            self._state.assets[key] = AssetState(
                quote=quote,
                last_successful_update=now_mono,
                consecutive_failures=0,
                bars=bars,
            )
            logger.debug("Updated %s: price=%s", key, quote.price)
            return db_bars

        # Failure: keep last known price if we have one, but record error state.
        error_key = error_reason_key(quote.error)
        if existing is not None and existing.quote is not None:
            existing.quote = Quote(
                symbol=existing.quote.symbol,
                name=existing.quote.name,
                price=existing.quote.price,
                change_24h=existing.quote.change_24h,
                change_percent_24h=existing.quote.change_percent_24h,
                updated_at=existing.quote.updated_at,
                source=existing.quote.source,
                error=error_key,
                volume=existing.quote.volume,
                day_high=existing.quote.day_high,
                day_low=existing.quote.day_low,
                cached=existing.quote.cached,
            )
            existing.consecutive_failures += 1
            logger.warning(
                "Asset %s failed: %s (consecutive failures: %d)",
                key,
                quote.error,
                existing.consecutive_failures,
            )
        elif existing is not None:
            existing.quote = replace(quote, error=error_key)
            existing.consecutive_failures += 1
            logger.warning("Asset %s failed: %s", key, quote.error)
        else:
            self._state.assets[key] = AssetState(
                quote=replace(quote, error=error_key),
                last_successful_update=None,
                consecutive_failures=1,
                bars=[],
            )
            logger.warning("Asset %s failed on first attempt: %s", key, quote.error)
        return []

    def get_quote(self, key: str) -> Optional[Quote]:
        """Return the current quote for an asset (last known value on failure)."""
        asset = self._state.assets.get(key)
        return asset.quote if asset else None

    def all_quotes(self) -> dict[str, Quote]:
        """Return all current non-placeholder quotes."""
        return {
            key: asset.quote
            for key, asset in self._state.assets.items()
            if asset.quote is not None
        }

    def get_bars(self, key: str, n: Optional[int] = None) -> list[Bar]:
        """Return a copy of the canonical bars for an asset, optionally last n."""
        asset = self._state.assets.get(key)
        if asset is None:
            return []
        bars = list(asset.bars)
        if n is not None:
            bars = bars[-n:] if n > 0 else []
        return bars

    def get_price_history(self, key: str, n: Optional[int] = None) -> list[float]:
        """Return bar closes for an asset, optionally limited to the last n."""
        return [bar.close for bar in self.get_bars(key, n)]

    def get_detail_data(self, key: str, bars: Optional[int] = None) -> DetailData:
        """Expose spec, quote, up to `bars` bars and indicators for that period."""
        spec = next(
            (item for item in self._watchlist.all_specs() if item.key == key),
            None,
        )
        if bars is None:
            period = DETAIL_DEFAULT_PERIOD
        else:
            try:
                period = min(max(1, int(bars)), DETAIL_MAX_BARS)
            except (TypeError, ValueError):
                period = DETAIL_DEFAULT_PERIOD
        by_ts = {bar.ts: bar for bar in self._detail_bars.get(key, [])}
        for bar in self.get_bars(key):
            by_ts[bar.ts] = bar
        merged = sorted(by_ts.values(), key=lambda bar: bar.ts)[-period:]
        state = self._state.assets.get(key)
        last_successful = (
            state.last_successful_update if state is not None else None
        )
        age_seconds = (
            max(0.0, time.monotonic() - last_successful)
            if last_successful is not None
            else None
        )
        return DetailData(
            spec=spec,
            quote=self.get_quote(key),
            bars=merged,
            indicators=compute_indicators(merged),
            period=period,
            last_successful_age_seconds=age_seconds,
        )

    def is_cycle_in_progress(self) -> bool:
        """Whether a refresh cycle is currently running."""
        return self._state._cycle_in_progress

    def last_cycle_start(self) -> Optional[float]:
        """Monotonic timestamp of the last cycle start, if any."""
        return self._state._last_cycle_start

    def last_cycle_end(self) -> Optional[float]:
        """Monotonic timestamp of when the last cycle finished, if any."""
        return self._state._last_cycle_end
