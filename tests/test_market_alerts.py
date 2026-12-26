"""Tests for opt-in market open/close alerts (Phase 16)."""

from datetime import date, datetime, timezone

import pytest

from dashboard import i18n
from dashboard import service as service_module
from dashboard.markets import exchange_local_date
from dashboard.models import Quote
from dashboard.service import (
    MARKET_ALERT_META_PREFIX,
    MARKET_EVENT_CLOSE,
    MARKET_EVENT_EARLY_CLOSE,
    MARKET_EVENT_OPEN,
    DashboardService,
    _read_market_alert_states_sync,
)
from dashboard.storage import HistoryStore
from dashboard.watchlist import (
    AlertRules,
    AssetSpec,
    Watchlist,
    load_watchlist,
    serialize_watchlist,
)

UTC = timezone.utc


def _stock_watchlist(alerts):
    return Watchlist(
        crypto=(),
        stocks=(AssetSpec("NVDA", "stock", "NVDA", "NVIDIA"),),
        alerts=alerts,
        source="file",
    )


def _stock_quote(symbol):
    return Quote(
        symbol=symbol,
        name=symbol,
        price=100.0,
        change_24h=1.0,
        change_percent_24h=1.0,
        updated_at=datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        source="test",
        error=None,
    )


def _patch_fetches(monkeypatch):
    async def fake_crypto(*args, **kwargs):
        return {}, {}

    async def fake_stocks(symbols=None, delay_seconds=0.0, *, include_history=True):
        return {symbol: _stock_quote(symbol) for symbol in symbols or ()}, {}

    monkeypatch.setattr(service_module, "fetch_crypto_quotes", fake_crypto)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", fake_stocks)


def _set_clock(monkeypatch, instant):
    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return instant.replace(tzinfo=None)
            return instant.astimezone(tz)

    monkeypatch.setattr(service_module, "datetime", _FixedDatetime)


def _recorder():
    calls = []

    def notifier(title, body):
        calls.append((title, body))
        return True

    return calls, notifier


def _stored_store(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    return store


def _attach_store(service, store):
    from concurrent.futures import ThreadPoolExecutor

    service._history_store = store
    service._history_executor = ThreadPoolExecutor(max_workers=1)


def test_watchlist_market_flags_default_off_and_roundtrip_true(tmp_path):
    text = '[[stock]]\nsymbol = "NVDA"\n[alerts]\nmarket_open = true\nearly_close = true\n'
    path = tmp_path / "watchlist.toml"
    path.write_text(text, encoding="utf-8")
    watchlist = load_watchlist(path)
    assert watchlist.error is None
    assert watchlist.alerts.market_open is True
    assert watchlist.alerts.market_close is False
    assert watchlist.alerts.early_close is True

    dumped = serialize_watchlist(watchlist)
    assert "market_open = true" in dumped
    assert "early_close = true" in dumped
    assert "market_close =" not in dumped

    defaults = _stock_watchlist(AlertRules())
    default_dump = serialize_watchlist(defaults)
    assert "market_open" not in default_dump
    assert "market_close" not in default_dump
    assert "early_close" not in default_dump


def test_watchlist_market_flags_reject_non_boolean(tmp_path):
    for flag in ("market_open", "market_close", "early_close"):
        text = f'[[stock]]\nsymbol = "NVDA"\n[alerts]\n{flag} = "yes"\n'
        path = tmp_path / f"{flag}.toml"
        path.write_text(text, encoding="utf-8")
        watchlist = load_watchlist(path)
        assert watchlist.source == "defaults", flag
        assert watchlist.error


def test_exchange_local_date_uses_exchange_timezone_across_dst():
    # US Eastern: EST (UTC-5) in December and EDT (UTC-4) in July.
    assert exchange_local_date("us", datetime(2026, 12, 23, 4, 30, tzinfo=UTC)) == date(
        2026, 12, 22
    )
    assert exchange_local_date("us", datetime(2026, 12, 23, 5, 30, tzinfo=UTC)) == date(
        2026, 12, 23
    )
    assert exchange_local_date("us", datetime(2026, 7, 1, 3, 30, tzinfo=UTC)) == date(
        2026, 6, 30
    )
    assert exchange_local_date("us", datetime(2026, 7, 1, 4, 30, tzinfo=UTC)) == date(
        2026, 7, 1
    )
    # Lisbon: WET (UTC+0) in December, WEST (UTC+1) in July.
    assert exchange_local_date(
        "lisbon", datetime(2026, 12, 23, 23, 30, tzinfo=UTC)
    ) == date(2026, 12, 23)
    assert exchange_local_date(
        "lisbon", datetime(2026, 7, 1, 23, 30, tzinfo=UTC)
    ) == date(2026, 7, 2)


@pytest.mark.asyncio
async def test_open_and_close_fire_once_per_transition(monkeypatch):
    _patch_fetches(monkeypatch)
    calls, notifier = _recorder()
    watchlist = _stock_watchlist(
        AlertRules(market_open=True, market_close=True, early_close=True)
    )
    svc = DashboardService(watchlist=watchlist, notifier=notifier, notifications_enabled=True)

    times = [
        datetime(2026, 12, 23, 14, 0, tzinfo=UTC),  # pre-open baseline
        datetime(2026, 12, 23, 14, 55, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),  # open
        datetime(2026, 12, 23, 15, 5, tzinfo=UTC),
        datetime(2026, 12, 23, 21, 30, tzinfo=UTC),  # close (16:30 EST)
        datetime(2026, 12, 23, 21, 35, tzinfo=UTC),
    ]
    for instant in times:
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()

    assert calls == [
        ("Mercado: 1 alerta(s)", "EUA: mercado aberto"),
        ("Mercado: 1 alerta(s)", "EUA: mercado fechado"),
    ]
    assert svc.last_market_alerts == []
    assert svc.last_cycle_alerts == []
    events = svc._market_alert_states["us"]["events"]
    assert events[MARKET_EVENT_OPEN]["sent_ok"] is True
    assert events[MARKET_EVENT_CLOSE]["sent_ok"] is True


@pytest.mark.asyncio
async def test_first_observation_never_fires_and_weekend_is_silent(monkeypatch):
    _patch_fetches(monkeypatch)
    rules = AlertRules(market_open=True, market_close=True, early_close=True)

    # Starting after the market is already open arms state without an alert.
    calls, notifier = _recorder()
    svc = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier, notifications_enabled=True)
    _set_clock(monkeypatch, datetime(2026, 12, 21, 15, 0, tzinfo=UTC))
    await svc.refresh_all()
    assert calls == []

    # Friday open -> Saturday closed (new local date) -> Monday pre-open -> open.
    calls2, notifier2 = _recorder()
    svc2 = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier2, notifications_enabled=True)
    for instant in (
        datetime(2026, 12, 18, 15, 0, tzinfo=UTC),  # Friday open baseline
        datetime(2026, 12, 19, 15, 0, tzinfo=UTC),  # Saturday closed
        datetime(2026, 12, 21, 14, 0, tzinfo=UTC),  # Monday pre-open
        datetime(2026, 12, 21, 15, 0, tzinfo=UTC),  # Monday open
    ):
        _set_clock(monkeypatch, instant)
        await svc2.refresh_all()
    assert calls2 == [("Mercado: 1 alerta(s)", "EUA: mercado aberto")]


@pytest.mark.asyncio
async def test_early_close_fires_early_close_once_not_market_close(monkeypatch):
    _patch_fetches(monkeypatch)
    rules = AlertRules(market_open=True, market_close=True, early_close=True)
    calls, notifier = _recorder()
    svc = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier, notifications_enabled=True)
    for instant in (
        datetime(2026, 12, 24, 14, 0, tzinfo=UTC),  # pre-open baseline
        datetime(2026, 12, 24, 15, 0, tzinfo=UTC),  # open (10:00 EST)
        datetime(2026, 12, 24, 18, 30, tzinfo=UTC),  # after 13:00 EST early close
        datetime(2026, 12, 24, 18, 35, tzinfo=UTC),
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert calls == [
        ("Mercado: 1 alerta(s)", "EUA: mercado aberto"),
        ("Mercado: 1 alerta(s)", "EUA: fecho antecipado"),
    ]
    assert svc.last_market_alerts == []
    events = svc._market_alert_states["us"]["events"]
    assert events[MARKET_EVENT_EARLY_CLOSE]["sent_ok"] is True
    assert MARKET_EVENT_CLOSE not in events


@pytest.mark.asyncio
async def test_psi20_watchlist_uses_lisbon_market_and_local_times(monkeypatch):
    _patch_fetches(monkeypatch)
    watchlist = Watchlist(
        crypto=(),
        stocks=(),
        psi20=(AssetSpec("CTT.LS", "stock", "CTT", "CTT"),),
        alerts=AlertRules(market_open=True, market_close=True),
        source="file",
    )
    calls, notifier = _recorder()
    svc = DashboardService(watchlist=watchlist, notifier=notifier, notifications_enabled=True)
    for instant in (
        datetime(2026, 12, 23, 7, 30, tzinfo=UTC),  # 07:30 WET pre-open
        datetime(2026, 12, 23, 8, 30, tzinfo=UTC),  # 08:30 WET open
        datetime(2026, 12, 23, 17, 0, tzinfo=UTC),  # 17:00 WET closed
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert calls == [
        ("Mercado: 1 alerta(s)", "Lisboa: mercado aberto"),
        ("Mercado: 1 alerta(s)", "Lisboa: mercado fechado"),
    ]


@pytest.mark.asyncio
async def test_early_close_falls_back_to_market_close_when_early_rule_off(monkeypatch):
    _patch_fetches(monkeypatch)
    rules = AlertRules(market_open=False, market_close=True, early_close=False)
    calls, notifier = _recorder()
    svc = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier, notifications_enabled=True)
    for instant in (
        datetime(2026, 12, 24, 14, 0, tzinfo=UTC),
        datetime(2026, 12, 24, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 24, 18, 30, tzinfo=UTC),
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert calls == [("Mercado: 1 alerta(s)", "EUA: mercado fechado")]


@pytest.mark.asyncio
async def test_restart_same_date_is_idempotent_and_midnight_date_change_is_silent(
    monkeypatch, tmp_path
):
    _patch_fetches(monkeypatch)
    rules = AlertRules(market_open=True, market_close=True, early_close=True)
    store = _stored_store(tmp_path)

    calls, notifier = _recorder()
    svc = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier, notifications_enabled=True)
    _attach_store(svc, store)
    try:
        _set_clock(monkeypatch, datetime(2026, 12, 23, 14, 0, tzinfo=UTC))
        await svc.refresh_all()
        _set_clock(monkeypatch, datetime(2026, 12, 23, 15, 0, tzinfo=UTC))
        await svc.refresh_all()
        assert len(calls) == 1
        meta = store.get_meta(f"{MARKET_ALERT_META_PREFIX}us")
        assert meta is not None and '"sent_ok": true' in meta
    finally:
        await svc.stop()

    # New service, same database: the already-sent open does not repeat.
    store2 = _stored_store(tmp_path)
    calls2, notifier2 = _recorder()
    svc2 = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier2, notifications_enabled=True)
    _attach_store(svc2, store2)
    try:
        _set_clock(monkeypatch, datetime(2026, 12, 23, 15, 5, tzinfo=UTC))
        await svc2.refresh_all()
        assert calls2 == []
        # 00:00:30 EST on the next day (05:00:30 UTC): date changed, no close alert.
        _set_clock(monkeypatch, datetime(2026, 12, 24, 5, 0, 30, tzinfo=UTC))
        await svc2.refresh_all()
        assert calls2 == []
        # Pre-open baseline for the new local date, then open fires.
        _set_clock(monkeypatch, datetime(2026, 12, 24, 14, 0, tzinfo=UTC))
        await svc2.refresh_all()
        _set_clock(monkeypatch, datetime(2026, 12, 24, 15, 0, tzinfo=UTC))
        await svc2.refresh_all()
        assert calls2 == [("Mercado: 1 alerta(s)", "EUA: mercado aberto")]
    finally:
        await svc2.stop()


@pytest.mark.asyncio
async def test_failed_notification_retries_once_then_marks_failed(monkeypatch):
    _patch_fetches(monkeypatch)
    rules = AlertRules(market_open=True)
    attempts = []
    results = [False, False, True]

    def notifier(title, body):
        attempts.append((title, body))
        return results[min(len(attempts) - 1, len(results) - 1)]

    svc = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier, notifications_enabled=True)
    for instant in (
        datetime(2026, 12, 23, 14, 0, tzinfo=UTC),  # baseline pre-open
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),  # open, failure 1
        datetime(2026, 12, 23, 15, 5, tzinfo=UTC),  # retry, failure 2 -> failed
        datetime(2026, 12, 23, 15, 10, tzinfo=UTC),  # no more retries
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert len(attempts) == 2
    state = svc._market_alert_states["us"]
    assert state["events"][MARKET_EVENT_OPEN]["attempts"] == 2
    assert state["events"][MARKET_EVENT_OPEN]["failed"] is True
    assert state["events"][MARKET_EVENT_OPEN]["sent_ok"] is False
    assert svc.last_market_alerts == []


@pytest.mark.asyncio
async def test_failed_notification_retry_success_sends_once(monkeypatch):
    _patch_fetches(monkeypatch)
    rules = AlertRules(market_open=True)
    attempts = []
    results = [False, True]

    def notifier(title, body):
        attempts.append(body)
        return results[min(len(attempts) - 1, len(results) - 1)]

    svc = DashboardService(watchlist=_stock_watchlist(rules), notifier=notifier, notifications_enabled=True)
    for instant in (
        datetime(2026, 12, 23, 14, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 5, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 10, tzinfo=UTC),
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert attempts == ["EUA: mercado aberto", "EUA: mercado aberto"]
    state = svc._market_alert_states["us"]
    assert state["events"][MARKET_EVENT_OPEN]["sent_ok"] is True
    assert state["events"][MARKET_EVENT_OPEN]["failed"] is False
    assert [a.event for a in svc.last_market_alerts] == []


@pytest.mark.asyncio
async def test_notifier_exception_is_retried_and_does_not_break_cycle(monkeypatch):
    _patch_fetches(monkeypatch)

    class Broken:
        def __init__(self):
            self.calls = 0

        def __call__(self, title, body):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("dbus down")
            return True

    notifier = Broken()
    svc = DashboardService(
        watchlist=_stock_watchlist(AlertRules(market_open=True)),
        notifier=notifier,
        notifications_enabled=True,
    )
    for instant in (
        datetime(2026, 12, 23, 14, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 5, tzinfo=UTC),
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert notifier.calls == 2
    assert svc._market_alert_states["us"]["events"][MARKET_EVENT_OPEN]["sent_ok"] is True


@pytest.mark.asyncio
async def test_default_off_writes_no_market_state_and_sends_nothing(monkeypatch, tmp_path):
    _patch_fetches(monkeypatch)
    store = _stored_store(tmp_path)
    calls, notifier = _recorder()
    svc = DashboardService(watchlist=_stock_watchlist(AlertRules()), notifier=notifier, notifications_enabled=True)
    _attach_store(svc, store)
    try:
        for instant in (
            datetime(2026, 12, 23, 14, 0, tzinfo=UTC),
            datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
            datetime(2026, 12, 23, 21, 30, tzinfo=UTC),
        ):
            _set_clock(monkeypatch, instant)
            await svc.refresh_all()
        assert calls == []
        assert store.get_meta(f"{MARKET_ALERT_META_PREFIX}us") is None
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_notifications_disabled_skips_market_alerts(monkeypatch):
    _patch_fetches(monkeypatch)
    calls, notifier = _recorder()
    svc = DashboardService(
        watchlist=_stock_watchlist(AlertRules(market_open=True)), notifier=notifier
    )
    assert svc.notifications_enabled is False
    for instant in (
        datetime(2026, 12, 23, 14, 0, tzinfo=UTC),
        datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
    ):
        _set_clock(monkeypatch, instant)
        await svc.refresh_all()
    assert calls == []
    assert svc.last_market_alerts == []


@pytest.mark.asyncio
async def test_english_notification_text(monkeypatch):
    _patch_fetches(monkeypatch)
    previous = i18n.get_language()
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        calls, notifier = _recorder()
        svc = DashboardService(
            watchlist=_stock_watchlist(AlertRules(market_open=True)),
            notifier=notifier,
            notifications_enabled=True,
        )
        for instant in (
            datetime(2026, 12, 23, 14, 0, tzinfo=UTC),
            datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        ):
            _set_clock(monkeypatch, instant)
            await svc.refresh_all()
        assert calls == [("Market: 1 alert(s)", "US: market open")]
    finally:
        i18n.set_language(previous)


def test_old_market_alert_state_is_pruned(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    store.open()
    try:
        key = f"{MARKET_ALERT_META_PREFIX}us"
        store.set_meta(
            key,
            '{"date": "2026-12-01", "is_open": true, "reason": "open", "events": {}}',
        )
        result = _read_market_alert_states_sync(store, {"us": "2026-12-16"})
        assert result == {"us": None}
        assert store.get_meta(key) is None

        store.set_meta(
            key,
            '{"date": "2026-12-20", "is_open": true, "reason": "open", "events": {}}',
        )
        result = _read_market_alert_states_sync(store, {"us": "2026-12-16"})
        assert result["us"]["date"] == "2026-12-20"
        assert store.get_meta(key) is not None
    finally:
        store.close()


def test_market_alert_i18n_strings_exist_in_both_languages():
    previous = i18n.get_language()
    try:
        for language, expected in (
            (
                i18n.LANGUAGE_PT_PT,
                (
                    "EUA: mercado aberto",
                    "EUA: mercado fechado",
                    "EUA: fecho antecipado",
                    "Mercado: 1 alerta(s)",
                ),
            ),
            (
                i18n.LANGUAGE_EN,
                (
                    "US: market open",
                    "US: market closed",
                    "US: early close",
                    "Market: 1 alert(s)",
                ),
            ),
        ):
            i18n.set_language(language)
            actual = (
                i18n.t("alert_market_open", market=i18n.t("market_name_us")),
                i18n.t("alert_market_close", market=i18n.t("market_name_us")),
                i18n.t("alert_market_early_close", market=i18n.t("market_name_us")),
                i18n.t("notify_market_title", count=1),
            )
            assert actual == expected
    finally:
        i18n.set_language(previous)
