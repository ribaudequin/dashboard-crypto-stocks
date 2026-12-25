"""Tests for the SQLite history store and its schema/retention contracts."""

import json
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from dashboard.alerts import Alert, AlertState
from dashboard.config import LATEST_QUOTES_MAX_AGE_SECONDS
from dashboard.models import Quote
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
    assert SCHEMA_VERSION == 3
    assert version["value"] == "3"
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "prices",
        "bars",
        "snapshots",
        "meta",
        "alerts",
        "alert_state",
        "latest_quotes",
    } <= tables
    indexes = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
    }
    assert {"idx_prices_asset_ts", "idx_bars_asset_ts", "idx_alerts_ts"} <= indexes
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


def _quote(symbol="BTC", name="Bitcoin", price=50000.0, **overrides):
    data = dict(
        symbol=symbol,
        name=name,
        price=price,
        change_24h=100.0,
        change_percent_24h=2.0,
        updated_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        source="coingecko",
        error=None,
        volume=1234.0,
        day_high=51000.0,
        day_low=49000.0,
    )
    data.update(overrides)
    return Quote(**data)


def test_latest_quotes_roundtrip_and_record_cycle_updates_cache(store):
    store.save_latest_quotes({"bitcoin": _quote()}, 1000)
    loaded = store.load_latest_quotes(["bitcoin", "missing"], now=1000)
    assert set(loaded) == {"bitcoin"}
    cached = loaded["bitcoin"]
    assert cached.price == 50000.0
    assert cached.updated_at == datetime(2026, 1,2,3,4,5, tzinfo=timezone.utc)
    assert cached.cached is True
    assert cached.is_live is False and cached.is_stale is True
    assert store.load_latest_quotes([]) == {}

    # Invalid/error quotes do not replace a valid cached price.
    store.save_latest_quotes(
        {"bitcoin": _quote(price=None, error="API error")}, 2000
    )
    assert store.load_latest_quotes(["bitcoin"], now=2000)["bitcoin"].price == 50000.0

    # Quotes with an error are ignored even when a price is present.
    store.save_latest_quotes(
        {"bitcoin": _quote(price=1.0, error="timeout")}, 2500
    )
    assert store.load_latest_quotes(["bitcoin"], now=2500)["bitcoin"].price == 50000.0

    store.record_cycle(
        {"bitcoin": _quote(price=51000.0)},
        [],
        [],
        {},
        3000,
        quotes={"bitcoin": _quote(price=51000.0)},
    )
    assert store.load_latest_quotes(["bitcoin"], now=3000)["bitcoin"].price == 51000.0


def test_load_latest_quotes_expires_old_rows_and_keeps_exact_limit(store, caplog):
    store.save_latest_quotes({"bitcoin": _quote()}, 1000)
    store.save_latest_quotes(
        {"ethereum": _quote("ETH", "Ethereum", price=3000.0)}, 2000
    )
    with caplog.at_level("INFO", logger="dashboard.storage"):
        loaded = store.load_latest_quotes(
            ["bitcoin", "ethereum"], max_age_seconds=1000, now=3000
        )
    # ethereum was saved exactly max_age_seconds ago and is kept.
    assert set(loaded) == {"ethereum"}
    assert "Removed 1 expired cached quote(s)" in caplog.text
    assert set(
        store.load_latest_quotes(
            ["bitcoin", "ethereum"], max_age_seconds=None
        )
    ) == {"ethereum"}

    # Default limit comes from config (7 days).
    store.save_latest_quotes({"bitcoin": _quote()}, 100000)
    kept = store.load_latest_quotes(
        ["bitcoin"], now=100000 + LATEST_QUOTES_MAX_AGE_SECONDS
    )
    assert set(kept) == {"bitcoin"}
    store.save_latest_quotes({"bitcoin": _quote()}, 100000)
    expired = store.load_latest_quotes(
        ["bitcoin"], now=100001 + LATEST_QUOTES_MAX_AGE_SECONDS
    )
    assert expired == {}


def test_delete_latest_quotes_removes_cache_but_keeps_bars(store):
    store.save_latest_quotes(
        {"bitcoin": _quote(), "ethereum": _quote("ETH", "Ethereum")}, 1000
    )
    store.upsert_bars("ethereum", [_bar(ts=3600, close=3000.0)], source="coingecko")

    assert store.delete_latest_quotes(["ethereum", "missing"]) == 1
    assert store.delete_latest_quotes([]) == 0
    remaining = store.load_latest_quotes(
        ["bitcoin", "ethereum"], max_age_seconds=None
    )
    assert set(remaining) == {"bitcoin"}
    assert [bar.close for bar in store.recent_bars("ethereum", 10)] == [3000.0]


def test_latest_quotes_skip_nan_price_and_clear_non_finite_fields(store):
    store.save_latest_quotes({"bitcoin": _quote()}, 1000)
    store.save_latest_quotes({"bitcoin": _quote(price=float("nan"))}, 2000)
    store.save_latest_quotes({"bitcoin": _quote(price=float("inf"))}, 2000)
    loaded = store.load_latest_quotes(["bitcoin"], max_age_seconds=None)["bitcoin"]
    assert loaded.price == 50000.0

    store.save_latest_quotes(
        {
            "bitcoin": _quote(
                price=51000.0,
                volume=float("inf"),
                day_high=float("nan"),
                day_low=float("-inf"),
                change_24h=float("nan"),
                change_percent_24h=float("inf"),
            )
        },
        3000,
    )
    loaded = store.load_latest_quotes(["bitcoin"], max_age_seconds=None)["bitcoin"]
    assert loaded.price == 51000.0
    assert loaded.volume is None
    assert loaded.day_high is None
    assert loaded.day_low is None
    assert loaded.change_24h is None
    assert loaded.change_percent_24h is None


def test_latest_quotes_naive_updated_at_is_stored_as_utc(store):
    naive = datetime(2026, 1, 2, 3, 4, 5)
    store.save_latest_quotes({"bitcoin": _quote(updated_at=naive)}, 1000)
    cached = store.load_latest_quotes(["bitcoin"], max_age_seconds=None)["bitcoin"]
    assert cached.updated_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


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


def test_record_cycle_accepts_mapping_shapes_and_persists_alerts(store):
    quote = SimpleNamespace(source="coingecko", price=50000.0)
    bar = _bar(ts=3600, close=49000.0)
    alert = Alert("bitcoin", "rsi_high", "BTC: RSI 74 (sobrecomprado)", 7200)
    state = AlertState("bitcoin", "rsi_high", active=True, last_fired_ts=7200)
    store.record_cycle(
        {"bitcoin": quote},
        {"bitcoin": [bar]},
        [_price(ts=3600, price=50000.0)],
        {"bitcoin": {"signal": "COMPRA", "score": 2, "rsi": 60.0, "ema_gap": 0.5}},
        7200,
        alerts=[alert],
        alert_states=[state],
    )

    assert store.recent_bars("bitcoin", 10) == [bar]
    snapshot = store.latest_snapshot_before("bitcoin", 8000)
    assert snapshot is not None
    assert snapshot.ts == 7200
    assert snapshot.close == 50000.0
    assert snapshot.signal == "COMPRA"
    assert store.recent_alerts() == [alert]
    stored_state = store.get_alert_state("bitcoin", "rsi_high")
    assert stored_state is not None
    assert stored_state.active is True
    assert stored_state.last_fired_ts == 7200
    assert stored_state.last_sign == 0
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


def _alert(asset="bitcoin", kind="rsi_high", message="BTC: RSI 74 (sobrecomprado)", ts=100):
    return Alert(asset=asset, kind=kind, message=message, ts=ts)


def _alert_state(
    asset="bitcoin",
    kind="rsi_high",
    *,
    active=True,
    last_fired_ts=100,
    last_sign=0,
):
    return AlertState(
        asset=asset,
        kind=kind,
        active=active,
        last_fired_ts=last_fired_ts,
        last_sign=last_sign,
    )


_V1_SCHEMA = """
CREATE TABLE prices (
    asset TEXT NOT NULL,
    source TEXT NOT NULL,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('seed','live')),
    price REAL NOT NULL,
    synthetic_ts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (asset, source, ts)
);
CREATE TABLE bars (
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
CREATE TABLE snapshots (
    asset TEXT NOT NULL,
    ts INTEGER NOT NULL,
    signal TEXT,
    score INTEGER,
    close REAL,
    rsi REAL,
    ema_gap REAL,
    PRIMARY KEY (asset, ts)
);
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX idx_prices_asset_ts ON prices(asset, ts);
CREATE INDEX idx_bars_asset_ts ON bars(asset, ts);
INSERT INTO meta(key, value) VALUES('schema_version', '1');
INSERT INTO prices(asset, source, ts, kind, price, synthetic_ts)
VALUES('bitcoin', 'coingecko', 100, 'live', 50000.0, 0);
INSERT INTO snapshots(asset, ts, signal, score, close, rsi, ema_gap)
VALUES('bitcoin', 100, 'COMPRA', 2, 50000.0, 55.0, 1.2);
"""


def test_migrates_v1_database_to_latest_schema_preserving_data(tmp_path):
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(_V1_SCHEMA)
    conn.commit()
    conn.close()

    store = HistoryStore(path)
    store.open()
    try:
        version = store._conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        assert version["value"] == str(SCHEMA_VERSION) == "3"
        tables = {
            row["name"]
            for row in store._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"alerts", "alert_state", "latest_quotes"} <= tables
        indexes = {
            row["name"]
            for row in store._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_alerts_ts" in indexes

        # Existing v1 rows survive the migration.
        assert store.recent_prices("bitcoin", 10)[0].price == 50000.0
        assert store.latest_snapshot_before("bitcoin", 101).signal == "COMPRA"

        # New Phase 5 tables are usable immediately.
        store.upsert_alert_event(_alert(ts=200))
        store.save_alert_state(_alert_state(last_fired_ts=200))
        assert [a.ts for a in store.recent_alerts()] == [200]
        assert store.get_alert_state("bitcoin", "rsi_high").last_fired_ts == 200
    finally:
        store.close()


def test_alert_events_and_state_persist_across_reopen(tmp_path):
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    store.open()
    try:
        store.upsert_alert_event(_alert(ts=100, message="first"))
        store.upsert_alert_event(_alert(ts=100, message="updated"))
        alerts = store.recent_alerts()
        assert len(alerts) == 1
        assert alerts[0].message == "updated"
        assert alerts[0].kind == "rsi_high"

        store.upsert_alert_event(_alert(ts=200, message="second"))
        assert [a.ts for a in store.recent_alerts()] == [100, 200]
        assert [a.ts for a in store.recent_alerts("bitcoin", 1)] == [200]
        assert store.recent_alerts("ethereum") == []
        assert store.recent_alerts(limit=0) == []

        assert store.get_alert_state("bitcoin", "rsi_high") is None
        store.save_alert_state(
            _alert_state(active=True, last_fired_ts=200, last_sign=0)
        )
        state = store.get_alert_state("bitcoin", "rsi_high")
        assert state is not None
        assert state.active is True
        assert state.last_fired_ts == 200

        store.save_alert_states(
            [
                _alert_state(
                    kind="ema_cross",
                    active=False,
                    last_fired_ts=None,
                    last_sign=1,
                )
            ]
        )
    finally:
        store.close()

    reopened = HistoryStore(path)
    reopened.open()
    try:
        state = reopened.get_alert_state("bitcoin", "rsi_high")
        assert state is not None
        assert state.active is True
        assert state.last_fired_ts == 200
        ema_state = reopened.get_alert_state("bitcoin", "ema_cross")
        assert ema_state is not None
        assert ema_state.active is False
        assert ema_state.last_fired_ts is None
        assert ema_state.last_sign == 1
    finally:
        reopened.close()


def test_alert_state_listing_filtering_and_pruning(store):
    store.save_alert_states(
        [
            _alert_state("bitcoin", "rsi_high", active=True, last_fired_ts=500),
            _alert_state("ethereum", "rsi_low", active=False, last_fired_ts=None),
        ]
    )
    assert len(store.get_alert_states()) == 2
    only_btc = store.get_alert_states(["bitcoin"])
    assert [s.asset for s in only_btc] == ["bitcoin"]
    assert store.get_alert_states([]) == []

    store.upsert_alert_event(_alert(ts=100, message="old"))
    store.upsert_alert_event(_alert(ts=500, message="recent"))

    assert store.prune_alerts(200) == 1
    assert [a.ts for a in store.recent_alerts()] == [500]
    # alert_state rows are never pruned.
    assert len(store.get_alert_states()) == 2

    store.upsert_alert_event(_alert(ts=50, message="old again"))
    assert store.prune(200) == 1
    assert [a.ts for a in store.recent_alerts()] == [500]

    now = 3_000_000
    old_ts = now - 31 * 86400
    store.upsert_alert_event(_alert(ts=old_ts, message="retention"))
    assert store.prune_if_due(now) is True
    assert old_ts not in [a.ts for a in store.recent_alerts(limit=100)]
    assert len(store.get_alert_states()) == 2


def test_record_cycle_alerts_and_states_roll_back_together(store):
    quote = SimpleNamespace(source="coingecko", price=50000.0)
    with pytest.raises(AttributeError):
        store.record_cycle(
            {"bitcoin": quote},
            {"bitcoin": [_bar(ts=3600, close=49000.0)]},
            [_price(ts=3600, price=50000.0)],
            {"bitcoin": {"signal": "COMPRA"}},
            7200,
            alerts=[object()],
            alert_states=[],
        )

    assert store.recent_bars("bitcoin", 10) == []
    assert store.recent_prices("bitcoin", 10) == []
    assert store.latest_snapshot_before("bitcoin", 8000) is None
    assert store.recent_alerts() == []
