"""Offline signal backtest over canonical SQLite bars.

The backtest reuses the exact 21-bar signal contract from ``analysis.py``
and reads the same canonical bars as the dashboard. It never performs
network requests unless the opt-in ``--backfill`` flag is used.

All timestamps are UTC unix seconds. Forward returns use wall-clock
horizons: the exit is the close of the first bar with
``ts >= test_ts + horizon_hours * 3600``.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import io
import json
import logging
import math
import sqlite3
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from dashboard.analysis import (
    ATR_MIN_HISTORY,
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    SIGNAL_WINDOW,
    TechnicalSignal,
    atr_percent,
    technical_signal,
)
from dashboard.api.coingecko import coingecko_headers
from dashboard.config import (
    COINGECKO_BASE_URL,
    COINGECKO_VS_CURRENCY,
    default_history_path,
)
from dashboard.i18n import configure_language, signal_label, t
from dashboard.models import to_finite_float
from dashboard.series import SOURCE_INTERVALS, Bar, PricePoint, resample_bars
from dashboard.storage import HistoryStore
from dashboard.watchlist import load_watchlist

DEFAULT_STEP_HOURS = 24.0
DEFAULT_HORIZON_HOURS = 24.0
MAX_HORIZON_HOURS = 8760.0
MAX_HORIZONS = 5
BACKTEST_SCHEMA_VERSION = 2
DEFAULT_FLAT_ATR_MULTIPLE = 0.25
DEFAULT_SCORE_THRESHOLDS = (1, 2, 3)

WARMUP_SECONDS = 24 * 3600
FALLBACK_FLAT_BAND_PERCENT = 0.25
MIN_FLAT_BAND_PERCENT = 0.10
SIGNAL_ALL = "ALL"
ASSET_ALL = "ALL"

IN_SAMPLE = "in_sample"
OUT_OF_SAMPLE = "out_of_sample"
SPLIT_ALL = "all"

FIXED_METRIC_COLUMNS = (
    "asset",
    "signal",
    "n",
    "hit_rate",
    "ci_low",
    "ci_high",
    "avg_return_pct",
    "median_return_pct",
    "best_return_pct",
    "worst_return_pct",
    "max_adverse_excursion_pct",
)
CSV_COLUMNS = FIXED_METRIC_COLUMNS + (
    "threshold",
    "split",
    "horizon_hours",
    "schema_version",
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AssetBars:
    """Canonical bars for one asset and their stored interval."""

    asset: str
    interval_seconds: int
    bars: list[Bar]


@dataclass(frozen=True)
class TestPoint:
    """One evaluated test point with its signal, outcome and flat flag."""

    __test__ = False

    asset: str
    ts: int
    signal: str
    score: int
    return_pct: float
    mae_pct: float
    flat: bool
    horizon_hours: float = DEFAULT_HORIZON_HOURS


@dataclass(frozen=True)
class MetricRow:
    """One metrics row for the text, CSV or JSON output."""

    asset: str
    signal: str
    n: int
    hit_rate: Optional[float]
    ci_low: Optional[float]
    ci_high: Optional[float]
    avg_return_pct: Optional[float]
    median_return_pct: Optional[float]
    best_return_pct: Optional[float]
    worst_return_pct: Optional[float]
    max_adverse_excursion_pct: Optional[float]
    threshold: Optional[int] = None
    split: str = SPLIT_ALL
    horizon_hours: float = DEFAULT_HORIZON_HOURS

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict with rounded floats."""
        def _round(value: Optional[float]) -> Optional[float]:
            return None if value is None else round(float(value), 6)

        return {
            "asset": self.asset,
            "signal": self.signal,
            "n": self.n,
            "hit_rate": _round(self.hit_rate),
            "ci_low": _round(self.ci_low),
            "ci_high": _round(self.ci_high),
            "avg_return_pct": _round(self.avg_return_pct),
            "median_return_pct": _round(self.median_return_pct),
            "best_return_pct": _round(self.best_return_pct),
            "worst_return_pct": _round(self.worst_return_pct),
            "max_adverse_excursion_pct": _round(self.max_adverse_excursion_pct),
            "threshold": self.threshold,
            "split": self.split,
            "horizon_hours": self.horizon_hours,
        }


@dataclass(frozen=True)
class BacktestResult:
    """Rows plus the evaluated points and configuration of one backtest."""

    rows: list[MetricRow]
    points: list[TestPoint]
    assets: list[str]
    step_hours: float = DEFAULT_STEP_HOURS
    horizon_hours: float = DEFAULT_HORIZON_HOURS
    flat_atr_multiple: float = DEFAULT_FLAT_ATR_MULTIPLE
    score_thresholds: tuple[int, ...] = DEFAULT_SCORE_THRESHOLDS
    since_date: Optional[str] = None
    until_date: Optional[str] = None
    horizon_hours_list: tuple[float, ...] = ()

    def all_horizons(self) -> tuple[float, ...]:
        """Return every configured horizon, including the legacy single one."""
        return self.horizon_hours_list or (self.horizon_hours,)

    @property
    def overlap_warning(self) -> bool:
        return any(
            float(self.step_hours) < float(horizon)
            for horizon in self.all_horizons()
        )


def wilson_ci(
    hits: int, n: int, z: float = 1.96
) -> tuple[Optional[float], Optional[float]]:
    """Wilson score 95% interval for a hit proportion; None when n == 0."""
    if n <= 0:
        return None, None
    p = hits / n
    denominator = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denominator
    half = z * math.sqrt(
        (p * (1.0 - p) + z * z / (4.0 * n)) / n
    ) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def classify_score(score: int, threshold: int) -> str:
    """Map a composite score to COMPRA/VENDA/MANTER for one threshold."""
    if threshold <= 0:
        raise ValueError("threshold must be positive")
    if score >= threshold:
        return SIGNAL_BUY
    if score <= -threshold:
        return SIGNAL_SELL
    return SIGNAL_HOLD


def flat_band_percent(
    window_bars: Sequence[Bar], flat_atr_multiple: float
) -> float:
    """Return the flat band (%) from ATR14% or the fixed fallback.

    The band is ``flat_atr_multiple * ATR14%`` when ATR is available, else
    0.25%, and never below 0.10%.
    """
    if flat_atr_multiple < 0:
        raise ValueError("flat_atr_multiple must be >= 0")
    atr = atr_percent(window_bars)
    if atr is not None and math.isfinite(atr.value_percent):
        band = float(flat_atr_multiple) * atr.value_percent
    else:
        band = FALLBACK_FLAT_BAND_PERCENT
    return max(MIN_FLAT_BAND_PERCENT, band)


def _signal_for_index(
    bars: Sequence[Bar], index: int
) -> Optional[TechnicalSignal]:
    if index + 1 < SIGNAL_WINDOW:
        return None
    window = bars[index - SIGNAL_WINDOW + 1 : index + 1]
    closes = [float(bar.close) for bar in window]
    if any(not math.isfinite(close) for close in closes):
        return None
    return technical_signal(closes)


def validate_horizons(
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
    horizon_hours_list: Optional[Sequence[float]] = None,
) -> tuple[float, ...]:
    """Validate and return the forward horizons in ascending order."""
    if horizon_hours_list is None:
        raw_values: Sequence[Any] = (horizon_hours,)
    else:
        raw_values = list(horizon_hours_list)
        if not raw_values:
            raise ValueError("at least one horizon is required")
    if len(raw_values) > MAX_HORIZONS:
        raise ValueError(f"at most {MAX_HORIZONS} horizons are allowed")
    values: list[float] = []
    for raw in raw_values:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"invalid horizon: {raw!r}") from None
        if not math.isfinite(value) or value <= 0:
            raise ValueError("horizon_hours must be finite and > 0")
        if value > MAX_HORIZON_HOURS:
            raise ValueError(
                f"horizon_hours must be <= {MAX_HORIZON_HOURS:g}"
            )
        values.append(value)
    if len(set(values)) != len(values):
        raise ValueError("horizons must be unique")
    if any(right <= left for left, right in zip(values, values[1:])):
        raise ValueError("horizons must be sorted in ascending order")
    return tuple(values)


def build_test_points(
    asset: str,
    bars: Sequence[Bar],
    *,
    step_hours: float = DEFAULT_STEP_HOURS,
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
    flat_atr_multiple: float = DEFAULT_FLAT_ATR_MULTIPLE,
    since_ts: Optional[int] = None,
    until_ts: Optional[int] = None,
) -> list[TestPoint]:
    """Evaluate test points for one asset using only bars known at each point.

    The first test bar is at least 24 h after the effective range start
    (``max(first bar, since_ts)`` or the first bar), then every
    ``step_hours``. Each signal uses the last 21 bars ending at the test bar.
    """
    if step_hours <= 0:
        raise ValueError("step_hours must be > 0")
    if horizon_hours <= 0:
        raise ValueError("horizon_hours must be > 0")
    if flat_atr_multiple < 0:
        raise ValueError("flat_atr_multiple must be >= 0")

    timeline = sorted(
        (
            bar
            for bar in bars
            if until_ts is None or int(bar.ts) <= int(until_ts)
        ),
        key=lambda item: int(item.ts),
    )
    if not timeline:
        return []

    first_ts = int(timeline[0].ts)
    range_start = (
        max(first_ts, int(since_ts)) if since_ts is not None else first_ts
    )
    next_target = float(range_start) + WARMUP_SECONDS
    step_seconds = float(step_hours) * 3600.0
    horizon_seconds = float(horizon_hours) * 3600.0
    timestamps = [int(bar.ts) for bar in timeline]

    points: list[TestPoint] = []
    for index, bar in enumerate(timeline):
        ts = int(bar.ts)
        if ts < next_target:
            continue
        next_target = ts + step_seconds

        entry = float(bar.close)
        if not math.isfinite(entry) or entry == 0.0:
            continue
        signal = _signal_for_index(timeline, index)
        if signal is None:
            continue

        target_ts = ts + horizon_seconds
        exit_index = bisect.bisect_left(
            timestamps, target_ts, lo=index + 1
        )
        if exit_index >= len(timeline):
            continue
        exit_close = float(timeline[exit_index].close)
        if not math.isfinite(exit_close):
            continue

        return_pct = (exit_close / entry - 1.0) * 100.0
        if not math.isfinite(return_pct):
            continue

        segment = timeline[index : exit_index + 1]
        finite_closes = [
            float(item.close)
            for item in segment
            if math.isfinite(float(item.close))
        ]
        if not finite_closes:
            continue
        mae_pct = (min(finite_closes) / entry - 1.0) * 100.0
        if not math.isfinite(mae_pct):
            continue

        atr_window = timeline[
            max(0, index - ATR_MIN_HISTORY + 1) : index + 1
        ]
        band = flat_band_percent(atr_window, flat_atr_multiple)
        flat = abs(return_pct) <= band

        points.append(
            TestPoint(
                asset=asset,
                ts=ts,
                signal=signal.label,
                score=signal.score,
                return_pct=return_pct,
                mae_pct=mae_pct,
                flat=flat,
                horizon_hours=float(horizon_hours),
            )
        )
    return points


def _assigned_signal(point: TestPoint, threshold: Optional[int]) -> str:
    if threshold is None:
        return point.signal
    return classify_score(point.score, threshold)


def _is_hit(signal: str, point: TestPoint) -> bool:
    if signal == SIGNAL_BUY:
        return point.return_pct > 0
    if signal == SIGNAL_SELL:
        return point.return_pct < 0
    return point.flat


def compute_metrics(
    points: Sequence[TestPoint],
    signal_class: str,
    *,
    asset: str = ASSET_ALL,
    threshold: Optional[int] = None,
    split: str = SPLIT_ALL,
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
) -> MetricRow:
    """Compute count, hit rate, Wilson CI and return/MAE metrics."""
    if signal_class not in (
        SIGNAL_BUY,
        SIGNAL_SELL,
        SIGNAL_HOLD,
        SIGNAL_ALL,
    ):
        raise ValueError(f"unknown signal class: {signal_class}")

    if signal_class == SIGNAL_ALL:
        selected = list(points)
        hits = sum(
            1
            for point in selected
            if _is_hit(_assigned_signal(point, threshold), point)
        )
    else:
        selected = [
            point
            for point in points
            if _assigned_signal(point, threshold) == signal_class
        ]
        hits = sum(1 for point in selected if _is_hit(signal_class, point))

    n = len(selected)
    if n == 0:
        return MetricRow(
            asset=asset,
            signal=signal_class,
            n=0,
            hit_rate=None,
            ci_low=None,
            ci_high=None,
            avg_return_pct=None,
            median_return_pct=None,
            best_return_pct=None,
            worst_return_pct=None,
            max_adverse_excursion_pct=None,
            threshold=threshold,
            split=split,
            horizon_hours=horizon_hours,
        )

    returns = [point.return_pct for point in selected]
    maes = [point.mae_pct for point in selected]
    hit_rate = hits / n
    ci_low, ci_high = wilson_ci(hits, n)
    return MetricRow(
        asset=asset,
        signal=signal_class,
        n=n,
        hit_rate=hit_rate,
        ci_low=ci_low,
        ci_high=ci_high,
        avg_return_pct=statistics.fmean(returns),
        median_return_pct=statistics.median(returns),
        best_return_pct=max(returns),
        worst_return_pct=min(returns),
        max_adverse_excursion_pct=min(maes),
        threshold=threshold,
        split=split,
        horizon_hours=horizon_hours,
    )


def split_points(
    points: Sequence[TestPoint],
) -> tuple[list[TestPoint], list[TestPoint]]:
    """Split one asset's points chronologically 70% in-sample / 30% out."""
    ordered = list(points)
    n = len(ordered)
    if n == 0:
        return [], []
    if n == 1:
        return ordered, []
    split = int(n * 0.7)
    split = min(n - 1, max(1, split))
    return ordered[:split], ordered[split:]


def run_backtest(
    asset_bars: Sequence[AssetBars],
    *,
    step_hours: float = DEFAULT_STEP_HOURS,
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
    horizon_hours_list: Optional[Sequence[float]] = None,
    flat_atr_multiple: float = DEFAULT_FLAT_ATR_MULTIPLE,
    score_thresholds: Sequence[int] = DEFAULT_SCORE_THRESHOLDS,
    since_ts: Optional[int] = None,
    until_ts: Optional[int] = None,
    since_date: Optional[str] = None,
    until_date: Optional[str] = None,
) -> BacktestResult:
    """Run the full per-asset, overall and threshold-sweep backtest."""
    thresholds = tuple(int(value) for value in score_thresholds)
    for threshold in thresholds:
        if threshold <= 0:
            raise ValueError("score thresholds must be positive integers")
    horizons = validate_horizons(horizon_hours, horizon_hours_list)

    assets = sorted(asset_bars, key=lambda item: item.asset)
    asset_names = [item.asset for item in assets]
    all_points: list[TestPoint] = []
    rows: list[MetricRow] = []
    classes = (SIGNAL_BUY, SIGNAL_SELL, SIGNAL_HOLD, SIGNAL_ALL)
    for horizon in horizons:
        points_by_asset: dict[str, list[TestPoint]] = {}
        horizon_points: list[TestPoint] = []
        for item in assets:
            points = build_test_points(
                item.asset,
                item.bars,
                step_hours=step_hours,
                horizon_hours=horizon,
                flat_atr_multiple=flat_atr_multiple,
                since_ts=since_ts,
                until_ts=until_ts,
            )
            points_by_asset[item.asset] = points
            horizon_points.extend(points)
        all_points.extend(horizon_points)

        if not asset_names:
            continue
        for asset_name in asset_names:
            points = points_by_asset[asset_name]
            for signal_class in classes:
                rows.append(
                    compute_metrics(
                        points,
                        signal_class,
                        asset=asset_name,
                        split=SPLIT_ALL,
                        horizon_hours=horizon,
                    )
                )
        for signal_class in classes:
            rows.append(
                compute_metrics(
                    horizon_points,
                    signal_class,
                    asset=ASSET_ALL,
                    split=SPLIT_ALL,
                    horizon_hours=horizon,
                )
            )

        for threshold in thresholds:
            for asset_name in asset_names:
                in_sample, out_sample = split_points(
                    points_by_asset[asset_name]
                )
                for split_name, pool in (
                    (IN_SAMPLE, in_sample),
                    (OUT_OF_SAMPLE, out_sample),
                ):
                    for signal_class in classes:
                        rows.append(
                            compute_metrics(
                                pool,
                                signal_class,
                                asset=asset_name,
                                threshold=threshold,
                                split=split_name,
                                horizon_hours=horizon,
                            )
                        )

    return BacktestResult(
        rows=rows,
        points=all_points,
        assets=asset_names,
        step_hours=float(step_hours),
        horizon_hours=horizons[0],
        flat_atr_multiple=float(flat_atr_multiple),
        score_thresholds=thresholds,
        since_date=since_date,
        until_date=until_date,
        horizon_hours_list=horizons,
    )


def load_asset_bars(
    db_path: Path | str, *, until_ts: Optional[int] = None
) -> list[AssetBars]:
    """Read canonical bars per asset from SQLite, including archived assets.

    When an asset has rows under multiple intervals (for example after a
    backfill), the interval with the most rows wins (ties prefer the smaller
    interval). The database is opened read-only and never created here.
    """
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(str(path))

    uri = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        groups = conn.execute(
            """
            SELECT asset, interval_seconds, COUNT(*) AS n
            FROM bars
            GROUP BY asset, interval_seconds
            ORDER BY asset, interval_seconds
            """
        ).fetchall()
        selected: dict[str, tuple[int, int]] = {}
        for row in groups:
            asset = row["asset"]
            interval = int(row["interval_seconds"])
            count = int(row["n"])
            current = selected.get(asset)
            if (
                current is None
                or (count, -interval) > (current[0], -current[1])
            ):
                selected[asset] = (count, interval)

        result: list[AssetBars] = []
        for asset in sorted(selected):
            interval = selected[asset][1]
            query = (
                "SELECT ts, close, high, low, has_ohlc, synthetic_ts "
                "FROM bars WHERE asset = ? AND interval_seconds = ?"
            )
            params: list[Any] = [asset, interval]
            if until_ts is not None:
                query += " AND ts <= ?"
                params.append(int(until_ts))
            query += " ORDER BY ts ASC"
            rows = conn.execute(query, params).fetchall()
            bars = [
                Bar(
                    ts=int(row["ts"]),
                    close=float(row["close"]),
                    high=(
                        float(row["high"])
                        if row["high"] is not None
                        else None
                    ),
                    low=(
                        float(row["low"])
                        if row["low"] is not None
                        else None
                    ),
                    has_ohlc=bool(row["has_ohlc"]),
                    synthetic_ts=bool(row["synthetic_ts"]),
                )
                for row in rows
            ]
            result.append(
                AssetBars(
                    asset=asset,
                    interval_seconds=interval,
                    bars=bars,
                )
            )
        return result
    finally:
        conn.close()


def normalize_asset_filters(
    values: Sequence[str],
    specs: Sequence[Any],
    available_assets: Sequence[str],
) -> list[str]:
    """Normalise asset keys case-insensitively to watchlist/DB convention."""
    mapping: dict[str, str] = {}
    for spec in specs:
        mapping[spec.key.casefold()] = spec.key
    for asset in available_assets:
        mapping.setdefault(asset.casefold(), asset)

    normalized: list[str] = []
    for value in values:
        token = str(value).strip()
        if not token:
            continue
        resolved = mapping.get(token.casefold(), token)
        if resolved not in normalized:
            normalized.append(resolved)
    return normalized


def _fetch_coingecko_points(
    asset_id: str, since_ts: int, until_ts: int
) -> list[PricePoint]:
    """Fetch one crypto range from CoinGecko market_chart/range (opt-in)."""
    import requests

    url = f"{COINGECKO_BASE_URL}/coins/{asset_id}/market_chart/range"
    response = requests.get(
        url,
        params={
            "vs_currency": COINGECKO_VS_CURRENCY,
            "from": int(since_ts),
            "to": int(until_ts),
        },
        headers=coingecko_headers(),
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    raw_prices = payload.get("prices") if isinstance(payload, dict) else None
    points: list[PricePoint] = []
    for entry in raw_prices or []:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        ts_ms = to_finite_float(entry[0])
        price = to_finite_float(entry[1])
        if ts_ms is None or price is None:
            continue
        ts = int(ts_ms // 1000)
        if ts < since_ts or ts > until_ts:
            continue
        points.append(PricePoint(ts=ts, price=price, synthetic_ts=False))
    return points


def _fetch_yahoo_points(
    symbol: str, since_ts: int, until_ts: int
) -> list[PricePoint]:
    """Fetch one stock chart range from Yahoo (opt-in backfill)."""
    import requests

    end = int(until_ts)
    start = int(since_ts)
    range_value, interval_value = (
        ("5y", "1d") if end - start > 365 * 86400 else ("1y", "1h")
    )
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    response = requests.get(
        url,
        params={
            "range": range_value,
            "interval": interval_value,
            "includePrePost": "false",
        },
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        },
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    results = data.get("chart", {}).get("result", []) if isinstance(data, dict) else []
    if not results:
        return []
    entry = results[0]
    timestamps = entry.get("timestamp")
    indicators = entry.get("indicators") or {}
    quotes = indicators.get("quote") or []
    block = quotes[0] if quotes and isinstance(quotes[0], dict) else {}
    closes = block.get("close")
    highs = block.get("high")
    lows = block.get("low")
    if not isinstance(timestamps, list) or not isinstance(closes, list):
        return []
    points: list[PricePoint] = []
    for index in range(min(len(timestamps), len(closes))):
        ts_value = to_finite_float(timestamps[index])
        close = to_finite_float(closes[index])
        if ts_value is None or close is None:
            continue
        ts = int(ts_value)
        if ts < since_ts or ts > until_ts:
            continue
        high = to_finite_float(
            highs[index] if isinstance(highs, list) and index < len(highs) else None
        )
        low = to_finite_float(
            lows[index] if isinstance(lows, list) and index < len(lows) else None
        )
        points.append(
            PricePoint(
                ts=ts,
                price=close,
                high=high,
                low=low,
                synthetic_ts=False,
            )
        )
    return points


def backfill_history(
    db_path: Path | str,
    *,
    assets: Optional[Sequence[str]] = None,
    since_ts: Optional[int] = None,
    until_ts: Optional[int] = None,
) -> dict[str, int]:
    """Opt-in one-time history fetch stored as canonical bars.

    Crypto uses CoinGecko ``market_chart/range``; stocks use Yahoo
    ``chart?range=1y|5y``. Bars are resampled to the canonical source
    interval (crypto 1 h, stocks 15 min) so existing queries keep working.
    """
    watchlist = load_watchlist()
    specs = list(watchlist.all_specs())
    if assets:
        wanted = {token.strip().casefold() for token in assets if token.strip()}
        specs = [spec for spec in specs if spec.key.casefold() in wanted]

    end_ts = int(until_ts) if until_ts is not None else int(time.time())
    start_ts = (
        int(since_ts) if since_ts is not None else end_ts - 365 * 86400
    )
    counts: dict[str, int] = {}
    store = HistoryStore(db_path)
    store.open()
    try:
        for spec in specs:
            source = "coingecko" if spec.kind == "crypto" else "yfinance"
            interval = SOURCE_INTERVALS[source]
            try:
                if spec.kind == "crypto":
                    points = _fetch_coingecko_points(spec.key, start_ts, end_ts)
                else:
                    points = _fetch_yahoo_points(spec.key, start_ts, end_ts)
                bars = resample_bars(points, interval)
                if not bars:
                    continue
                store.upsert_bars(
                    spec.key,
                    bars,
                    source=source,
                    interval_seconds=interval,
                )
                counts[spec.key] = len(bars)
            except Exception as exc:  # noqa: BLE001 - one asset failure is isolated
                logger.warning("Backfill failed for %s: %s", spec.key, exc)
    finally:
        store.close()
    return counts


def _fmt_rate(value: Optional[float]) -> str:
    return "-" if value is None else f"{value * 100.0:.1f}"


def _fmt_ci(row: MetricRow) -> str:
    if row.ci_low is None or row.ci_high is None:
        return "-"
    return f"{row.ci_low * 100.0:.1f}-{row.ci_high * 100.0:.1f}"


def _fmt_signed(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:+.2f}"


def _metric_cells(row: MetricRow) -> tuple[str, ...]:
    return (
        str(row.n),
        _fmt_rate(row.hit_rate),
        _fmt_ci(row),
        _fmt_signed(row.avg_return_pct),
        _fmt_signed(row.median_return_pct),
        _fmt_signed(row.best_return_pct),
        _fmt_signed(row.worst_return_pct),
        _fmt_signed(row.max_adverse_excursion_pct),
    )


def _format_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    right_aligned: Sequence[bool],
) -> str:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def render(cells: Sequence[str]) -> str:
        parts = []
        for index, cell in enumerate(cells):
            parts.append(
                cell.rjust(widths[index])
                if right_aligned[index]
                else cell.ljust(widths[index])
            )
        return "  ".join(parts).rstrip()

    lines = [render(list(headers))]
    lines.append("  ".join("-" * width for width in widths))
    lines.extend(render(list(row)) for row in rows)
    return "\n".join(lines)


def _split_label(split: str) -> str:
    if split == IN_SAMPLE:
        return t("bt_split_in")
    if split == OUT_OF_SAMPLE:
        return t("bt_split_out")
    return split


def format_text(result: BacktestResult) -> str:
    """Render the aligned text tables and warning footer."""
    lines: list[str] = []
    if result.overlap_warning:
        horizons = result.all_horizons()
        if len(horizons) == 1:
            lines.append(
                t(
                    "bt_overlap_warning",
                    step=result.step_hours,
                    horizon=horizons[0],
                )
            )
        else:
            lines.append(
                t(
                    "bt_overlap_warning_many",
                    step=result.step_hours,
                    horizons=", ".join(f"{value:g}" for value in horizons),
                )
            )
        lines.append("")

    base_rows = [row for row in result.rows if row.threshold is None]
    sweep_rows = [row for row in result.rows if row.threshold is not None]

    if not result.assets:
        lines.append(t("bt_no_bars"))
    else:
        base_headers = (
            t("bt_col_asset"),
            t("bt_col_horizon"),
            t("bt_col_signal"),
            t("bt_col_n"),
            t("bt_col_hit"),
            t("bt_col_ci"),
            t("bt_col_avg"),
            t("bt_col_median"),
            t("bt_col_best"),
            t("bt_col_worst"),
            t("bt_col_mae"),
        )
        base_right = (
            False, True, False, True, True, True, True, True, True, True, True
        )
        base_values = [
            (
                row.asset,
                f"{row.horizon_hours:g}",
                signal_label(row.signal),
                *_metric_cells(row),
            )
            for row in base_rows
        ]
        lines.append(t("bt_title"))
        lines.append(_format_table(base_headers, base_values, base_right))
        if not result.points:
            lines.append(t("bt_no_points"))
        if sweep_rows:
            lines.append("")
            lines.append(t("bt_sweep_title"))
            sweep_headers = (
                t("bt_col_threshold"),
                t("bt_col_split"),
                t("bt_col_asset"),
                t("bt_col_horizon"),
                t("bt_col_signal"),
                t("bt_col_n"),
                t("bt_col_hit"),
                t("bt_col_ci"),
                t("bt_col_avg"),
                t("bt_col_median"),
                t("bt_col_best"),
                t("bt_col_worst"),
                t("bt_col_mae"),
            )
            sweep_right = (
                True,
                False,
                False,
                True,
                False,
                True,
                True,
                True,
                True,
                True,
                True,
                True,
                True,
            )
            sweep_values = [
                (
                    str(row.threshold),
                    _split_label(row.split),
                    row.asset,
                    f"{row.horizon_hours:g}",
                    signal_label(row.signal),
                    *_metric_cells(row),
                )
                for row in sweep_rows
            ]
            lines.append(
                _format_table(sweep_headers, sweep_values, sweep_right)
            )

    lines.append("")
    lines.append(t("bt_warning"))
    return "\n".join(lines)


def format_csv(rows: Sequence[MetricRow]) -> str:
    """Render versioned CSV with metrics plus context columns."""
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=CSV_COLUMNS, lineterminator="\n"
    )
    writer.writeheader()
    for row in rows:
        data = row.to_dict()
        data["schema_version"] = BACKTEST_SCHEMA_VERSION
        writer.writerow(
            {
                key: (
                    ""
                    if value is None
                    else (
                        f"{value:.6f}"
                        if isinstance(value, float)
                        else value
                    )
                )
                for key, value in data.items()
            }
        )
    return buffer.getvalue()


def format_json(result: BacktestResult) -> str:
    """Render JSON with metadata, overlap note and fixed row fields."""
    payload: dict[str, Any] = {
        "schema_version": BACKTEST_SCHEMA_VERSION,
        "step_hours": result.step_hours,
        "horizon_hours": result.horizon_hours,
        "horizons_hours": list(result.all_horizons()),
        "flat_atr_multiple": result.flat_atr_multiple,
        "score_thresholds": list(result.score_thresholds),
        "since": result.since_date,
        "until": result.until_date,
        "overlap_warning": result.overlap_warning,
        "warning": t("bt_json_warning"),
        "rows": [row.to_dict() for row in result.rows],
    }
    if result.overlap_warning:
        payload["overlap_note"] = t("bt_overlap_note")
    return json.dumps(payload, indent=2)


def _parse_cli_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            t("bt_err_date", value=value)
        ) from exc


def _parse_horizons(value: str) -> tuple[float, ...]:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        raise argparse.ArgumentTypeError(t("bt_err_horizons_empty"))
    if len(parts) > MAX_HORIZONS:
        raise argparse.ArgumentTypeError(
            t("bt_err_horizons_count", max=MAX_HORIZONS)
        )
    values: list[float] = []
    for part in parts:
        try:
            horizon = float(part)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                t("bt_err_horizon_invalid", value=part)
            ) from exc
        if not math.isfinite(horizon) or horizon <= 0:
            raise argparse.ArgumentTypeError(t("bt_err_horizon_positive"))
        if horizon > MAX_HORIZON_HOURS:
            raise argparse.ArgumentTypeError(
                t("bt_err_horizon_max", max=MAX_HORIZON_HOURS)
            )
        values.append(horizon)
    if len(set(values)) != len(values):
        raise argparse.ArgumentTypeError(t("bt_err_horizons_duplicate"))
    if any(right <= left for left, right in zip(values, values[1:])):
        raise argparse.ArgumentTypeError(t("bt_err_horizons_unsorted"))
    return tuple(values)


def _parse_thresholds(value: str) -> tuple[int, ...]:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        raise argparse.ArgumentTypeError(t("bt_err_thresholds_empty"))
    values: list[int] = []
    for part in parts:
        try:
            threshold = int(part)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                t("bt_err_threshold_invalid", value=part)
            ) from exc
        if threshold <= 0:
            raise argparse.ArgumentTypeError(t("bt_err_threshold_positive"))
        if threshold not in values:
            values.append(threshold)
    return tuple(values)


def _utc_start_of_day(day: date) -> int:
    return int(
        datetime.combine(day, datetime_time.min, tzinfo=timezone.utc).timestamp()
    )


def _utc_end_of_day(day: date) -> int:
    next_day = day + timedelta(days=1)
    return int(
        datetime.combine(
            next_day, datetime_time.min, tzinfo=timezone.utc
        ).timestamp()
    ) - 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m dashboard.backtest",
        description=t("bt_desc"),
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        metavar="PATH",
        help=t("bt_help_db"),
    )
    parser.add_argument(
        "--asset",
        action="append",
        nargs="+",
        metavar="KEY",
        help=t("bt_help_asset"),
    )
    parser.add_argument(
        "--since",
        type=_parse_cli_date,
        default=None,
        metavar="YYYY-MM-DD",
        help=t("bt_help_since"),
    )
    parser.add_argument(
        "--until",
        type=_parse_cli_date,
        default=None,
        metavar="YYYY-MM-DD",
        help=t("bt_help_until"),
    )
    parser.add_argument(
        "--step-hours",
        type=float,
        default=DEFAULT_STEP_HOURS,
        metavar="N",
        help=t("bt_help_step"),
    )
    parser.add_argument(
        "--horizon-hours",
        type=float,
        default=None,
        metavar="H",
        help=t("bt_help_horizon"),
    )
    parser.add_argument(
        "--horizons-hours",
        type=_parse_horizons,
        default=None,
        metavar="H1,H2,...",
        help=t("bt_help_horizons"),
    )
    parser.add_argument(
        "--format",
        choices=("text", "csv", "json"),
        default="text",
        help=t("bt_help_format"),
    )
    parser.add_argument(
        "--score-thresholds",
        type=_parse_thresholds,
        default=DEFAULT_SCORE_THRESHOLDS,
        metavar="1,2,3",
        help=t("bt_help_thresholds"),
    )
    parser.add_argument(
        "--flat-atr-multiple",
        type=float,
        default=DEFAULT_FLAT_ATR_MULTIPLE,
        metavar="M",
        help=t("bt_help_flat"),
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help=t("bt_help_backfill"),
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point; returns a process exit code (no live network by default)."""
    configure_language()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.step_hours <= 0:
        parser.error(t("bt_err_step"))
    if args.horizon_hours is not None and args.horizons_hours is not None:
        parser.error(t("bt_err_horizons_conflict"))
    if args.horizons_hours is not None:
        horizons = args.horizons_hours
    else:
        single = (
            args.horizon_hours
            if args.horizon_hours is not None
            else DEFAULT_HORIZON_HOURS
        )
        if not math.isfinite(single) or single <= 0:
            parser.error(t("bt_err_horizon"))
        if single > MAX_HORIZON_HOURS:
            parser.error(t("bt_err_horizon_max", max=MAX_HORIZON_HOURS))
        horizons = (single,)
    if args.flat_atr_multiple < 0:
        parser.error(t("bt_err_flat"))
    if args.since is not None and args.until is not None and args.since > args.until:
        parser.error(t("bt_err_since_until"))

    db_path = args.db if args.db is not None else default_history_path()
    asset_tokens = [
        token
        for group in (args.asset or [])
        for token in group
    ]
    since_ts = _utc_start_of_day(args.since) if args.since else None
    until_ts = _utc_end_of_day(args.until) if args.until else None

    if args.backfill:
        try:
            counts = backfill_history(
                db_path,
                assets=asset_tokens,
                since_ts=since_ts,
                until_ts=until_ts,
            )
        except Exception as exc:  # noqa: BLE001 - backfill is optional
            print(t("bt_err_backfill", error=exc), file=sys.stderr)
        else:
            for key, count in counts.items():
                print(t("bt_backfilled", key=key, count=count), file=sys.stderr)

    if not db_path.exists():
        print(t("bt_db_not_found", path=db_path), file=sys.stderr)
        return 1
    try:
        asset_bars = load_asset_bars(db_path, until_ts=until_ts)
    except (sqlite3.Error, OSError, ValueError) as exc:
        print(t("bt_db_unreadable", path=db_path, error=exc), file=sys.stderr)
        return 1

    watchlist = load_watchlist()
    normalized = normalize_asset_filters(
        asset_tokens,
        watchlist.all_specs(),
        [item.asset for item in asset_bars],
    )
    if normalized:
        wanted = set(normalized)
        asset_bars = [item for item in asset_bars if item.asset in wanted]

    result = run_backtest(
        asset_bars,
        step_hours=args.step_hours,
        horizon_hours=horizons[0],
        horizon_hours_list=horizons if len(horizons) > 1 else None,
        flat_atr_multiple=args.flat_atr_multiple,
        score_thresholds=args.score_thresholds,
        since_ts=since_ts,
        until_ts=until_ts,
        since_date=args.since.isoformat() if args.since else None,
        until_date=args.until.isoformat() if args.until else None,
    )

    if args.format == "json":
        print(format_json(result))
        return 0
    if args.format == "csv":
        if result.overlap_warning:
            print(
                t("bt_overlap_stderr", note=t("bt_overlap_note")),
                file=sys.stderr,
            )
        sys.stdout.write(format_csv(result.rows))
        return 0
    print(format_text(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
