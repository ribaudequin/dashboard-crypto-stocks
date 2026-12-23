"""Canonical price series and bar resampling shared by every consumer."""

import math
from dataclasses import dataclass
from typing import Sequence

SOURCE_INTERVALS = {"coingecko": 3600, "yfinance": 900}


@dataclass(frozen=True)
class PricePoint:
    """One raw price sample with an optional source OHLC range."""

    ts: int
    price: float
    high: float | None = None
    low: float | None = None
    synthetic_ts: bool = False


@dataclass(frozen=True)
class PriceSeries:
    """A source price series: points plus their native bucket interval."""

    points: list[PricePoint]
    interval_seconds: int
    synthetic_ts: bool


@dataclass(frozen=True)
class Bar:
    """Canonical UTC-bucketed bar used by indicators, storage and backtests."""

    ts: int
    close: float
    high: float | None
    low: float | None
    has_ohlc: bool
    synthetic_ts: bool


def resample_bars(points: Sequence[PricePoint], interval_seconds: int) -> list[Bar]:
    """Group points into UTC epoch buckets and return chronological bars.

    The last point in each bucket becomes the close. High/low are derived
    from source OHLC only when every point in the bucket has both values;
    otherwise the bar is close-only (``has_ohlc=False``).
    """
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    buckets: dict[int, list[PricePoint]] = {}
    for point in sorted(points, key=lambda item: item.ts):
        bucket = int(point.ts) - (int(point.ts) % interval_seconds)
        buckets.setdefault(bucket, []).append(point)

    bars: list[Bar] = []
    for bucket in sorted(buckets):
        bucket_points = buckets[bucket]
        has_ohlc = all(
            point.high is not None
            and point.low is not None
            and math.isfinite(point.high)
            and math.isfinite(point.low)
            for point in bucket_points
        )
        high = max(point.high for point in bucket_points) if has_ohlc else None
        low = min(point.low for point in bucket_points) if has_ohlc else None
        bars.append(
            Bar(
                ts=bucket,
                close=bucket_points[-1].price,
                high=high,
                low=low,
                has_ohlc=has_ohlc,
                synthetic_ts=any(point.synthetic_ts for point in bucket_points),
            )
        )
    return bars


def merge_live_bar(
    bars: Sequence[Bar],
    price: float,
    ts: int,
    interval_seconds: int,
) -> list[Bar]:
    """Merge a live price into the current open bucket and return sorted bars.

    Existing buckets keep their close updated and, only when the bucket
    already has OHLC, extend high/low with the observed live price. A new
    bucket is appended as a close-only bar with a real timestamp.
    """
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    bucket = int(ts) - (int(ts) % interval_seconds)
    result = list(bars)
    for index, bar in enumerate(result):
        if bar.ts != bucket:
            continue
        has_ohlc = (
            bar.has_ohlc and bar.high is not None and bar.low is not None
        )
        if has_ohlc:
            high = max(bar.high, price)
            low = min(bar.low, price)
        else:
            high = None
            low = None
        result[index] = Bar(
            ts=bucket,
            close=price,
            high=high,
            low=low,
            has_ohlc=has_ohlc,
            synthetic_ts=bar.synthetic_ts,
        )
        return result

    result.append(
        Bar(
            ts=bucket,
            close=price,
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=False,
        )
    )
    result.sort(key=lambda bar: bar.ts)
    return result
