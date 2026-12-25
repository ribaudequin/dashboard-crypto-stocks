"""Tests for the offline signal backtest CLI and its algorithm."""

import csv
import io
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from dashboard import backtest
from dashboard.analysis import SIGNAL_BUY, SIGNAL_HOLD, SIGNAL_SELL
from dashboard.backtest import (
    ASSET_ALL,
    BACKTEST_SCHEMA_VERSION,
    FIXED_METRIC_COLUMNS,
    MAX_HORIZON_HOURS,
    MAX_HORIZONS,
    IN_SAMPLE,
    OUT_OF_SAMPLE,
    SPLIT_ALL,
    AssetBars,
    TestPoint,
    build_test_points,
    classify_score,
    compute_metrics,
    flat_band_percent,
    format_text,
    load_asset_bars,
    normalize_asset_filters,
    run_backtest,
    split_points,
    validate_horizons,
    wilson_ci,
)
from dashboard.series import Bar, PricePoint
from dashboard.storage import HistoryStore
from dashboard.watchlist import default_watchlist

START = 1_700_000_000 - (1_700_000_000 % 3600)


def make_bars(
    closes,
    *,
    start=START,
    interval=3600,
    ohlc=False,
    spread=4.0,
):
    bars = []
    for index, close in enumerate(closes):
        value = float(close)
        bars.append(
            Bar(
                ts=start + index * interval,
                close=value,
                high=value + spread if ohlc else None,
                low=value - spread if ohlc else None,
                has_ohlc=ohlc,
                synthetic_ts=False,
            )
        )
    return bars


def rising_closes(count=97):
    return [100.0 + index * 0.5 for index in range(count)]


def write_db(tmp_path, mapping, *, source="coingecko", interval=3600):
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    store.open()
    try:
        for asset, bars in mapping.items():
            store.upsert_bars(
                asset,
                bars,
                source=source,
                interval_seconds=interval,
            )
    finally:
        store.close()
    return path


def row_for(rows, *, asset, signal, threshold=None, split=SPLIT_ALL):
    for row in rows:
        if (
            row.asset == asset
            and row.signal == signal
            and row.threshold == threshold
            and row.split == split
        ):
            return row
    raise AssertionError(
        f"row not found: asset={asset} signal={signal} "
        f"threshold={threshold} split={split}"
    )


def test_wilson_ci_known_values_and_empty():
    assert wilson_ci(0, 0) == (None, None)
    low, high = wilson_ci(10, 10)
    assert low == pytest.approx(0.7224598312, abs=1e-6)
    assert high == 1.0
    low, high = wilson_ci(8, 10)
    assert low == pytest.approx(0.4901568467, abs=1e-6)
    assert high == pytest.approx(0.9433190520, abs=1e-6)
    low, high = wilson_ci(0, 10)
    assert low == 0.0
    assert low < high < 1.0
    low, high = wilson_ci(1, 2)
    assert low == pytest.approx(0.0945286548, abs=1e-6)
    assert high == pytest.approx(0.9054713452, abs=1e-6)


def test_classify_score_thresholds():
    assert classify_score(2, 2) == SIGNAL_BUY
    assert classify_score(1, 2) == SIGNAL_HOLD
    assert classify_score(-2, 2) == SIGNAL_SELL
    assert classify_score(3, 3) == SIGNAL_BUY
    assert classify_score(2, 3) == SIGNAL_HOLD
    assert classify_score(-3, 3) == SIGNAL_SELL
    with pytest.raises(ValueError):
        classify_score(1, 0)


def test_flat_band_uses_atr_and_fallback_and_manter_hit():
    ohlc_bars = make_bars([100.0] * 15, ohlc=True, spread=4.0)
    assert flat_band_percent(ohlc_bars, 0.25) == pytest.approx(2.0)
    assert flat_band_percent(ohlc_bars, 0.01) == pytest.approx(0.10)
    short_bars = make_bars([100.0] * 10)
    assert flat_band_percent(short_bars, 0.25) == pytest.approx(0.25)
    with pytest.raises(ValueError):
        flat_band_percent(ohlc_bars, -0.1)

    # A +0.5% return is flat with a 2% ATR band, but not with the 0.10% floor.
    closes = [100.0] * 48 + [100.5]
    volatile_point = build_test_points(
        "bitcoin",
        make_bars(closes, ohlc=True, spread=4.0),
    )[0]
    quiet_point = build_test_points("bitcoin", make_bars(closes))[0]
    assert volatile_point.signal == SIGNAL_HOLD
    assert volatile_point.flat is True
    assert quiet_point.signal == SIGNAL_HOLD
    assert quiet_point.flat is False


def test_monotonic_series_signals_and_hand_computed_metrics():
    # Rising: 3 test points at +24h, +48h, +72h with exits +24h later.
    rising = make_bars(rising_closes())
    result = run_backtest(
        [AssetBars("bitcoin", 3600, rising)],
        score_thresholds=(2,),
    )
    buy = row_for(
        result.rows, asset="bitcoin", signal=SIGNAL_BUY
    )
    assert buy.n == 3
    assert buy.hit_rate == 1.0
    assert buy.ci_low == pytest.approx(0.4384939196, abs=1e-6)
    assert buy.ci_high == 1.0
    entries = [100.0 + index * 0.5 for index in (24, 48, 72)]
    exits = [100.0 + index * 0.5 for index in (48, 72, 96)]
    expected = [
        (exit_price / entry - 1.0) * 100.0
        for entry, exit_price in zip(entries, exits)
    ]
    assert buy.avg_return_pct == pytest.approx(sum(expected) / 3, abs=1e-6)
    assert buy.median_return_pct == pytest.approx(sorted(expected)[1], abs=1e-6)
    assert buy.best_return_pct == pytest.approx(max(expected), abs=1e-6)
    assert buy.worst_return_pct == pytest.approx(min(expected), abs=1e-6)
    assert buy.max_adverse_excursion_pct == pytest.approx(0.0, abs=1e-6)
    assert row_for(result.rows, asset="bitcoin", signal=SIGNAL_SELL).n == 0
    assert row_for(result.rows, asset="bitcoin", signal=SIGNAL_HOLD).n == 0
    overall = row_for(result.rows, asset="bitcoin", signal="ALL")
    assert overall.n == 3
    assert overall.hit_rate == 1.0

    # Falling series: every point is SELL and negative returns hit.
    falling = make_bars([300.0 - index * 0.5 for index in range(97)])
    falling_result = run_backtest(
        [AssetBars("bitcoin", 3600, falling)],
        score_thresholds=(2,),
    )
    sell = row_for(
        falling_result.rows, asset="bitcoin", signal=SIGNAL_SELL
    )
    assert sell.n == 3
    assert sell.hit_rate == 1.0
    assert sell.avg_return_pct < 0
    entries = [300.0 - index * 0.5 for index in (24, 48, 72)]
    exits = [300.0 - index * 0.5 for index in (48, 72, 96)]
    expected = [
        (exit_price / entry - 1.0) * 100.0
        for entry, exit_price in zip(entries, exits)
    ]
    assert sell.max_adverse_excursion_pct == pytest.approx(
        min(expected), abs=1e-6
    )

    # Flat series: MANTER with a zero return inside the 0.10% band hits.
    flat = make_bars([100.0] * 97)
    flat_result = run_backtest(
        [AssetBars("bitcoin", 3600, flat)],
        score_thresholds=(2,),
    )
    hold = row_for(flat_result.rows, asset="bitcoin", signal=SIGNAL_HOLD)
    assert hold.n == 3
    assert hold.hit_rate == 1.0
    assert hold.avg_return_pct == pytest.approx(0.0)
    assert hold.median_return_pct == pytest.approx(0.0)
    assert hold.best_return_pct == pytest.approx(0.0)
    assert hold.worst_return_pct == pytest.approx(0.0)
    assert hold.max_adverse_excursion_pct == pytest.approx(0.0)


def test_compute_metrics_hand_computed_and_empty():
    points = [
        TestPoint("bitcoin", 100, SIGNAL_BUY, 2, 10.0, -5.0, False),
        TestPoint("bitcoin", 200, SIGNAL_BUY, 2, -2.0, -8.0, False),
        TestPoint("bitcoin", 300, SIGNAL_HOLD, 0, 0.2, -0.1, True),
        TestPoint("bitcoin", 400, SIGNAL_SELL, -2, -4.0, -6.0, False),
    ]
    buy = compute_metrics(points, SIGNAL_BUY, asset="bitcoin")
    assert buy.n == 2
    assert buy.hit_rate == pytest.approx(0.5)
    assert (buy.ci_low, buy.ci_high) == wilson_ci(1, 2)
    assert buy.avg_return_pct == pytest.approx(4.0)
    assert buy.median_return_pct == pytest.approx(4.0)
    assert buy.best_return_pct == pytest.approx(10.0)
    assert buy.worst_return_pct == pytest.approx(-2.0)
    assert buy.max_adverse_excursion_pct == pytest.approx(-8.0)

    overall = compute_metrics(points, "ALL", asset="bitcoin")
    assert overall.n == 4
    assert overall.hit_rate == pytest.approx(0.75)
    assert (overall.ci_low, overall.ci_high) == wilson_ci(3, 4)
    assert overall.avg_return_pct == pytest.approx(1.05)
    assert overall.median_return_pct == pytest.approx(-0.9)
    assert overall.best_return_pct == pytest.approx(10.0)
    assert overall.worst_return_pct == pytest.approx(-4.0)
    assert overall.max_adverse_excursion_pct == pytest.approx(-8.0)

    empty = compute_metrics([], SIGNAL_SELL)
    assert empty.n == 0
    assert empty.hit_rate is None
    assert empty.ci_low is None
    assert empty.ci_high is None
    assert empty.avg_return_pct is None
    assert empty.median_return_pct is None
    assert empty.best_return_pct is None
    assert empty.worst_return_pct is None
    assert empty.max_adverse_excursion_pct is None


def test_lookahead_future_spike_does_not_change_earlier_points():
    bars = make_bars(rising_closes())
    baseline = build_test_points("bitcoin", bars)
    assert [point.ts for point in baseline] == [
        START + hours * 3600 for hours in (24, 48, 72)
    ]

    spike = Bar(
        ts=START + 200 * 3600,
        close=999999.0,
        high=None,
        low=None,
        has_ohlc=False,
        synthetic_ts=False,
    )
    after = build_test_points("bitcoin", bars + [spike])
    after_by_ts = {point.ts: point for point in after}
    for point in baseline:
        assert point.ts in after_by_ts
        # Exits of all baseline points end before the spike (at +96h).
        assert after_by_ts[point.ts] == point


def test_adding_older_bars_does_not_change_signal_window():
    bars = make_bars(rising_closes(), start=START)
    older = [
        Bar(
            ts=START - (50 - index) * 3600,
            close=900.0 - index * 3.0,
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=False,
        )
        for index in range(50)
    ]
    base_points = build_test_points("bitcoin", bars, since_ts=START)
    extended_points = build_test_points(
        "bitcoin", older + bars, since_ts=START
    )
    assert base_points
    assert [
        (point.ts, point.signal, point.score, point.return_pct, point.mae_pct, point.flat)
        for point in extended_points
    ] == [
        (point.ts, point.signal, point.score, point.return_pct, point.mae_pct, point.flat)
        for point in base_points
    ]


def test_wall_clock_horizon_across_3600_and_900_intervals():
    total_hours = 97

    def price(ts):
        return 100.0 + ((ts - START) / 3600.0) * 0.5

    hourly = [
        Bar(
            ts=START + hour * 3600,
            close=price(START + hour * 3600),
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=False,
        )
        for hour in range(total_hours)
    ]
    quarter = [
        Bar(
            ts=START + index * 900,
            close=price(START + index * 900),
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=False,
        )
        for index in range(total_hours * 4)
    ]
    hourly_points = build_test_points("bitcoin", hourly)
    quarter_points = build_test_points("NVDA", quarter)
    expected_ts = [START + hours * 3600 for hours in (24, 48, 72)]
    assert [point.ts for point in hourly_points] == expected_ts
    assert [point.ts for point in quarter_points] == expected_ts
    for fast, slow in zip(hourly_points, quarter_points):
        assert fast.signal == SIGNAL_BUY
        assert slow.signal == SIGNAL_BUY
        assert slow.return_pct == pytest.approx(fast.return_pct)
        assert slow.mae_pct == pytest.approx(fast.mae_pct)


def test_build_test_points_empty_insufficient_no_exit_and_nonfinite():
    assert build_test_points("bitcoin", []) == []
    assert build_test_points("bitcoin", make_bars([100.0] * 10)) == []
    # Enough warm-up and 21 bars, but no exit bar at +24h.
    assert build_test_points("bitcoin", make_bars([100.0] * 30)) == []

    bars = make_bars(rising_closes())
    nan_entry = list(bars)
    nan_entry[24] = replace(nan_entry[24], close=float("nan"))
    points = build_test_points("bitcoin", nan_entry)
    assert [point.ts for point in points] == [
        START + hours * 3600 for hours in (48, 72)
    ]

    nan_exit = list(bars)
    nan_exit[48] = replace(nan_exit[48], close=float("nan"))
    points = build_test_points("bitcoin", nan_exit)
    # The +24h point cannot exit at +48h, and the +48h entry is non-finite.
    assert [point.ts for point in points] == [START + 72 * 3600]

    zero_entry = list(bars)
    zero_entry[24] = replace(zero_entry[24], close=0.0)
    points = build_test_points("bitcoin", zero_entry)
    assert [point.ts for point in points] == [
        START + hours * 3600 for hours in (48, 72)
    ]


def test_sweep_split_and_threshold_classification():
    points10 = [
        TestPoint("bitcoin", index, SIGNAL_HOLD, 0, 0.0, 0.0, True)
        for index in range(10)
    ]
    in_sample, out_sample = split_points(points10)
    assert len(in_sample) == 7
    assert len(out_sample) == 3
    assert split_points([]) == ([], [])
    single_in, single_out = split_points(points10[:1])
    assert len(single_in) == 1
    assert single_out == []

    result = run_backtest(
        [AssetBars("bitcoin", 3600, make_bars(rising_closes()))],
        score_thresholds=(1, 2, 3),
    )
    assert row_for(
        result.rows,
        asset="bitcoin",
        signal=SIGNAL_BUY,
    ).n == 3

    threshold_1_in = row_for(
        result.rows,
        asset="bitcoin",
        signal=SIGNAL_BUY,
        threshold=1,
        split=IN_SAMPLE,
    )
    assert threshold_1_in.n == 2
    assert threshold_1_in.hit_rate == 1.0
    threshold_3_in = row_for(
        result.rows,
        asset="bitcoin",
        signal=SIGNAL_HOLD,
        threshold=3,
        split=IN_SAMPLE,
    )
    assert threshold_3_in.n == 2
    assert threshold_3_in.hit_rate == 0.0
    threshold_3_in_buy = row_for(
        result.rows,
        asset="bitcoin",
        signal=SIGNAL_BUY,
        threshold=3,
        split=IN_SAMPLE,
    )
    assert threshold_3_in_buy.n == 0
    threshold_3_out_hold = row_for(
        result.rows,
        asset="bitcoin",
        signal=SIGNAL_HOLD,
        threshold=3,
        split=OUT_OF_SAMPLE,
    )
    assert threshold_3_out_hold.n == 1
    threshold_3_out_all = row_for(
        result.rows,
        asset="bitcoin",
        signal="ALL",
        threshold=3,
        split=OUT_OF_SAMPLE,
    )
    assert threshold_3_out_all.n == 1
    threshold_2_in = row_for(
        result.rows,
        asset="bitcoin",
        signal=SIGNAL_BUY,
        threshold=2,
        split=IN_SAMPLE,
    )
    assert threshold_2_in.n == 2
    assert threshold_2_in.hit_rate == 1.0
    assert all(
        row.asset != ASSET_ALL
        for row in result.rows
        if row.threshold is not None
    )


def test_sweep_rows_are_per_asset_and_split():
    result = run_backtest(
        [
            AssetBars("bitcoin", 3600, make_bars(rising_closes())),
            AssetBars("ethereum", 3600, make_bars([100.0] * 97)),
        ],
        score_thresholds=(1, 3),
    )
    sweep_rows = [
        row for row in result.rows if row.threshold is not None
    ]
    assert {row.asset for row in sweep_rows} == {"bitcoin", "ethereum"}
    for asset in ("bitcoin", "ethereum"):
        for threshold in (1, 3):
            for split in (IN_SAMPLE, OUT_OF_SAMPLE):
                for signal_class in (
                    SIGNAL_BUY,
                    SIGNAL_SELL,
                    SIGNAL_HOLD,
                    "ALL",
                ):
                    row_for(
                        result.rows,
                        asset=asset,
                        signal=signal_class,
                        threshold=threshold,
                        split=split,
                    )
            all_rows = [
                row
                for row in sweep_rows
                if row.asset == asset
                and row.threshold == threshold
                and row.signal == "ALL"
            ]
            assert sum(row.n for row in all_rows) == 3
            assert {row.split for row in all_rows} == {
                IN_SAMPLE,
                OUT_OF_SAMPLE,
            }


def test_archived_asset_loading_filtering_and_normalization(tmp_path):
    bars = make_bars(rising_closes())
    path = write_db(
        tmp_path,
        {
            "bitcoin": bars,
            "oldcoin": bars,
        },
    )
    loaded = load_asset_bars(path)
    assert [item.asset for item in loaded] == ["bitcoin", "oldcoin"]
    result = run_backtest(loaded, score_thresholds=(2,))
    assert result.assets == ["bitcoin", "oldcoin"]
    assert row_for(
        result.rows, asset="oldcoin", signal=SIGNAL_BUY
    ).n == 3
    assert row_for(
        result.rows, asset=ASSET_ALL, signal=SIGNAL_BUY
    ).n == 6

    specs = default_watchlist().all_specs()
    assert normalize_asset_filters(
        ["OLDCOIN", "Bitcoin", "bitcoin", "nvda"],
        specs,
        ["bitcoin", "oldcoin", "NVDA"],
    ) == ["oldcoin", "bitcoin", "NVDA"]
    assert normalize_asset_filters(["UNKNOWN"], specs, ["bitcoin"]) == [
        "UNKNOWN"
    ]


def test_cli_text_csv_json_formats_and_asset_filter(tmp_path, capsys):
    path = write_db(
        tmp_path,
        {
            "bitcoin": make_bars(rising_closes()),
            "ethereum": make_bars([100.0] * 97),
        },
    )

    code = backtest.main(["--db", str(path)])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert "Desempenho por sinal" in captured.out
    assert "COMPRA" in captured.out
    assert "MANTER" in captured.out
    assert "Varrimento de limiares por ativo" in captured.out
    assert "na amostra" in captured.out
    assert "fora da amostra" in captured.out
    assert "Limiar" in captured.out and "Ativo" in captured.out
    assert "desempenho passado não é preditivo" in captured.out
    assert "Aviso de sobreposição" not in captured.out

    code = backtest.main(["--db", str(path), "--format", "csv"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    reader = csv.DictReader(io.StringIO(captured.out))
    assert reader.fieldnames == list(FIXED_METRIC_COLUMNS) + [
        "threshold",
        "split",
        "horizon_hours",
        "schema_version",
    ]
    rows = list(reader)
    assert rows
    assert all(row["horizon_hours"] == "24.000000" for row in rows)
    assert all(
        row["schema_version"] == str(BACKTEST_SCHEMA_VERSION) for row in rows
    )
    buy_rows = [
        row
        for row in rows
        if row["asset"] == "bitcoin"
        and row["signal"] == SIGNAL_BUY
        and row["threshold"] == ""
        and row["split"] == SPLIT_ALL
    ]
    assert len(buy_rows) == 1
    assert int(buy_rows[0]["n"]) == 3
    assert float(buy_rows[0]["hit_rate"]) == pytest.approx(1.0)
    assert float(buy_rows[0]["avg_return_pct"]) > 0

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "json",
            "--asset",
            "BITCOIN",
            "--score-thresholds",
            "1,3",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["schema_version"] == BACKTEST_SCHEMA_VERSION
    assert payload["horizon_hours"] == 24.0
    assert payload["horizons_hours"] == [24.0]
    assert payload["score_thresholds"] == [1, 3]
    assert payload["overlap_warning"] is False
    assert payload["warning"] == "o desempenho passado não é preditivo"
    assert payload["rows"]
    assert all(
        row["asset"] in ("bitcoin", ASSET_ALL) for row in payload["rows"]
    )
    assert all(
        set(FIXED_METRIC_COLUMNS) <= set(row) for row in payload["rows"]
    )
    assert payload["rows"][0]["split"] == SPLIT_ALL
    assert payload["rows"][0]["threshold"] is None
    assert all(row["horizon_hours"] == 24.0 for row in payload["rows"])
    sweep_payload_rows = [
        row for row in payload["rows"] if row["threshold"] is not None
    ]
    assert sweep_payload_rows
    assert all(
        row["asset"] == "bitcoin"
        and row["split"] in (IN_SAMPLE, OUT_OF_SAMPLE)
        for row in sweep_payload_rows
    )


def test_cli_utc_date_filtering_and_overlap_warning(tmp_path, capsys):
    start = int(
        datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp()
    )
    closes = [100.0 + index * 0.1 for index in range(193)]
    bars = make_bars(closes, start=start)
    path = write_db(tmp_path, {"bitcoin": bars})

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "json",
            "--since",
            "2026-01-03",
            "--until",
            "2026-01-05",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["since"] == "2026-01-03"
    assert payload["until"] == "2026-01-05"
    buy = next(
        row
        for row in payload["rows"]
        if row["asset"] == "bitcoin"
        and row["signal"] == SIGNAL_BUY
        and row["threshold"] is None
    )
    # First test point is 2026-01-04 00:00 UTC; 2026-01-05 00:00 has its
    # 24h exit on 2026-01-06, outside the inclusive --until day, so skipped.
    assert buy["n"] == 1

    code = backtest.main(
        [
            "--db",
            str(path),
            "--step-hours",
            "6",
            "--horizon-hours",
            "30",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "sobreposição" in captured.out.lower()
    assert "não são independentes" in captured.out.lower()

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "json",
            "--step-hours",
            "6",
            "--horizon-hours",
            "30",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["overlap_warning"] is True
    assert "não são independentes" in payload["overlap_note"]

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "csv",
            "--step-hours",
            "6",
            "--horizon-hours",
            "30",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "sobreposição" in captured.err.lower()
    assert list(csv.DictReader(io.StringIO(captured.out)))


def test_cli_missing_empty_insufficient_and_validation(tmp_path, capsys):
    missing = tmp_path / "missing.db"
    code = backtest.main(["--db", str(missing)])
    captured = capsys.readouterr()
    assert code == 1
    assert "não encontrada" in captured.err.lower()
    assert not missing.exists()

    empty = tmp_path / "empty.db"
    store = HistoryStore(empty)
    store.open()
    store.close()
    code = backtest.main(["--db", str(empty), "--format", "json"])
    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(captured.out)["rows"] == []
    code = backtest.main(["--db", str(empty)])
    captured = capsys.readouterr()
    assert code == 0
    assert "Sem barras canónicas" in captured.out
    assert "desempenho passado não é preditivo" in captured.out

    short_bars = make_bars(rising_closes(30))
    path = write_db(tmp_path / "short", {"bitcoin": short_bars})
    result = run_backtest(
        load_asset_bars(path),
        score_thresholds=(2,),
    )
    assert result.points == []
    assert result.rows
    assert all(row.n == 0 for row in result.rows)
    text = format_text(result)
    assert "Sem pontos de teste" in text

    with pytest.raises(SystemExit):
        backtest.main(["--db", str(path), "--score-thresholds", "0"])
    with pytest.raises(SystemExit):
        backtest.main(["--db", str(path), "--since", "not-a-date"])
    with pytest.raises(SystemExit):
        backtest.main(["--db", str(path), "--step-hours", "0"])
    with pytest.raises(SystemExit):
        backtest.main(
            [
                "--db",
                str(path),
                "--since",
                "2026-02-01",
                "--until",
                "2026-01-01",
            ]
        )


def test_backfill_is_opt_in_and_mocked_storage(tmp_path, monkeypatch, capsys):
    path = write_db(tmp_path, {"bitcoin": make_bars(rising_closes())})
    called = {}

    def fake_backfill(db_path, *, assets=None, since_ts=None, until_ts=None):
        called["args"] = (db_path, assets, since_ts, until_ts)
        return {"bitcoin": 42}

    original_backfill = backtest.backfill_history
    monkeypatch.setattr(backtest, "backfill_history", fake_backfill)
    code = backtest.main(["--db", str(path), "--format", "json"])
    capsys.readouterr()
    assert code == 0
    assert called == {}

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "json",
            "--backfill",
            "--asset",
            "BITCOIN",
            "--since",
            "2026-01-01",
            "--until",
            "2026-01-31",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    json.loads(captured.out)
    assert "bitcoin: 42 barras obtidas" in captured.err
    passed_path, assets, since_ts, until_ts = called["args"]
    assert passed_path == path
    assert assets == ["BITCOIN"]
    assert since_ts == int(
        datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp()
    )
    assert until_ts == int(
        datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc).timestamp()
    ) - 1
    monkeypatch.setattr(backtest, "backfill_history", original_backfill)

    crypto_points = [
        PricePoint(ts=START + index * 3600, price=100.0 + index)
        for index in range(5)
    ]
    stock_points = [
        PricePoint(ts=START + index * 900, price=50.0 + index)
        for index in range(5)
    ]
    monkeypatch.setattr(
        backtest,
        "_fetch_coingecko_points",
        lambda asset_id, since_ts, until_ts: (
            crypto_points if asset_id == "bitcoin" else []
        ),
    )
    monkeypatch.setattr(
        backtest,
        "_fetch_yahoo_points",
        lambda symbol, since_ts, until_ts: (
            stock_points if symbol == "NVDA" else []
        ),
    )
    backfill_path = tmp_path / "backfill.db"
    counts = backtest.backfill_history(
        backfill_path,
        assets=["bitcoin", "nvda"],
        since_ts=START,
        until_ts=START + 5 * 3600,
    )
    assert counts == {"bitcoin": 5, "NVDA": 5}
    loaded = load_asset_bars(backfill_path)
    assert [(item.asset, item.interval_seconds) for item in loaded] == [
        ("NVDA", 900),
        ("bitcoin", 3600),
    ]
    assert [bar.close for bar in loaded[0].bars] == [
        50.0,
        51.0,
        52.0,
        53.0,
        54.0,
    ]


def test_validate_horizons_accepts_single_and_lists_and_rejects_invalid():
    assert validate_horizons() == (24.0,)
    assert validate_horizons(30) == (30.0,)
    assert validate_horizons(horizon_hours_list=[1, 2.5, 24]) == (
        1.0,
        2.5,
        24.0,
    )
    max_list = [1, 2, 3, 4, MAX_HORIZON_HOURS]
    assert validate_horizons(horizon_hours_list=max_list) == tuple(
        float(value) for value in max_list
    )
    for bad in (
        [],
        [0],
        [-1],
        [float("nan")],
        [float("inf")],
        [24, 24],
        [48, 24],
        [1, 2, 3, 4, 5, 6],
        ["x"],
        [MAX_HORIZON_HOURS + 0.1],
    ):
        with pytest.raises(ValueError):
            validate_horizons(horizon_hours_list=bad)
    with pytest.raises(ValueError):
        validate_horizons(0)
    with pytest.raises(ValueError):
        validate_horizons(MAX_HORIZON_HOURS + 1)
    with pytest.raises(ValueError):
        validate_horizons(float("nan"))
    with pytest.raises(ValueError):
        run_backtest([], horizon_hours_list=[48, 24])
    with pytest.raises(ValueError):
        run_backtest([], horizon_hours_list=[])


def test_multi_horizon_predicate_warmup_tail_and_hand_computable_returns():
    closes = rising_closes(30)
    result = run_backtest(
        [AssetBars("bitcoin", 3600, make_bars(closes))],
        step_hours=1,
        horizon_hours_list=[1.0, 2.0],
        score_thresholds=(2,),
    )
    assert result.horizon_hours == 1.0
    assert result.horizon_hours_list == (1.0, 2.0)
    assert result.all_horizons() == (1.0, 2.0)
    rows_per_horizon = 2 * 4 + len(result.score_thresholds) * 2 * 4
    for horizon in (1.0, 2.0):
        h = int(horizon)
        points = [p for p in result.points if p.horizon_hours == horizon]
        # Warm-up is 24 bars; the tail drops h bars. With 30 bars,
        # warm-up (24) is larger than the tail drop (h <= 2).
        assert len(points) == len(closes) - h - 24
        expected_indices = list(range(24, len(closes) - h))
        assert [p.ts for p in points] == [
            START + index * 3600 for index in expected_indices
        ]
        for point in points:
            index = (point.ts - START) // 3600
            expected = (closes[index + h] / closes[index] - 1.0) * 100.0
            assert point.return_pct == pytest.approx(expected)
        rows_h = [row for row in result.rows if row.horizon_hours == horizon]
        assert len(rows_h) == rows_per_horizon
        overall = next(
            row
            for row in rows_h
            if row.asset == "bitcoin"
            and row.signal == "ALL"
            and row.threshold is None
            and row.split == SPLIT_ALL
        )
        assert overall.n == len(closes) - h - 24
    assert len(result.rows) == 2 * rows_per_horizon


def test_multi_horizon_cli_csv_json_text_and_schema_version(tmp_path, capsys):
    path = write_db(tmp_path, {"bitcoin": make_bars(rising_closes())})
    result = run_backtest(
        load_asset_bars(path), score_thresholds=(2,)
    )
    assert result.horizon_hours == 24.0
    assert result.all_horizons() == (24.0,)
    assert {row.horizon_hours for row in result.rows} == {24.0}

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "json",
            "--horizons-hours",
            "12,48",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["schema_version"] == BACKTEST_SCHEMA_VERSION
    assert payload["horizon_hours"] == 12.0
    assert payload["horizons_hours"] == [12.0, 48.0]
    rows_12 = [r for r in payload["rows"] if r["horizon_hours"] == 12.0]
    rows_48 = [r for r in payload["rows"] if r["horizon_hours"] == 48.0]
    assert rows_12 and len(rows_12) == len(rows_48)
    assert len(payload["rows"]) == len(rows_12) + len(rows_48)
    assert all(set(FIXED_METRIC_COLUMNS) <= set(r) for r in payload["rows"])

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "csv",
            "--horizons-hours",
            "12,48",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    reader = csv.DictReader(io.StringIO(captured.out))
    assert reader.fieldnames == list(FIXED_METRIC_COLUMNS) + [
        "threshold",
        "split",
        "horizon_hours",
        "schema_version",
    ]
    rows = list(reader)
    assert {float(row["horizon_hours"]) for row in rows} == {12.0, 48.0}
    assert all(row["schema_version"] == str(BACKTEST_SCHEMA_VERSION) for row in rows)
    assert all(row["threshold"] == "" for row in rows[:2])

    code = backtest.main(
        ["--db", str(path), "--horizons-hours", "12,48"]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "Horizonte" in captured.out
    assert "12" in captured.out and "48" in captured.out
    assert "Aviso de sobreposição" in captured.out
    assert "12, 48" in captured.out

    code = backtest.main(
        [
            "--db",
            str(path),
            "--format",
            "json",
            "--horizon-hours",
            "30",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["horizon_hours"] == 30.0
    assert payload["horizons_hours"] == [30.0]
    assert {row["horizon_hours"] for row in payload["rows"]} == {30.0}


@pytest.mark.parametrize(
    "argv",
    [
        ["--horizons-hours", ""],
        ["--horizons-hours", "0"],
        ["--horizons-hours", "nan"],
        ["--horizons-hours", "inf"],
        ["--horizons-hours", "-1"],
        ["--horizons-hours", "72,24"],
        ["--horizons-hours", "24,24"],
        ["--horizons-hours", "1,2,3,4,5,6"],
        ["--horizons-hours", "8761"],
        ["--horizons-hours", "abc"],
        ["--horizon-hours", "0"],
        ["--horizon-hours", "nan"],
        ["--horizon-hours", "8761"],
        ["--horizon-hours", "24", "--horizons-hours", "24,48"],
    ],
)
def test_cli_horizon_validation_errors(tmp_path, argv):
    path = write_db(tmp_path, {"bitcoin": make_bars(rising_closes())})
    with pytest.raises(SystemExit):
        backtest.main(["--db", str(path), *argv])


def test_multi_horizon_overlap_warning_lists_horizons(tmp_path, capsys):
    path = write_db(tmp_path, {"bitcoin": make_bars(rising_closes())})
    args = [
        "--db",
        str(path),
        "--step-hours",
        "6",
        "--horizons-hours",
        "12,48",
    ]
    code = backtest.main([*args, "--format", "json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["overlap_warning"] is True
    assert "não são independentes" in payload["overlap_note"]

    code = backtest.main(args)
    captured = capsys.readouterr()
    assert code == 0
    assert "sobreposição" in captured.out.lower()
    assert "12, 48" in captured.out
