"""Tests for the post-cycle alert engine (contract C4)."""

from datetime import datetime, timezone

from dashboard.alerts import (
    KIND_EMA_CROSS,
    KIND_PERCENT_CHANGE,
    KIND_PRICE_ABOVE,
    KIND_PRICE_BELOW,
    KIND_RSI_HIGH,
    KIND_RSI_LOW,
    KIND_SIGNAL_CHANGE,
    AlertEngine,
    AlertState,
    evaluate,
    is_baseline_cycle,
)
from dashboard.analysis import SIGNAL_BUY, SIGNAL_SELL
from dashboard.models import Quote
from dashboard.series import Bar
from dashboard.watchlist import AlertRules, AssetAlertRule

NOW = 1_700_000_000


def _quote(price=100.0, change_pct=0.0, *, symbol="BTC", error=None, cached=False):
    return Quote(
        symbol=symbol,
        name=symbol,
        price=price,
        change_24h=0.0,
        change_percent_24h=change_pct,
        updated_at=datetime.now(timezone.utc),
        source="coingecko",
        error=error,
        cached=cached,
    )


def _bars(closes):
    return [
        Bar(
            ts=i * 3600,
            close=float(value),
            high=None,
            low=None,
            has_ohlc=False,
            synthetic_ts=True,
        )
        for i, value in enumerate(closes)
    ]


RISING = _bars([100.0 + i for i in range(30)])
FALLING = _bars([200.0 - i * 2.0 for i in range(30)])
FLAT = _bars([100.0] * 25)


def _rules(**overrides):
    defaults = dict(
        cooldown_minutes=1,
        percent_change_abs=0.0,
        rsi_high=100.0,
        rsi_low=0.0,
        signal_change=False,
        ema_cross=False,
        first_cycle_baseline=False,
        baseline_max_age_hours=24.0,
        asset_rules=(),
    )
    defaults.update(overrides)
    return AlertRules(**defaults)


def _prev(ts=NOW - 60, signal="MANTER"):
    return {"ts": ts, "signal": signal}


def _state_map(states):
    return {(state.asset, state.kind): state for state in states}


def _kinds(evaluation):
    return {alert.kind for alert in evaluation.alerts}


def _states(evaluation):
    return {state.kind: state for state in evaluation.states}


def test_price_above_and_below_are_edge_triggered_with_rearm():
    rules = _rules(
        cooldown_minutes=1,
        asset_rules=(
            AssetAlertRule("bitcoin", price_above=100.0, price_below=90.0),
        ),
    )
    now = NOW

    result = evaluate(
        "bitcoin", _quote(price=95.0), [], _prev(now), {}, rules, now
    )
    assert result.alerts == []
    states = _state_map(result.states)
    assert states[("bitcoin", KIND_PRICE_ABOVE)].active is False
    assert states[("bitcoin", KIND_PRICE_BELOW)].active is False

    now += 100
    result = evaluate(
        "bitcoin", _quote(price=101.0), [], _prev(now), states, rules, now
    )
    assert _kinds(result) == {KIND_PRICE_ABOVE}
    assert result.alerts[0].message == "BTC: preço $101.00 acima de $100.00"
    assert result.alerts[0].ts == now
    states = _state_map(result.states)
    assert states[("bitcoin", KIND_PRICE_ABOVE)].active is True
    assert states[("bitcoin", KIND_PRICE_ABOVE)].last_fired_ts == now

    now += 100
    result = evaluate(
        "bitcoin", _quote(price=102.0), [], _prev(now), states, rules, now
    )
    assert result.alerts == []
    states = _state_map(result.states)

    now += 100
    result = evaluate(
        "bitcoin", _quote(price=95.0), [], _prev(now), states, rules, now
    )
    assert result.alerts == []
    states = _state_map(result.states)
    assert states[("bitcoin", KIND_PRICE_ABOVE)].active is False

    now += 100
    result = evaluate(
        "bitcoin", _quote(price=101.0), [], _prev(now), states, rules, now
    )
    assert _kinds(result) == {KIND_PRICE_ABOVE}
    states = _state_map(result.states)

    now += 100
    result = evaluate(
        "bitcoin", _quote(price=85.0), [], _prev(now), states, rules, now
    )
    assert _kinds(result) == {KIND_PRICE_BELOW}
    assert result.alerts[0].message == "BTC: preço $85.00 abaixo de $90.00"


def test_price_alert_uses_euro_for_psi20_asset():
    rules = _rules(
        asset_rules=(AssetAlertRule("CTT.LS", price_above=5.0, price_below=4.0),)
    )
    result = evaluate(
        "CTT.LS",
        _quote(price=5.54, symbol="CTT"),
        [],
        _prev(NOW),
        {},
        rules,
        NOW,
    )
    assert _kinds(result) == {KIND_PRICE_ABOVE}
    assert result.alerts[0].message == "CTT: preço €5.54 acima de €5.00"


def test_price_alert_keeps_low_pharol_price_precise():
    rules = _rules(
        asset_rules=(AssetAlertRule("PHR.LS", price_below=0.10),)
    )
    result = evaluate(
        "PHR.LS",
        _quote(price=0.0964, symbol="PHR"),
        [],
        _prev(NOW),
        {},
        rules,
        NOW,
    )
    assert _kinds(result) == {KIND_PRICE_BELOW}
    assert result.alerts[0].message == "PHR: preço €0.0964 abaixo de €0.10"


def test_asset_rule_lookup_is_case_insensitive_and_scoped_to_asset():
    rules = _rules(
        asset_rules=(AssetAlertRule("Bitcoin", price_above=100.0),)
    )
    other = evaluate(
        "ethereum",
        _quote(price=200.0, symbol="ETH"),
        [],
        _prev(NOW),
        {},
        rules,
        NOW,
    )
    assert other.alerts == []

    same = evaluate(
        "bitcoin", _quote(price=200.0), [], _prev(NOW), {}, rules, NOW
    )
    assert _kinds(same) == {KIND_PRICE_ABOVE}


def test_percent_change_abs_edge_threshold_and_signs():
    rules = _rules(percent_change_abs=5.0)
    now = NOW
    states = {}

    result = evaluate(
        "bitcoin", _quote(change_pct=4.9), [], _prev(now), states, rules, now
    )
    assert result.alerts == []
    states = _state_map(result.states)
    assert states[("bitcoin", KIND_PERCENT_CHANGE)].active is False

    now += 100
    result = evaluate(
        "bitcoin", _quote(change_pct=5.0), [], _prev(now), states, rules, now
    )
    assert _kinds(result) == {KIND_PERCENT_CHANGE}
    assert result.alerts[0].message == "BTC: +5.00% em 24h"
    states = _state_map(result.states)

    now += 100
    result = evaluate(
        "bitcoin", _quote(change_pct=6.0), [], _prev(now), states, rules, now
    )
    assert result.alerts == []
    states = _state_map(result.states)

    now += 100
    result = evaluate(
        "bitcoin", _quote(change_pct=-1.0), [], _prev(now), states, rules, now
    )
    assert result.alerts == []
    states = _state_map(result.states)

    now += 100
    result = evaluate(
        "bitcoin", _quote(change_pct=-5.5), [], _prev(now), states, rules, now
    )
    assert _kinds(result) == {KIND_PERCENT_CHANGE}
    assert result.alerts[0].message == "BTC: -5.50% em 24h"


def test_rsi_high_and_low_crossing():
    rules = _rules(rsi_high=70.0, rsi_low=30.0)
    high = evaluate(
        "bitcoin", _quote(), RISING, _prev(NOW), {}, rules, NOW
    )
    assert _kinds(high) == {KIND_RSI_HIGH}
    assert high.alerts[0].message == "BTC: RSI 100 (sobrecomprado)"
    states = _state_map(high.states)

    again = evaluate(
        "bitcoin", _quote(), RISING, _prev(NOW + 100), states, rules, NOW + 100
    )
    assert again.alerts == []

    low = evaluate(
        "bitcoin", _quote(), FALLING, _prev(NOW), {}, rules, NOW
    )
    assert _kinds(low) == {KIND_RSI_LOW}
    assert low.alerts[0].message == "BTC: RSI 0 (sobrevendido)"

    flat = evaluate(
        "bitcoin", _quote(), FLAT, _prev(NOW), {}, rules, NOW
    )
    assert flat.alerts == []
    flat_states = _state_map(flat.states)
    assert flat_states[("bitcoin", KIND_RSI_HIGH)].active is False


def test_signal_change_event_only_when_signals_differ():
    rules = _rules(signal_change=True)
    changed = evaluate(
        "bitcoin",
        _quote(),
        RISING,
        _prev(NOW, signal=SIGNAL_SELL),
        {},
        rules,
        NOW,
    )
    assert _kinds(changed) == {KIND_SIGNAL_CHANGE}
    assert changed.alerts[0].message == "BTC: sinal mudou para COMPRA"

    same = evaluate(
        "bitcoin", _quote(), RISING, _prev(NOW, signal=SIGNAL_BUY), {}, rules, NOW
    )
    assert same.alerts == []

    no_previous_signal = evaluate(
        "bitcoin", _quote(), RISING, _prev(NOW, signal=None), {}, rules, NOW
    )
    assert no_previous_signal.alerts == []

    no_current_signal = evaluate(
        "bitcoin", _quote(), [], _prev(NOW, signal=SIGNAL_SELL), {}, rules, NOW
    )
    assert no_current_signal.alerts == []


def test_ema_cross_event_uses_last_sign_and_preserves_it_on_zero_and_missing():
    rules = _rules(ema_cross=True)

    # First non-zero sign only records the baseline sign (no alert).
    first = evaluate(
        "bitcoin", _quote(), RISING, _prev(NOW), {}, rules, NOW
    )
    assert first.alerts == []
    states = _state_map(first.states)
    assert states[("bitcoin", KIND_EMA_CROSS)].last_sign == 1

    # + -> 0 (flat gap) does not fire and keeps last_sign=+1.
    zero = evaluate(
        "bitcoin", _quote(), FLAT, _prev(NOW + 100), states, rules, NOW + 100
    )
    assert zero.alerts == []
    states = _state_map(zero.states)
    assert states[("bitcoin", KIND_EMA_CROSS)].last_sign == 1

    # Missing gap (no bars) also keeps last_sign unchanged.
    missing = evaluate(
        "bitcoin", _quote(), [], _prev(NOW + 200), states, rules, NOW + 200
    )
    assert missing.alerts == []
    states = _state_map(missing.states)
    assert states[("bitcoin", KIND_EMA_CROSS)].last_sign == 1

    # + -> - fires exactly once.
    cross = evaluate(
        "bitcoin", _quote(), FALLING, _prev(NOW + 300), states, rules, NOW + 300
    )
    assert _kinds(cross) == {KIND_EMA_CROSS}
    assert cross.alerts[0].message == "BTC: EMA 9 cruzou abaixo da EMA 21"
    states = _state_map(cross.states)
    assert states[("bitcoin", KIND_EMA_CROSS)].last_sign == -1

    repeat = evaluate(
        "bitcoin", _quote(), FALLING, _prev(NOW + 400), states, rules, NOW + 400
    )
    assert repeat.alerts == []


def test_baseline_cycle_suppresses_alerts_but_arms_state():
    rules = _rules(percent_change_abs=5.0, first_cycle_baseline=True)
    result = evaluate(
        "bitcoin", _quote(change_pct=10.0), [], None, {}, rules, NOW
    )
    assert result.baseline is True
    assert result.alerts == []
    states = _state_map(result.states)
    assert states[("bitcoin", KIND_PERCENT_CHANGE)].active is True

    # Next cycle with the same condition does not fire (edge armed at baseline).
    again = evaluate(
        "bitcoin",
        _quote(change_pct=10.0),
        [],
        _prev(NOW + 60),
        states,
        rules,
        NOW + 60,
    )
    assert again.baseline is False
    assert again.alerts == []


def test_baseline_records_ema_sign_without_firing():
    rules = _rules(ema_cross=True, first_cycle_baseline=True)
    result = evaluate("bitcoin", _quote(), RISING, None, {}, rules, NOW)
    assert result.baseline is True
    assert result.alerts == []
    states = _state_map(result.states)
    assert states[("bitcoin", KIND_EMA_CROSS)].last_sign == 1


def test_previous_snapshot_within_24h_evaluates_normally():
    rules = _rules(percent_change_abs=5.0, first_cycle_baseline=True)
    recent = _prev(NOW - 23 * 3600)
    result = evaluate(
        "bitcoin", _quote(change_pct=10.0), [], recent, {}, rules, NOW
    )
    assert result.baseline is False
    assert _kinds(result) == {KIND_PERCENT_CHANGE}


def test_stale_previous_snapshot_is_baseline():
    rules = _rules(percent_change_abs=5.0, baseline_max_age_hours=24.0)
    stale = _prev(NOW - 25 * 3600)
    assert is_baseline_cycle(stale, rules, NOW) is True
    result = evaluate(
        "bitcoin", _quote(change_pct=10.0), [], stale, {}, rules, NOW
    )
    assert result.baseline is True
    assert result.alerts == []


def test_first_cycle_baseline_can_be_disabled():
    rules = _rules(percent_change_abs=5.0, first_cycle_baseline=False)
    result = evaluate(
        "bitcoin", _quote(change_pct=10.0), [], None, {}, rules, NOW
    )
    assert result.baseline is False
    assert _kinds(result) == {KIND_PERCENT_CHANGE}


def test_cooldown_blocks_updates_active_and_rearms_after_expiry():
    rules = _rules(percent_change_abs=5.0, cooldown_minutes=15)
    base = NOW
    prior = {
        ("bitcoin", KIND_PERCENT_CHANGE): AlertState(
            "bitcoin",
            KIND_PERCENT_CHANGE,
            active=False,
            last_fired_ts=base - 100,
        )
    }

    blocked = evaluate(
        "bitcoin", _quote(change_pct=10.0), [], _prev(base), prior, rules, base
    )
    assert blocked.alerts == []
    states = _state_map(blocked.states)
    assert states[("bitcoin", KIND_PERCENT_CHANGE)].active is True
    assert states[("bitcoin", KIND_PERCENT_CHANGE)].last_fired_ts == base - 100

    # Active stayed True despite the block: the same condition cannot fire later.
    still_true = evaluate(
        "bitcoin",
        _quote(change_pct=10.0),
        [],
        _prev(base + 1000),
        states,
        rules,
        base + 1000,
    )
    assert still_true.alerts == []
    states = _state_map(still_true.states)

    # Re-arm when the condition turns false.
    rearmed = evaluate(
        "bitcoin",
        _quote(change_pct=1.0),
        [],
        _prev(base + 1100),
        states,
        rules,
        base + 1100,
    )
    assert rearmed.alerts == []
    states = _state_map(rearmed.states)
    assert states[("bitcoin", KIND_PERCENT_CHANGE)].active is False

    # Cooldown expired: fires again and updates last_fired_ts.
    fired = evaluate(
        "bitcoin",
        _quote(change_pct=10.0),
        [],
        _prev(base + 1200),
        states,
        rules,
        base + 1200,
    )
    assert _kinds(fired) == {KIND_PERCENT_CHANGE}
    states = _state_map(fired.states)
    assert states[("bitcoin", KIND_PERCENT_CHANGE)].last_fired_ts == base + 1200


def test_cooldown_is_per_asset_and_kind():
    rules = _rules(
        percent_change_abs=5.0,
        rsi_high=70.0,
        cooldown_minutes=15,
    )
    prior = {
        ("bitcoin", KIND_PERCENT_CHANGE): AlertState(
            "bitcoin", KIND_PERCENT_CHANGE, last_fired_ts=NOW - 10
        )
    }
    result = evaluate(
        "bitcoin", _quote(change_pct=10.0), RISING, _prev(NOW), prior, rules, NOW
    )
    assert _kinds(result) == {KIND_RSI_HIGH}


def test_stale_or_missing_quote_is_skipped_without_state():
    rules = _rules(percent_change_abs=5.0)
    prior = {
        ("bitcoin", KIND_PERCENT_CHANGE): AlertState(
            "bitcoin", KIND_PERCENT_CHANGE, active=True, last_fired_ts=NOW - 1000
        )
    }
    stale = evaluate(
        "bitcoin",
        _quote(change_pct=10.0, error="API timeout"),
        [],
        _prev(NOW),
        prior,
        rules,
        NOW,
    )
    assert stale.alerts == []
    assert stale.states == []
    cached = evaluate(
        "bitcoin",
        _quote(change_pct=10.0, cached=True),
        [],
        _prev(NOW),
        prior,
        rules,
        NOW,
    )
    assert cached.alerts == []
    assert cached.states == []
    assert evaluate(
        "bitcoin", None, [], _prev(NOW), prior, rules, NOW
    ).states == []


def test_alert_engine_tracks_prunes_and_replaces_states():
    rules = _rules(percent_change_abs=5.0)
    engine = AlertEngine(
        [
            AlertState("bitcoin", KIND_PERCENT_CHANGE, active=False),
            AlertState("ethereum", KIND_PERCENT_CHANGE, active=False),
        ]
    )
    result = engine.evaluate(
        "bitcoin", _quote(change_pct=10.0), [], _prev(NOW), rules, NOW
    )
    assert len(result.alerts) == 1
    state = engine.get("bitcoin", KIND_PERCENT_CHANGE)
    assert state is not None and state.active is True
    assert state.last_fired_ts == NOW
    assert [s.asset for s in engine.states_for("ethereum")] == ["ethereum"]

    engine.prune({"bitcoin"})
    assert engine.states_for("ethereum") == []
    assert engine.get("bitcoin", KIND_PERCENT_CHANGE) is not None

    engine.replace_states(
        [AlertState("bitcoin", KIND_EMA_CROSS, last_sign=-1)]
    )
    assert engine.get("bitcoin", KIND_PERCENT_CHANGE) is None
    assert engine.get("bitcoin", KIND_EMA_CROSS).last_sign == -1

