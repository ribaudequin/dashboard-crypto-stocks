"""Tests for the SQLite history store and its schema/retention contracts."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from dashboard.series import Bar
from dashboard.storage import (
    SCHEMA_VERSION,
    BarRecord,
    HistoryStore,
    PriceRecord,
    SnapshotRecord,
    open_default_store,
    seed_marker_is_due,
)


@pytest.fixture
def store(tmp_path):
    db = HistoryStore(tmp_path / "history.db")
    db.open()
    yield db
    db.close()


def _bar(ts=3600, close=10.0, high=None, low=None, has_ohlc=False, synthetic=True):
    return Bar(
        ts=ts,
        close=close,
        high=high,
        low=low,
        has_ohlc=has_ohlc,
        synthetic_ts=synthetic,
    )


def _price(ts=100, price=10.0, kind="live", source="coingecko", synthetic=False):
    return PriceRecord(
        asset="bitcoin",
        source=source,
        ts=ts,
        kind=kind,
        price=price,
        synthetic_ts=synthetic,
    )


def test_schema_version_tables_pragmas_and_close_idempotent(store):
    conn = store._conn
    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()
    assert SCHEMA_VERSION == 1
    assert version["value"] == "1"
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"prices", "bars", "snapshots", "meta"} <= tables
    indexes = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
    }
    assert {"idx_prices_asset_ts", "idx_bars_asset_ts"} <= indexes
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    store.close()
    store.close()
    with pytest.raises(RuntimeError):
        store.recent_bars("bitcoin", 10)


def test_prices_upsert_live_always_wins_over_seed(store):
    store.upsert_prices([_price(ts=100, price=10.0, kind="seed")])
    store.upsert_prices([_price(ts=100, price=11.0, kind="seed")])
    assert store.recent_prices("bitcoin", 1)[0].price == 11.0

    store.upsert_prices([_price(ts=100, price=20.0, kind="live")])
    assert store.recent_prices("bitcoin", 1)[0].kind == "live"
    assert store.recent_prices("bitcoin", 1)[0].price == 20.0

    # A seed refresh cannot overwrite an existing live row.
    store.upsert_prices([_price(ts=100, price=13.0, kind="seed")])
    row = store.recent_prices("bitcoin", 1)[0]
    assert row.kind == "live"
    assert row.price == 20.0

    store.upsert_prices(
        [
            _price(ts=50, price=1.0, kind="seed"),
            _price(ts=300, price=30.0, kind="live"),
        ]
    )
    rows = store.recent_prices("bitcoin", 10)
    assert [row.ts for row in rows] == [50, 100, 300]
    ranged = store.price_range("bitcoin", 50, 100)
    assert [row.ts for row in ranged] == [50, 100]
    assert store.recent_prices("bitcoin", 0) == []


def test_bars_upsert_conflict_recent_and_range(store):
    store.upsert_bars(
        "bitcoin",
        [_bar(ts=3600, close=10.0), _bar(ts=7200, close=20.0)],
        source="coingecko",
    )
    store.upsert_bars(
        "bitcoin",
        [_bar(ts=3600, close=12.0, high=13.0, low=9.0, has_ohlc=True)],
        source="coingecko",
    )
    recent = store.recent_bars("bitcoin", 1)
    assert len(recent) == 1
    assert recent[0].ts == 7200

    all_bars = store.recent_bars("bitcoin", 10)
    assert [bar.ts for bar in all_bars] == [3600, 7200]
    assert all_bars[0].close == 12.0
    assert all_bars[0].has_ohlc is True
    assert all_bars[0].high == 13.0

    ranged = store.bar_range("bitcoin", 3600, 3600)
    assert [bar.ts for bar in ranged] == [3600]
    assert store.recent_bars("bitcoin", 0) == []

    store.upsert_bars(
        "NVDA",
        [_bar(ts=900, close=200.0, synthetic=False)],
        interval_seconds=900,
        source="yfinance",
    )
    row = store._conn.execute(
        "SELECT interval_seconds, source FROM bars WHERE asset = 'NVDA'"
    ).fetchone()
    assert row["interval_seconds"] == 900
    assert row["source"] == "yfinance"


def test_snapshots_upsert_conflict_and_strict_latest_before(store):
    store.upsert_snapshots(
        [SnapshotRecord("bitcoin", 100, "COMPRA", 2, 50000.0, 55.0, 1.2)]
    )
    store.upsert_snapshots(
        [SnapshotRecord("bitcoin", 100, "VENDA", -2, 51000.0, 45.0, -1.2)]
    )
    store.upsert_snapshots([SnapshotRecord("bitcoin", 200, "MANTER", 0)])

    before_200 = store.latest_snapshot_before("bitcoin", 200)
    assert before_200 is not None
    assert before_200.ts == 100
    assert before_200.signal == "VENDA"
    assert before_200.close == 51000.0
    assert before_200.rsi == 45.0
    assert before_200.ema_gap == -1.2
    assert store.latest_snapshot_before("bitcoin", 100) is None
    assert store.latest_snapshot_before("bitcoin", 201).ts == 200


def test_record_cycle_accepts_mapping_shapes_and_ignores_alerts_phase5(store):
    quote = SimpleNamespace(source="coingecko", price=50000.0)
    bar = _bar(ts=3600, close=49000.0)
    store.record_cycle(
        {"bitcoin": quote},
        {"bitcoin": [bar]},
        [_price(ts=3600, price=50000.0)],
        {"bitcoin": {"signal": "COMPRA", "score": 2, "rsi": 60.0, "ema_gap": 0.5}},
        7200,
        alerts=[object()],
        alert_states=[object()],
    )

    assert store.recent_bars("bitcoin", 10) == [bar]
    snapshot = store.latest_snapshot_before("bitcoin", 8000)
    assert snapshot is not None
    assert snapshot.ts == 7200
    assert snapshot.close == 50000.0
    assert snapshot.signal == "COMPRA"

    store.record_cycle(
        {"bitcoin": quote},
        [
            BarRecord(
                "bitcoin",
                "coingecko",
                3600,
                _bar(ts=7200, close=50000.0),
            )
        ],
        [],
        [SnapshotRecord("bitcoin", 9000, "MANTER", 0)],
        9000,
    )
    assert len(store.recent_bars("bitcoin", 10)) == 2
    assert store.latest_snapshot_before("bitcoin", 9001).ts == 9000


def test_prune_deletes_old_rows_and_runs_at_most_daily(store):
    now = 3_000_000
    old = now - 31 * 86400
    recent = now - 2 * 86400
    store.upsert_prices([_price(ts=old, price=1.0), _price(ts=recent, price=2.0)])
    store.upsert_bars("bitcoin", [_bar(ts=old), _bar(ts=recent)])
    store.upsert_snapshots(
        [SnapshotRecord("bitcoin", old), SnapshotRecord("bitcoin", recent)]
    )

    assert store.prune(now - 30 * 86400) == 3
    assert [row.ts for row in store.recent_prices("bitcoin", 10)] == [recent]
    assert [bar.ts for bar in store.recent_bars("bitcoin", 10)] == [recent]
    assert store.latest_snapshot_before("bitcoin", now).ts == recent

    old2 = now - 40 * 86400
    store.upsert_bars("bitcoin", [_bar(ts=old2)])
    assert store.prune_if_due(now) is True
    assert store.get_meta("last_prune_ts") == str(now)
    assert store.bar_range("bitcoin", old2, old2) == []

    store.upsert_bars("bitcoin", [_bar(ts=now - 50 * 86400)])
    assert store.prune_if_due(now + 3600) is False
    # Deferred row was not pruned yet, and the 24h gate did not advance meta.
    assert store.bar_range("bitcoin", now - 50 * 86400, now - 50 * 86400)
    assert store.prune_if_due(now + 86400) is True
    assert store.get_meta("last_prune_ts") == str(now + 86400)
    assert store.bar_range("bitcoin", now - 50 * 86400, now - 50 * 86400) == []


def test_meta_get_set_and_seed_marker_rules(store):
    assert store.get_meta("missing") is None
    store.set_meta("seeded:bitcoin", json.dumps({"ts": 1000}))
    assert json.loads(store.get_meta("seeded:bitcoin"))["ts"] == 1000
    store.set_meta("seeded:bitcoin", json.dumps({"ts": 2000}))
    assert json.loads(store.get_meta("seeded:bitcoin"))["ts"] == 2000

    assert seed_marker_is_due(None, 1000) is True
    assert seed_marker_is_due("not-json", 1000) is True
    assert seed_marker_is_due(json.dumps({}), 1000) is True
    assert seed_marker_is_due(json.dumps({"ts": 1000}), 2000) is False
    assert seed_marker_is_due(json.dumps({"ts": 1000}), 1000 + 3599) is False
    assert seed_marker_is_due(json.dumps({"ts": 1000}), 1000 + 3600) is True
    assert seed_marker_is_due(json.dumps({"ts": 1000}), 1000 + 7200) is True


def test_open_default_store_uses_state_dir(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setattr("dashboard.storage.tempfile.gettempdir", lambda: str(tmp_path))

    store = open_default_store()
    try:
        assert store is not None
        assert store.path == state / "dashboard-crypto-stocks" / "history.db"
    finally:
        store.close()


def test_open_default_store_falls_back_to_temp(tmp_path, monkeypatch):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    monkeypatch.setattr("dashboard.storage.tempfile.gettempdir", lambda: str(temp_dir))

    store = open_default_store()
    try:
        assert store is not None
        assert store.path == temp_dir / "dashboard-crypto-stocks-history.db"
    finally:
        store.close()


def test_open_default_store_disabled_when_no_path_writable(tmp_path, monkeypatch):
    state_blocker = tmp_path / "state_file"
    state_blocker.write_text("x", encoding="utf-8")
    temp_blocker = tmp_path / "temp_file"
    temp_blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(state_blocker))
    monkeypatch.setattr(
        "dashboard.storage.tempfile.gettempdir", lambda: str(temp_blocker)
    )

    assert open_default_store() is None


def test_open_rejects_invalid_path(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    store = HistoryStore(blocker / "history.db")
    with pytest.raises((OSError, sqlite3.Error)):
        store.open()
