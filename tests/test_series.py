"""Tests for canonical price series resampling and live-bar merging."""

import pytest

from dashboard.series import (
    SOURCE_INTERVALS,
    Bar,
    PricePoint,
    PriceSeries,
    merge_live_bar,
    resample_bars,
)


def test_source_intervals_contract():
    assert SOURCE_INTERVALS == {"coingecko": 3600, "yfinance": 900}


def test_resample_bars_buckets_close_and_synthetic_flag():
    points = [
        PricePoint(ts=3605, price=10.0, synthetic_ts=True),
        PricePoint(ts=3610, price=11.0, synthetic_ts=True),
        PricePoint(ts=7205, price=12.0, synthetic_ts=False),
    ]
    bars = resample_bars(points, 3600)

    assert [bar.ts for bar in bars] == [3600, 7200]
    assert [bar.close for bar in bars] == [11.0, 12.0]
    assert [bar.has_ohlc for bar in bars] == [False, False]
    assert [bar.high for bar in bars] == [None, None]
    assert [bar.low for bar in bars] == [None, None]
    assert [bar.synthetic_ts for bar in bars] == [True, False]


def test_resample_bars_derives_ohlc_only_when_all_points_have_range():
    points = [
        PricePoint(ts=100, price=10.0, high=12.0, low=9.0),
        PricePoint(ts=200, price=11.0, high=13.0, low=8.0),
        PricePoint(ts=1000, price=20.0, high=22.0, low=None),
    ]
    bars = resample_bars(points, 900)

    assert [bar.ts for bar in bars] == [0, 900]
    assert bars[0].has_ohlc is True
    assert bars[0].high == 13.0
    assert bars[0].low == 8.0
    assert bars[0].close == 11.0
    assert bars[1].has_ohlc is False
    assert bars[1].high is None
    assert bars[1].low is None


def test_resample_bars_sorts_input_and_rejects_bad_interval():
    points = [PricePoint(ts=50, price=2.0), PricePoint(ts=10, price=1.0)]
    bars = resample_bars(points, 60)
    assert bars[0].close == 2.0
    with pytest.raises(ValueError):
        resample_bars(points, 0)


def test_merge_live_bar_updates_close_and_preserves_ohlc_only_if_present():
    bars = [
        Bar(ts=3600, close=10.0, high=None, low=None, has_ohlc=False, synthetic_ts=True),
        Bar(ts=7200, close=20.0, high=25.0, low=15.0, has_ohlc=True, synthetic_ts=False),
    ]

    updated_close_only = merge_live_bar(bars, 11.0, 3700, 3600)
    assert updated_close_only[0].close == 11.0
    assert updated_close_only[0].high is None
    assert updated_close_only[0].low is None
    assert updated_close_only[0].has_ohlc is False
    assert updated_close_only[0].synthetic_ts is True

    updated_ohlc = merge_live_bar(bars, 30.0, 7300, 3600)
    assert updated_ohlc[1].close == 30.0
    assert updated_ohlc[1].high == 30.0
    assert updated_ohlc[1].low == 15.0
    assert updated_ohlc[1].has_ohlc is True

    updated_low = merge_live_bar(bars, 5.0, 7300, 3600)
    assert updated_low[1].low == 5.0
    assert updated_low[1].high == 25.0


def test_merge_live_bar_appends_new_bucket_close_only():
    bars = [
        Bar(ts=3600, close=10.0, high=11.0, low=9.0, has_ohlc=True, synthetic_ts=True)
    ]
    merged = merge_live_bar(bars, 12.0, 7201, 3600)

    assert [bar.ts for bar in merged] == [3600, 7200]
    assert merged[1].close == 12.0
    assert merged[1].high is None
    assert merged[1].low is None
    assert merged[1].has_ohlc is False
    assert merged[1].synthetic_ts is False
    with pytest.raises(ValueError):
        merge_live_bar(bars, 12.0, 7201, 0)
