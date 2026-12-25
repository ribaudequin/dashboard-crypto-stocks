"""SQLite history storage with a locked single connection."""

import json
import logging
import math
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from dashboard.alerts import Alert, AlertState
from dashboard.config import (
    APP_DIR_NAME,
    LATEST_QUOTES_MAX_AGE_SECONDS,
    default_history_path,
)
from dashboard.models import Quote
from dashboard.series import SOURCE_INTERVALS, Bar

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3
HISTORY_RETENTION_DAYS = 30
PRUNE_INTERVAL_SECONDS = 24 * 3600
SEED_REFRESH_INTERVAL_SECONDS = 3600

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS prices (
    asset TEXT NOT NULL,
    source TEXT NOT NULL,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('seed','live')),
    price REAL NOT NULL,
    synthetic_ts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (asset, source, ts)
);
CREATE TABLE IF NOT EXISTS bars (
    asset TEXT NOT NULL,
    source TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    close REAL NOT NULL,
    high REAL,
    low REAL,
    has_ohlc INTEGER NOT NULL DEFAULT 0,
    synthetic_ts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (asset, interval_seconds, ts)
);
CREATE TABLE IF NOT EXISTS snapshots (
    asset TEXT NOT NULL,
    ts INTEGER NOT NULL,
    signal TEXT,
    score INTEGER,
    close REAL,
    rsi REAL,
    ema_gap REAL,
    PRIMARY KEY (asset, ts)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    ts INTEGER NOT NULL,
    UNIQUE (asset, kind, ts)
);
CREATE TABLE IF NOT EXISTS alert_state (
    asset TEXT NOT NULL,
    kind TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 0,
    last_fired_ts INTEGER,
    last_sign INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (asset, kind)
);
CREATE TABLE IF NOT EXISTS latest_quotes (
    asset TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    symbol TEXT NOT NULL,
    name TEXT NOT NULL,
    price REAL NOT NULL,
    change_24h REAL,
    change_percent_24h REAL,
    updated_at REAL,
    volume REAL,
    day_high REAL,
    day_low REAL,
    saved_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prices_asset_ts ON prices(asset, ts);
CREATE INDEX IF NOT EXISTS idx_bars_asset_ts ON bars(asset, ts);
CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts);
"""


@dataclass(frozen=True)
class PriceRecord:
    """One row in the prices table (seed or live)."""

    asset: str
    source: str
    ts: int
    kind: str
    price: float
    synthetic_ts: bool = False


@dataclass(frozen=True)
class BarRecord:
    """One canonical bar tagged with its asset/source/interval for storage."""

    asset: str
    source: str
    interval_seconds: int
    bar: Bar


@dataclass(frozen=True)
class SnapshotRecord:
    """Indicator snapshot persisted once per cycle."""

    asset: str
    ts: int
    signal: Optional[str] = None
    score: Optional[int] = None
    close: Optional[float] = None
    rsi: Optional[float] = None
    ema_gap: Optional[float] = None


def _finite_number(value: Any) -> Optional[float]:
    """Return a finite float, or None for missing/bool/NaN/Inf values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _epoch_seconds(value: int | float | datetime) -> int:
    if isinstance(value, datetime):
        return int(value.timestamp())
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("timestamp must be an int, float or datetime")
    if not math.isfinite(float(value)):
        raise ValueError("timestamp must be finite")
    return int(value)


class HistoryStore:
    """Owns one SQLite connection; every public method uses a thread lock."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path = Path(path) if path is not None else default_history_path()
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None

    def open(self) -> None:
        """Create parent directories, open the DB, apply pragmas and schema."""
        with self._lock:
            if self._conn is not None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.executescript(_SCHEMA_SQL)
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'schema_version'"
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                        (str(SCHEMA_VERSION),),
                    )
                else:
                    try:
                        current_version = int(row["value"])
                    except (TypeError, ValueError):
                        current_version = 0
                    if current_version < SCHEMA_VERSION:
                        # Tables are added by the idempotent schema script;
                        # only the version marker needs bumping.
                        conn.execute(
                            "UPDATE meta SET value = ? WHERE key = 'schema_version'",
                            (str(SCHEMA_VERSION),),
                        )
                conn.commit()
            except Exception:
                conn.close()
                raise
            self._conn = conn

    def close(self) -> None:
        """Close the connection idempotently."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("HistoryStore is not open")
        return self._conn

    @staticmethod
    def _upsert_prices_locked(
        conn: sqlite3.Connection, prices: Sequence[PriceRecord]
    ) -> None:
        for record in prices:
            conn.execute(
                """
                INSERT INTO prices(asset, source, ts, kind, price, synthetic_ts)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset, source, ts) DO UPDATE SET
                    price = excluded.price,
                    kind = excluded.kind,
                    synthetic_ts = excluded.synthetic_ts
                WHERE excluded.kind = 'live' OR prices.kind = 'seed'
                """,
                (
                    record.asset,
                    record.source,
                    int(record.ts),
                    record.kind,
                    float(record.price),
                    int(record.synthetic_ts),
                ),
            )

    @staticmethod
    def _upsert_bars_locked(
        conn: sqlite3.Connection,
        asset: str,
        source: str,
        interval_seconds: int,
        bars: Sequence[Bar],
    ) -> None:
        for bar in bars:
            conn.execute(
                """
                INSERT INTO bars(
                    asset, source, interval_seconds, ts, close,
                    high, low, has_ohlc, synthetic_ts
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset, interval_seconds, ts) DO UPDATE SET
                    close = excluded.close,
                    high = excluded.high,
                    low = excluded.low,
                    has_ohlc = excluded.has_ohlc,
                    synthetic_ts = excluded.synthetic_ts
                """,
                (
                    asset,
                    source,
                    int(interval_seconds),
                    int(bar.ts),
                    float(bar.close),
                    bar.high,
                    bar.low,
                    int(bar.has_ohlc),
                    int(bar.synthetic_ts),
                ),
            )

    @staticmethod
    def _upsert_snapshots_locked(
        conn: sqlite3.Connection, snapshots: Sequence[SnapshotRecord]
    ) -> None:
        for snapshot in snapshots:
            conn.execute(
                """
                INSERT INTO snapshots(asset, ts, signal, score, close, rsi, ema_gap)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset, ts) DO UPDATE SET
                    signal = excluded.signal,
                    score = excluded.score,
                    close = excluded.close,
                    rsi = excluded.rsi,
                    ema_gap = excluded.ema_gap
                """,
                (
                    snapshot.asset,
                    int(snapshot.ts),
                    snapshot.signal,
                    snapshot.score,
                    snapshot.close,
                    snapshot.rsi,
                    snapshot.ema_gap,
                ),
            )

    def upsert_prices(self, prices: Sequence[PriceRecord]) -> None:
        """Upsert price rows; live always wins over seed."""
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_prices_locked(conn, prices)

    def upsert_bars(
        self,
        asset: str,
        bars: Sequence[Bar],
        source: str = "coingecko",
        interval_seconds: Optional[int] = None,
    ) -> None:
        """Upsert canonical bar rows for one asset."""
        interval = (
            int(interval_seconds)
            if interval_seconds is not None
            else SOURCE_INTERVALS.get(source, SOURCE_INTERVALS["coingecko"])
        )
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_bars_locked(conn, asset, source, interval, bars)

    def upsert_snapshots(self, snapshots: Sequence[SnapshotRecord]) -> None:
        """Upsert indicator snapshots by (asset, ts), last writer wins."""
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_snapshots_locked(conn, snapshots)

    @staticmethod
    def _upsert_latest_quotes_locked(
        conn: sqlite3.Connection, quotes: Mapping[str, Any], saved_at: int
    ) -> None:
        for asset, quote in quotes.items():
            if getattr(quote, "error", None) is not None:
                continue
            price = _finite_number(getattr(quote, "price", None))
            if price is None:
                continue
            updated_at = getattr(quote, "updated_at", None)
            if isinstance(updated_at, datetime):
                if updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=timezone.utc)
                updated_ts = updated_at.timestamp()
            else:
                updated_ts = None
            conn.execute(
                """
                INSERT INTO latest_quotes(
                    asset, source, symbol, name, price, change_24h,
                    change_percent_24h, updated_at, volume, day_high,
                    day_low, saved_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset) DO UPDATE SET
                    source = excluded.source,
                    symbol = excluded.symbol,
                    name = excluded.name,
                    price = excluded.price,
                    change_24h = excluded.change_24h,
                    change_percent_24h = excluded.change_percent_24h,
                    updated_at = excluded.updated_at,
                    volume = excluded.volume,
                    day_high = excluded.day_high,
                    day_low = excluded.day_low,
                    saved_at = excluded.saved_at
                """,
                (
                    asset,
                    getattr(quote, "source", None) or "coingecko",
                    getattr(quote, "symbol", None) or asset.upper(),
                    getattr(quote, "name", None) or asset,
                    price,
                    _finite_number(getattr(quote, "change_24h", None)),
                    _finite_number(getattr(quote, "change_percent_24h", None)),
                    updated_ts,
                    _finite_number(getattr(quote, "volume", None)),
                    _finite_number(getattr(quote, "day_high", None)),
                    _finite_number(getattr(quote, "day_low", None)),
                    int(saved_at),
                ),
            )

    def save_latest_quotes(
        self, quotes: Mapping[str, Any], saved_at: int | float | datetime
    ) -> None:
        """Store the latest valid quote per asset for fast startup display."""
        ts = _epoch_seconds(saved_at)
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_latest_quotes_locked(conn, quotes, ts)

    def load_latest_quotes(
        self,
        assets: Sequence[str],
        max_age_seconds: Optional[float] = LATEST_QUOTES_MAX_AGE_SECONDS,
        *,
        now: Optional[float] = None,
    ) -> dict[str, Quote]:
        """Load cached quotes, deleting rows older than `max_age_seconds`.

        A row saved exactly `max_age_seconds` ago is still kept. Pass
        `max_age_seconds=None` to load without an age limit.
        """
        keys = list(assets)
        if not keys:
            return {}
        with self._lock:
            conn = self._connection()
            placeholders = ", ".join("?" for _ in keys)
            rows = conn.execute(
                f"""
                SELECT asset, source, symbol, name, price, change_24h,
                       change_percent_24h, updated_at, volume, day_high, day_low,
                       saved_at
                FROM latest_quotes
                WHERE asset IN ({placeholders})
                """,  # noqa: S608 - placeholders only
                keys,
            ).fetchall()
            if rows and max_age_seconds is not None:
                now_ts = time.time() if now is None else float(now)
                cutoff = now_ts - float(max_age_seconds)
                expired = [row["asset"] for row in rows if row["saved_at"] < cutoff]
                if expired:
                    with conn:
                        conn.executemany(
                            "DELETE FROM latest_quotes WHERE asset = ?",
                            [(asset,) for asset in expired],
                        )
                    logger.info(
                        "Removed %d expired cached quote(s)", len(expired)
                    )
                    rows = [row for row in rows if row["saved_at"] >= cutoff]
        result: dict[str, Quote] = {}
        for row in rows:
            updated_ts = row["updated_at"]
            updated_at = (
                datetime.fromtimestamp(updated_ts, tz=timezone.utc)
                if updated_ts is not None
                else None
            )
            result[row["asset"]] = Quote(
                symbol=row["symbol"],
                name=row["name"],
                price=row["price"],
                change_24h=row["change_24h"],
                change_percent_24h=row["change_percent_24h"],
                updated_at=updated_at,
                source=row["source"],
                error=None,
                volume=row["volume"],
                day_high=row["day_high"],
                day_low=row["day_low"],
                cached=True,
            )
        return result

    def delete_latest_quotes(self, assets: Sequence[str]) -> int:
        """Delete cached quotes for the given assets; returns rows removed."""
        keys = list(assets)
        if not keys:
            return 0
        with self._lock:
            conn = self._connection()
            placeholders = ", ".join("?" for _ in keys)
            with conn:
                cursor = conn.execute(
                    f"DELETE FROM latest_quotes WHERE asset IN ({placeholders})",  # noqa: S608 - placeholders only
                    keys,
                )
                return cursor.rowcount

    @staticmethod
    def _upsert_alerts_locked(
        conn: sqlite3.Connection, alerts: Sequence[Alert]
    ) -> None:
        for alert in alerts:
            conn.execute(
                """
                INSERT INTO alerts(asset, kind, message, ts)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(asset, kind, ts) DO UPDATE SET
                    message = excluded.message
                """,
                (alert.asset, alert.kind, alert.message, int(alert.ts)),
            )

    @staticmethod
    def _upsert_alert_states_locked(
        conn: sqlite3.Connection, states: Sequence[AlertState]
    ) -> None:
        for state in states:
            conn.execute(
                """
                INSERT INTO alert_state(asset, kind, active, last_fired_ts, last_sign)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(asset, kind) DO UPDATE SET
                    active = excluded.active,
                    last_fired_ts = excluded.last_fired_ts,
                    last_sign = excluded.last_sign
                """,
                (
                    state.asset,
                    state.kind,
                    int(bool(state.active)),
                    None
                    if state.last_fired_ts is None
                    else int(state.last_fired_ts),
                    int(state.last_sign),
                ),
            )

    def upsert_alert_event(self, alert: Alert) -> None:
        """Insert one alert event; duplicates by (asset, kind, ts) update text."""
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_alerts_locked(conn, [alert])

    def save_alert_state(self, state: AlertState) -> None:
        """Insert or replace one (asset, kind) alert state row."""
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_alert_states_locked(conn, [state])

    def save_alert_states(self, states: Sequence[AlertState]) -> None:
        """Insert or replace several alert state rows in one transaction."""
        with self._lock:
            conn = self._connection()
            with conn:
                self._upsert_alert_states_locked(conn, states)

    def get_alert_state(
        self, asset: str, kind: str
    ) -> Optional[AlertState]:
        """Return one alert state row, or None when missing."""
        with self._lock:
            conn = self._connection()
            row = conn.execute(
                """
                SELECT asset, kind, active, last_fired_ts, last_sign
                FROM alert_state
                WHERE asset = ? AND kind = ?
                """,
                (asset, kind),
            ).fetchone()
        if row is None:
            return None
        return AlertState(
            asset=row["asset"],
            kind=row["kind"],
            active=bool(row["active"]),
            last_fired_ts=row["last_fired_ts"],
            last_sign=row["last_sign"],
        )

    def get_alert_states(
        self, assets: Optional[Sequence[str]] = None
    ) -> list[AlertState]:
        """Return alert state rows, optionally limited to the given assets."""
        with self._lock:
            conn = self._connection()
            if assets is None:
                rows = conn.execute(
                    """
                    SELECT asset, kind, active, last_fired_ts, last_sign
                    FROM alert_state
                    ORDER BY asset, kind
                    """
                ).fetchall()
            else:
                keys = list(assets)
                if not keys:
                    return []
                placeholders = ", ".join("?" for _ in keys)
                rows = conn.execute(
                    f"""
                    SELECT asset, kind, active, last_fired_ts, last_sign
                    FROM alert_state
                    WHERE asset IN ({placeholders})
                    ORDER BY asset, kind
                    """,  # noqa: S608 - placeholders only
                    keys,
                ).fetchall()
        return [
            AlertState(
                asset=row["asset"],
                kind=row["kind"],
                active=bool(row["active"]),
                last_fired_ts=row["last_fired_ts"],
                last_sign=row["last_sign"],
            )
            for row in rows
        ]

    def recent_alerts(
        self, asset: Optional[str] = None, limit: int = 100
    ) -> list[Alert]:
        """Return the latest alerts (oldest first), optionally per asset."""
        if limit <= 0:
            return []
        with self._lock:
            conn = self._connection()
            if asset is None:
                rows = conn.execute(
                    """
                    SELECT asset, kind, message, ts
                    FROM alerts
                    ORDER BY ts DESC, id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT asset, kind, message, ts
                    FROM alerts
                    WHERE asset = ?
                    ORDER BY ts DESC, id DESC
                    LIMIT ?
                    """,
                    (asset, int(limit)),
                ).fetchall()
        return [
            Alert(
                asset=row["asset"],
                kind=row["kind"],
                message=row["message"],
                ts=row["ts"],
            )
            for row in reversed(rows)
        ]

    def prune_alerts(self, before_ts: int) -> int:
        """Delete alerts with ts < before_ts; alert_state is kept."""
        with self._lock:
            conn = self._connection()
            with conn:
                cursor = conn.execute(
                    "DELETE FROM alerts WHERE ts < ?", (int(before_ts),)
                )
                return cursor.rowcount if cursor.rowcount > 0 else 0

    def record_cycle(
        self,
        results: Mapping[str, Any],
        bars: Sequence[BarRecord] | Mapping[str, Sequence[Bar]],
        prices: Sequence[PriceRecord],
        snapshots: Sequence[SnapshotRecord] | Mapping[str, Mapping[str, Any]],
        now: int | float | datetime,
        *,
        alerts: Sequence[Any] = (),
        alert_states: Sequence[Any] = (),
        quotes: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Persist one cycle's prices, bars, snapshots, alerts, states and quotes.

        `bars` may be explicit BarRecord rows or an asset mapping (source is
        inferred from results when possible). `snapshots` may be explicit
        SnapshotRecord rows or an asset mapping (ts defaults to `now`, close
        defaults to the result quote price). `alerts` and `alert_states` are
        persisted in the same transaction as the rest of the cycle.
        """
        cycle_ts = _epoch_seconds(now)

        bar_records: list[BarRecord] = []
        if isinstance(bars, Mapping):
            for asset, asset_bars in bars.items():
                quote = results.get(asset)
                source = getattr(quote, "source", None)
                if source not in SOURCE_INTERVALS:
                    source = "coingecko"
                bar_records.extend(
                    BarRecord(asset, source, SOURCE_INTERVALS[source], bar)
                    for bar in asset_bars
                )
        else:
            bar_records = list(bars)

        snapshot_records: list[SnapshotRecord] = []
        if isinstance(snapshots, Mapping):
            for asset, data in snapshots.items():
                close = data.get("close")
                if close is None:
                    quote = results.get(asset)
                    close = getattr(quote, "price", None)
                snapshot_records.append(
                    SnapshotRecord(
                        asset=asset,
                        ts=int(data.get("ts", cycle_ts)),
                        signal=data.get("signal"),
                        score=data.get("score"),
                        close=close,
                        rsi=data.get("rsi"),
                        ema_gap=data.get("ema_gap"),
                    )
                )
        else:
            snapshot_records = list(snapshots)

        with self._lock:
            conn = self._connection()
            with conn:
                for record in bar_records:
                    self._upsert_bars_locked(
                        conn,
                        record.asset,
                        record.source,
                        record.interval_seconds,
                        [record.bar],
                    )
                self._upsert_prices_locked(conn, prices)
                self._upsert_snapshots_locked(conn, snapshot_records)
                self._upsert_alerts_locked(conn, alerts)
                self._upsert_alert_states_locked(conn, alert_states)
                self._upsert_latest_quotes_locked(conn, quotes or {}, cycle_ts)

    def latest_snapshot_before(
        self, asset: str, ts: int
    ) -> Optional[SnapshotRecord]:
        """Return the most recent snapshot strictly before `ts`, or None."""
        with self._lock:
            conn = self._connection()
            row = conn.execute(
                """
                SELECT asset, ts, signal, score, close, rsi, ema_gap
                FROM snapshots
                WHERE asset = ? AND ts < ?
                ORDER BY ts DESC
                LIMIT 1
                """,
                (asset, int(ts)),
            ).fetchone()
        if row is None:
            return None
        return SnapshotRecord(
            asset=row["asset"],
            ts=row["ts"],
            signal=row["signal"],
            score=row["score"],
            close=row["close"],
            rsi=row["rsi"],
            ema_gap=row["ema_gap"],
        )

    def recent_bars(self, asset: str, limit: int) -> list[Bar]:
        """Return the latest `limit` bars for an asset, oldest first."""
        if limit <= 0:
            return []
        with self._lock:
            conn = self._connection()
            rows = conn.execute(
                """
                SELECT ts, close, high, low, has_ohlc, synthetic_ts
                FROM bars
                WHERE asset = ?
                ORDER BY ts DESC
                LIMIT ?
                """,
                (asset, int(limit)),
            ).fetchall()
        return [
            Bar(
                ts=row["ts"],
                close=row["close"],
                high=row["high"],
                low=row["low"],
                has_ohlc=bool(row["has_ohlc"]),
                synthetic_ts=bool(row["synthetic_ts"]),
            )
            for row in reversed(rows)
        ]

    def bar_range(self, asset: str, since: int, until: int) -> list[Bar]:
        """Return bars with since <= ts <= until, oldest first."""
        with self._lock:
            conn = self._connection()
            rows = conn.execute(
                """
                SELECT ts, close, high, low, has_ohlc, synthetic_ts
                FROM bars
                WHERE asset = ? AND ts >= ? AND ts <= ?
                ORDER BY ts ASC
                """,
                (asset, int(since), int(until)),
            ).fetchall()
        return [
            Bar(
                ts=row["ts"],
                close=row["close"],
                high=row["high"],
                low=row["low"],
                has_ohlc=bool(row["has_ohlc"]),
                synthetic_ts=bool(row["synthetic_ts"]),
            )
            for row in rows
        ]

    def recent_prices(self, asset: str, limit: int) -> list[PriceRecord]:
        """Return the latest `limit` price rows for an asset, oldest first."""
        if limit <= 0:
            return []
        with self._lock:
            conn = self._connection()
            rows = conn.execute(
                """
                SELECT asset, source, ts, kind, price, synthetic_ts
                FROM prices
                WHERE asset = ?
                ORDER BY ts DESC
                LIMIT ?
                """,
                (asset, int(limit)),
            ).fetchall()
        return [
            PriceRecord(
                asset=row["asset"],
                source=row["source"],
                ts=row["ts"],
                kind=row["kind"],
                price=row["price"],
                synthetic_ts=bool(row["synthetic_ts"]),
            )
            for row in reversed(rows)
        ]

    def price_range(
        self, asset: str, since: int, until: int
    ) -> list[PriceRecord]:
        """Return price rows with since <= ts <= until, oldest first."""
        with self._lock:
            conn = self._connection()
            rows = conn.execute(
                """
                SELECT asset, source, ts, kind, price, synthetic_ts
                FROM prices
                WHERE asset = ? AND ts >= ? AND ts <= ?
                ORDER BY ts ASC
                """,
                (asset, int(since), int(until)),
            ).fetchall()
        return [
            PriceRecord(
                asset=row["asset"],
                source=row["source"],
                ts=row["ts"],
                kind=row["kind"],
                price=row["price"],
                synthetic_ts=bool(row["synthetic_ts"]),
            )
            for row in rows
        ]

    @staticmethod
    def _prune_locked(conn: sqlite3.Connection, before_ts: int) -> int:
        deleted = 0
        for table in ("prices", "bars", "snapshots", "alerts"):
            cursor = conn.execute(
                f"DELETE FROM {table} WHERE ts < ?",  # noqa: S608 - fixed table names
                (int(before_ts),),
            )
            deleted += cursor.rowcount if cursor.rowcount > 0 else 0
        return deleted

    def prune(self, before_ts: int) -> int:
        """Delete prices/bars/snapshots/alerts older than before_ts."""
        with self._lock:
            conn = self._connection()
            with conn:
                return self._prune_locked(conn, before_ts)

    def prune_if_due(
        self,
        now: int | float | datetime,
        *,
        retention_days: int = HISTORY_RETENTION_DAYS,
        interval_seconds: int = PRUNE_INTERVAL_SECONDS,
    ) -> bool:
        """Prune old rows when 24 h have elapsed since meta.last_prune_ts."""
        now_ts = _epoch_seconds(now)
        with self._lock:
            conn = self._connection()
            with conn:
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'last_prune_ts'"
                ).fetchone()
                if row is not None:
                    try:
                        last_ts = int(row["value"])
                    except (TypeError, ValueError):
                        last_ts = None
                    if last_ts is not None:
                        age = now_ts - last_ts
                        if 0 <= age < int(interval_seconds):
                            return False
                before_ts = now_ts - int(retention_days) * 86400
                self._prune_locked(conn, before_ts)
                conn.execute(
                    """
                    INSERT INTO meta(key, value) VALUES('last_prune_ts', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (str(now_ts),),
                )
                return True

    def get_meta(self, key: str) -> Optional[str]:
        """Read one meta value, or None if the key does not exist."""
        with self._lock:
            conn = self._connection()
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        """Insert or replace one meta value."""
        with self._lock:
            conn = self._connection()
            with conn:
                conn.execute(
                    """
                    INSERT INTO meta(key, value) VALUES(?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, str(value)),
                )

    def delete_meta(self, key: str) -> None:
        """Delete one meta value if it exists."""
        with self._lock:
            conn = self._connection()
            with conn:
                conn.execute("DELETE FROM meta WHERE key = ?", (key,))


def open_default_store() -> Optional[HistoryStore]:
    """Open history at the state path, then temp fallback, else None."""
    candidates = [
        default_history_path(),
        Path(tempfile.gettempdir()) / f"{APP_DIR_NAME}-history.db",
    ]
    errors: list[str] = []
    for path in candidates:
        store = HistoryStore(path)
        try:
            store.open()
            return store
        except (OSError, sqlite3.Error) as exc:
            logger.warning("Cannot open history store at %s: %s", path, exc)
            try:
                store.close()
            except Exception:  # noqa: BLE001 - closing a failed open
                pass
            errors.append(f"{path}: {exc}")
    logger.error(
        "History persistence disabled for this session: %s", "; ".join(errors)
    )
    return None


def seed_marker_is_due(raw: Optional[str], now_ts: int) -> bool:
    """Whether an asset needs a history seed import."""
    if not raw:
        return True
    try:
        marker = json.loads(raw)
        marked_ts = int(marker["ts"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return True
    age = int(now_ts) - marked_ts
    return not (0 <= age < SEED_REFRESH_INTERVAL_SECONDS)
