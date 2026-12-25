"""Tests for snapshot rows and CSV/JSON export (plan v2 Phase 15)."""

import csv
import io
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from textual.app import App
from textual.widgets import Input

from dashboard import i18n
from dashboard import main as main_module
from dashboard.models import Quote
from dashboard.screens import DashboardScreen
from dashboard.snapshot import (
    CSV_COLUMNS,
    EXPORT_FIELDS,
    ExportPaths,
    SnapshotRow,
    build_snapshot_rows,
    default_export_dir,
    export_service_snapshot,
    export_snapshot,
    format_csv,
    format_json,
    quote_status_key,
)
from dashboard.watchlist import AlertRules, AssetSpec, Watchlist


def _watchlist() -> Watchlist:
    return Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("ethereum", "crypto", "ETH", "Ethereum"),
        ),
        stocks=(AssetSpec("AMD", "stock", "AMD", "AMD"),),
        psi20=(AssetSpec("EDP.LS", "stock", "EDP", "EDP"),),
        alerts=AlertRules(),
        source="file",
    )


def _histories() -> dict[str, list[float]]:
    rising = [100.0 + index for index in range(40)]
    return {"bitcoin": rising, "AMD": rising, "EDP.LS": rising}


def _live_quote() -> Quote:
    return Quote(
        symbol="bitcoin",
        name="Bitcoin",
        price=50000.0,
        change_24h=740.0,
        change_percent_24h=1.5,
        updated_at=datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc),
        source="coingecko",
        volume=1000.0,
        day_high=51000.0,
        day_low=49000.0,
    )


def _quotes() -> dict[str, Quote]:
    live = _live_quote()
    return {
        "bitcoin": live,
        "AMD": replace(
            live, symbol="AMD", name="AMD", source="yfinance", cached=True
        ),
        "EDP.LS": replace(
            live,
            symbol="EDP.LS",
            name="EDP",
            source="yfinance",
            error="timeout",
        ),
    }


def _row(**overrides) -> SnapshotRow:
    values = dict(
        asset="bitcoin",
        ticker="BTC",
        name="Bitcoin",
        market="crypto",
        price=50000.0,
        currency="$",
        change_percent_24h=-3.5,
        signal="buy",
        score=2,
        rsi=55.0,
        ema_gap_pct=-1.2,
        macd_histogram_pct=-0.5,
        volume=10.0,
        day_low=49000.0,
        day_high=51000.0,
        source="coingecko",
        updated_at=None,
        status="live",
        cached=False,
    )
    values.update(overrides)
    return SnapshotRow(**values)


def test_build_snapshot_rows_shared_fields_statuses_and_order():
    quotes = _quotes()
    histories = _histories()
    rows = build_snapshot_rows(
        _watchlist(), quotes, lambda key: histories.get(key, [])
    )
    assert [row.asset for row in rows] == ["bitcoin", "ethereum", "AMD", "EDP.LS"]
    by_key = {row.asset: row for row in rows}

    bitcoin = by_key["bitcoin"]
    assert bitcoin.ticker == "BTC"
    assert bitcoin.name == "Bitcoin"
    assert bitcoin.market == "crypto"
    assert bitcoin.price == 50000.0
    assert bitcoin.currency == "$"
    assert bitcoin.change_percent_24h == 1.5
    assert bitcoin.signal == "buy"
    assert bitcoin.score == 2
    assert bitcoin.rsi == 100.0
    assert bitcoin.ema_gap_pct is not None
    assert bitcoin.macd_histogram_pct is not None
    assert bitcoin.volume == 1000.0
    assert bitcoin.day_low == 49000.0
    assert bitcoin.day_high == 51000.0
    assert bitcoin.source == "coingecko"
    assert bitcoin.updated_at == "2026-12-25T12:00:00Z"
    assert bitcoin.status == "live"
    assert bitcoin.cached is False
    assert bitcoin.quote is quotes["bitcoin"]

    ethereum = by_key["ethereum"]
    assert ethereum.status == "unavailable"
    assert ethereum.price is None
    assert ethereum.change_percent_24h is None
    assert ethereum.volume is None
    assert ethereum.day_low is None
    assert ethereum.day_high is None
    assert ethereum.source == ""
    assert ethereum.updated_at is None
    assert ethereum.signal is None
    assert ethereum.score is None
    assert ethereum.rsi is None
    assert ethereum.cached is False

    amd = by_key["AMD"]
    assert amd.status == "cached"
    assert amd.cached is True
    assert amd.market == "us"

    edp = by_key["EDP.LS"]
    assert edp.status == "stale"
    assert edp.market == "lisbon"
    assert edp.currency == "€"

    filtered = build_snapshot_rows(
        _watchlist(),
        quotes,
        lambda key: histories.get(key, []),
        keys={"AMD", "EDP.LS"},
    )
    assert [row.asset for row in filtered] == ["AMD", "EDP.LS"]


def test_quote_status_key_covers_empty_offline_and_invalid_prices():
    live = _live_quote()
    assert quote_status_key(None) == "unavailable"
    assert quote_status_key(replace(live, price=None, error=None)) == "unavailable"
    assert quote_status_key(replace(live, error="network")) == "stale"
    assert quote_status_key(replace(live, price=None, error="network")) == "offline"
    assert quote_status_key(replace(live, cached=True)) == "cached"
    assert quote_status_key(live) == "live"
    assert quote_status_key(replace(live, price=float("nan"))) == "unavailable"


def test_export_fields_and_schema_version_match_csv_and_json():
    quotes = _quotes()
    histories = _histories()
    rows = build_snapshot_rows(
        _watchlist(), quotes, lambda key: histories.get(key, [])
    )
    csv_text = format_csv(rows)
    parsed = list(csv.reader(io.StringIO(csv_text)))
    assert tuple(parsed[0]) == CSV_COLUMNS
    assert parsed[0][0] == "schema_version"
    assert len(parsed) == 1 + len(rows)
    row_dict = dict(zip(CSV_COLUMNS, parsed[1]))
    assert row_dict["schema_version"] == "1"
    assert row_dict["asset"] == "bitcoin"
    assert row_dict["price"] == "50000.0"
    assert row_dict["change_percent_24h"] == "1.5"
    assert row_dict["signal"] == "buy"
    assert row_dict["score"] == "2"
    assert row_dict["cached"] == "false"
    assert row_dict["status"] == "live"
    assert row_dict["updated_at"] == "2026-12-25T12:00:00Z"
    assert all(not column.startswith("wl_") for column in parsed[0])

    payload = json.loads(format_json(rows))
    assert payload["schema_version"] == 1
    assert len(payload["rows"]) == len(rows)
    json_bitcoin = payload["rows"][0]
    assert tuple(json_bitcoin.keys()) == EXPORT_FIELDS
    assert json_bitcoin["price"] == 50000.0
    assert json_bitcoin["cached"] is False
    assert json_bitcoin["score"] == 2
    assert json_bitcoin["updated_at"] == "2026-12-25T12:00:00Z"
    assert json_bitcoin["signal"] == "buy"
    json_ethereum = payload["rows"][1]
    assert json_ethereum["price"] is None
    assert json_ethereum["status"] == "unavailable"


def test_csv_neutralizes_only_string_formula_prefixes_and_keeps_negatives():
    for prefix in ("=", "+", "-", "@", "\t", "\n", "＝", "＋", "－", "＠"):
        row = _row(name=prefix + "cmd")
        parsed = list(csv.reader(io.StringIO(format_csv([row]))))
        value = parsed[1][CSV_COLUMNS.index("name")]
        assert value == "'" + prefix + "cmd"

    row = _row(
        change_percent_24h=-3.5,
        ema_gap_pct=-1.2,
        macd_histogram_pct=-0.25,
        day_low=49000.0,
    )
    parsed = list(csv.reader(io.StringIO(format_csv([row]))))
    assert parsed[1][CSV_COLUMNS.index("change_percent_24h")] == "-3.5"
    assert parsed[1][CSV_COLUMNS.index("ema_gap_pct")] == "-1.2"
    assert parsed[1][CSV_COLUMNS.index("macd_histogram_pct")] == "-0.25"


def test_csv_quotes_commas_quotes_newlines_and_ordinary_rows_stay_clean():
    name = 'Bit "quote", wrapped\nline'
    text = format_csv([_row(name=name)])
    parsed = list(csv.reader(io.StringIO(text)))
    assert parsed[1][CSV_COLUMNS.index("name")] == name
    assert '"Bit ""quote"", wrapped\nline"' in text

    ordinary = format_csv([_row()])
    assert '"' not in ordinary


def test_export_snapshot_writes_fixed_files_and_overwrites_atomically(tmp_path):
    directory = tmp_path / "exports"
    first = export_snapshot([_row()], directory=directory)
    assert isinstance(first, ExportPaths)
    assert first.csv == directory / "snapshot.csv"
    assert first.json == directory / "snapshot.json"
    assert sorted(path.name for path in directory.iterdir()) == [
        "snapshot.csv",
        "snapshot.json",
    ]

    second = export_snapshot([_row(name="Cardano")], directory=directory)
    assert second == first
    csv_text = (directory / "snapshot.csv").read_text(encoding="utf-8")
    assert "Cardano" in csv_text
    assert "Bitcoin" not in csv_text
    payload = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
    assert payload["rows"][0]["name"] == "Cardano"
    assert sorted(path.name for path in directory.iterdir()) == [
        "snapshot.csv",
        "snapshot.json",
    ]


def test_default_export_dir_respects_absolute_xdg_and_ignores_relative(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert default_export_dir() == (
        tmp_path / "state" / "dashboard-crypto-stocks" / "exports"
    )

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", "relative/state")
    expected = (
        tmp_path / "home" / ".local" / "state" / "dashboard-crypto-stocks" / "exports"
    )
    assert default_export_dir() == expected

    monkeypatch.delenv("XDG_STATE_HOME")
    assert default_export_dir() == expected


def test_export_failure_keeps_old_files_and_removes_temp(tmp_path, monkeypatch):
    directory = tmp_path / "exports"
    directory.mkdir()
    csv_path = directory / "snapshot.csv"
    json_path = directory / "snapshot.json"
    csv_path.write_text("old csv", encoding="utf-8")
    json_path.write_text("old json", encoding="utf-8")

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("dashboard.snapshot.os.replace", fail_replace)
    with pytest.raises(OSError):
        export_snapshot([_row()], directory=directory)
    assert csv_path.read_text(encoding="utf-8") == "old csv"
    assert json_path.read_text(encoding="utf-8") == "old json"
    assert sorted(path.name for path in directory.iterdir()) == [
        "snapshot.csv",
        "snapshot.json",
    ]


class _OfflineService:
    def __init__(self, watchlist, quotes, histories):
        self._watchlist = watchlist
        self._quotes = quotes
        self._histories = histories

    def all_quotes(self):
        return dict(self._quotes)

    def get_price_history(self, key, n=None):
        return list(self._histories.get(key, []))

    def __getattr__(self, name):
        raise AssertionError(f"unexpected service attribute: {name}")


def test_export_service_snapshot_is_offline_and_exports_without_quotes(tmp_path):
    service = _OfflineService(_watchlist(), {}, {})
    paths = export_service_snapshot(
        service, _watchlist(), directory=tmp_path / "exports"
    )
    assert paths.csv.exists()
    assert paths.json.exists()
    payload = json.loads(paths.json.read_text(encoding="utf-8"))
    assert len(payload["rows"]) == 4
    assert {row["asset"] for row in payload["rows"]} == {
        "bitcoin",
        "ethereum",
        "AMD",
        "EDP.LS",
    }
    assert all(row["status"] == "unavailable" for row in payload["rows"])
    assert all(row["price"] is None for row in payload["rows"])

    empty_paths = export_snapshot([], directory=tmp_path / "empty")
    csv_lines = empty_paths.csv.read_text(encoding="utf-8").splitlines()
    assert len(csv_lines) == 1
    assert tuple(csv_lines[0].split(",")) == CSV_COLUMNS
    empty_payload = json.loads(empty_paths.json.read_text(encoding="utf-8"))
    assert empty_payload["rows"] == []


def test_export_labels_pt_and_en():
    assert i18n.t("footer_export") == "Exportar"
    assert "Snapshot exportado" in i18n.t(
        "export_saved", csv_path="a.csv", json_path="a.json"
    )
    assert "não foi possível exportar" in i18n.t("export_failed", error="x")
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert i18n.t("footer_export") == "Export"
        assert "Snapshot exported" in i18n.t(
            "export_saved", csv_path="a.csv", json_path="a.json"
        )
        assert "could not export" in i18n.t("export_failed", error="x")
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


class _ScreenApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


class _ScreenService:
    def __init__(self):
        self.watchlist = _watchlist()
        self.quotes = _quotes()
        self.histories = _histories()

    async def refresh_all(self):
        pass

    async def set_watchlist(self, watchlist):
        self.watchlist = watchlist

    def all_quotes(self):
        return dict(self.quotes)

    def get_price_history(self, key, n=None):
        return list(self.histories.get(key, []))

    def is_cycle_in_progress(self):
        return False

    def last_cycle_end(self):
        return None


@pytest.mark.asyncio
async def test_screen_export_writes_files_and_notifies(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    service = _ScreenService()
    screen = DashboardScreen(service=service)
    notices = []
    screen.notify = lambda message, **kwargs: notices.append((message, kwargs))
    app = _ScreenApp(screen)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        assert screen.export_snapshot() is True
        await pilot.pause()
    exports = tmp_path / "state" / "dashboard-crypto-stocks" / "exports"
    csv_path = exports / "snapshot.csv"
    json_path = exports / "snapshot.json"
    assert csv_path.exists()
    assert json_path.exists()
    assert any(
        "Snapshot exportado" in message
        and str(csv_path) in message
        and str(json_path) in message
        for message, _ in notices
    )


@pytest.mark.asyncio
async def test_screen_export_failure_notifies_and_keeps_old_file(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    exports = tmp_path / "state" / "dashboard-crypto-stocks" / "exports"
    exports.mkdir(parents=True)
    old = exports / "snapshot.csv"
    old.write_text("old", encoding="utf-8")

    def fail_export(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("dashboard.screens.export_service_snapshot", fail_export)
    screen = DashboardScreen(service=_ScreenService())
    notices = []
    screen.notify = lambda message, **kwargs: notices.append((message, kwargs))
    app = _ScreenApp(screen)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        assert screen.export_snapshot() is False
        await pilot.pause()
    assert old.read_text(encoding="utf-8") == "old"
    assert notices
    message, kwargs = notices[-1]
    assert "não foi possível exportar o snapshot" in message
    assert kwargs.get("severity") == "error"


@pytest.mark.asyncio
async def test_dashboard_app_key_exports_and_filter_input_blocks_it(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    app = main_module.DashboardApp()

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(app._service, "start", noop)
    monkeypatch.setattr(app._service, "stop", noop)
    monkeypatch.setattr(app._service, "refresh_all", noop)
    exports = tmp_path / "state" / "dashboard-crypto-stocks" / "exports"
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        await pilot.press("/")
        await pilot.pause()
        screen = app.screen
        filter_input = screen.query_one("#filter-input", Input)
        assert screen.focused is filter_input
        await pilot.press("e")
        await pilot.pause()
        assert filter_input.value == "e"
        assert not exports.exists()
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("e")
        await pilot.pause()
        await pilot.pause()
        assert (exports / "snapshot.csv").exists()
        assert (exports / "snapshot.json").exists()


def test_main_binds_export_key_and_label():
    binding = next(
        item for item in main_module.DashboardApp.BINDINGS if item.key == "e"
    )
    assert binding.action == "export_snapshot"
    assert binding.show is True
    assert binding.priority is False
