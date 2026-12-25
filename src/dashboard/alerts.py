"""Alert engine: edge/event rules and cooldown state (contract C4).

The engine is pure per evaluation: all state lives in `AlertState` rows keyed
by `(asset, kind)`. `evaluate()` has no side effects and returns the alerts
plus the updated states; `AlertEngine` keeps an in-memory state map for the
service and delegates to `evaluate()`.
"""

import math
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional, Sequence

from dashboard.analysis import compute_indicators
from dashboard.i18n import signal_label, t
from dashboard.series import Bar
from dashboard.watchlist import AlertRules, AssetAlertRule, currency_symbol
from dashboard.widgets import format_price

# Rule kinds (also stored in the alerts/alert_state tables)
KIND_PRICE_ABOVE = "price_above"
KIND_PRICE_BELOW = "price_below"
KIND_PERCENT_CHANGE = "percent_change_abs"
KIND_RSI_HIGH = "rsi_high"
KIND_RSI_LOW = "rsi_low"
KIND_SIGNAL_CHANGE = "signal_change"
KIND_EMA_CROSS = "ema_cross"


@dataclass(frozen=True)
class Alert:
    """One fired alert event, persisted in the alerts table."""

    asset: str
    kind: str
    message: str
    ts: int


@dataclass(frozen=True)
class AlertState:
    """Per-(asset, kind) edge/cooldown state, persisted in alert_state."""

    asset: str
    kind: str
    active: bool = False
    last_fired_ts: Optional[int] = None
    last_sign: int = 0


@dataclass(frozen=True)
class AlertEvaluation:
    """Result of evaluating one asset in one cycle."""

    alerts: list[Alert]
    states: list[AlertState]
    baseline: bool = False


def _state_for(
    states: Mapping[tuple[str, str], AlertState], asset: str, kind: str
) -> AlertState:
    existing = states.get((asset, kind))
    return existing if existing is not None else AlertState(asset=asset, kind=kind)


def _snapshot_ts(previous_snapshot: Any) -> Optional[int]:
    if previous_snapshot is None:
        return None
    if isinstance(previous_snapshot, Mapping):
        value = previous_snapshot.get("ts")
    else:
        value = getattr(previous_snapshot, "ts", None)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _snapshot_signal(previous_snapshot: Any) -> Optional[str]:
    if previous_snapshot is None:
        return None
    if isinstance(previous_snapshot, Mapping):
        value = previous_snapshot.get("signal")
    else:
        value = getattr(previous_snapshot, "signal", None)
    return value if isinstance(value, str) else None


def is_baseline_cycle(
    previous_snapshot: Any, rules: AlertRules, now: int
) -> bool:
    """Whether this cycle only establishes a baseline (no alerts fire).

    No previous snapshot triggers the baseline when `first_cycle_baseline` is
    enabled; a previous snapshot older than `baseline_max_age_hours` is always
    a baseline.
    """
    prev_ts = _snapshot_ts(previous_snapshot)
    if previous_snapshot is None or prev_ts is None:
        return bool(rules.first_cycle_baseline)
    return (int(now) - prev_ts) > float(rules.baseline_max_age_hours) * 3600.0


def _cooldown_allows(
    state: AlertState, now: int, cooldown_seconds: int
) -> bool:
    if state.last_fired_ts is None:
        return True
    return int(now) - int(state.last_fired_ts) >= cooldown_seconds


def _asset_rule(asset: str, rules: AlertRules) -> Optional[AssetAlertRule]:
    folded = asset.strip().lower()
    for rule in rules.asset_rules:
        if rule.asset.strip().lower() == folded:
            return rule
    return None


def _fmt_price(value: Optional[float], currency: str) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return format_price(value, currency)


def evaluate(
    asset: str,
    quote: Any,
    bars: Sequence[Bar],
    previous_snapshot: Any,
    state: Optional[Mapping[tuple[str, str], AlertState]],
    rules: AlertRules,
    now: int,
) -> AlertEvaluation:
    """Evaluate every rule for one asset and return alerts + updated states.

    Stale/offline/cached quotes and missing quotes are skipped without
    touching the stored state.
    """
    if (
        quote is None
        or getattr(quote, "error", None) is not None
        or getattr(quote, "cached", False)
    ):
        return AlertEvaluation(alerts=[], states=[], baseline=False)

    now_ts = int(now)
    states = dict(state) if state else {}
    indicators = compute_indicators(bars or [])
    baseline = is_baseline_cycle(previous_snapshot, rules, now_ts)
    cooldown_seconds = int(rules.cooldown_minutes) * 60
    ticker = getattr(quote, "symbol", None) or asset.upper()
    currency = currency_symbol(asset)
    alerts: list[Alert] = []
    updated: list[AlertState] = []

    def _level(kind: str, condition: bool, message: str) -> None:
        current = _state_for(states, asset, kind)
        fires = bool(condition) and not current.active
        new_state = replace(current, active=bool(condition))
        if (
            not baseline
            and fires
            and _cooldown_allows(current, now_ts, cooldown_seconds)
        ):
            alerts.append(
                Alert(asset=asset, kind=kind, message=message, ts=now_ts)
            )
            new_state = replace(new_state, last_fired_ts=now_ts)
        states[(asset, kind)] = new_state
        updated.append(new_state)

    asset_rule = _asset_rule(asset, rules)
    price = getattr(quote, "price", None)
    price_ok = price is not None and math.isfinite(price)
    if asset_rule is not None and asset_rule.price_above is not None:
        threshold = asset_rule.price_above
        condition = price_ok and price > threshold
        _level(
            KIND_PRICE_ABOVE,
            condition,
            t(
                "alert_price_above",
                ticker=ticker,
                price=_fmt_price(price, currency),
                threshold=_fmt_price(threshold, currency),
            ),
        )
    if asset_rule is not None and asset_rule.price_below is not None:
        threshold = asset_rule.price_below
        condition = price_ok and price < threshold
        _level(
            KIND_PRICE_BELOW,
            condition,
            t(
                "alert_price_below",
                ticker=ticker,
                price=_fmt_price(price, currency),
                threshold=_fmt_price(threshold, currency),
            ),
        )

    change_percent = getattr(quote, "change_percent_24h", None)
    change_ok = change_percent is not None and math.isfinite(change_percent)
    if rules.percent_change_abs > 0:
        condition = change_ok and abs(change_percent) >= rules.percent_change_abs
        message = (
            t("alert_percent_24h", ticker=ticker, change=change_percent)
            if change_ok
            else ""
        )
        _level(KIND_PERCENT_CHANGE, condition, message)

    rsi_value = indicators.rsi
    rsi_ok = rsi_value is not None and math.isfinite(rsi_value)
    _level(
        KIND_RSI_HIGH,
        rsi_ok and rsi_value > rules.rsi_high,
        t("alert_rsi_overbought", ticker=ticker, rsi=rsi_value) if rsi_ok else "",
    )
    _level(
        KIND_RSI_LOW,
        rsi_ok and rsi_value < rules.rsi_low,
        t("alert_rsi_oversold", ticker=ticker, rsi=rsi_value) if rsi_ok else "",
    )

    signal = indicators.signal
    current_signal = signal.label if signal is not None else None
    if rules.signal_change:
        current_state = _state_for(states, asset, KIND_SIGNAL_CHANGE)
        new_state = replace(current_state, active=False)
        previous_signal = _snapshot_signal(previous_snapshot)
        if (
            not baseline
            and previous_signal is not None
            and current_signal is not None
            and previous_signal != current_signal
            and _cooldown_allows(current_state, now_ts, cooldown_seconds)
        ):
            alerts.append(
                Alert(
                    asset=asset,
                    kind=KIND_SIGNAL_CHANGE,
                    message=t(
                        "alert_signal_changed",
                        ticker=ticker,
                        signal=signal_label(current_signal),
                    ),
                    ts=now_ts,
                )
            )
            new_state = replace(new_state, last_fired_ts=now_ts)
        states[(asset, KIND_SIGNAL_CHANGE)] = new_state
        updated.append(new_state)

    if rules.ema_cross:
        current_state = _state_for(states, asset, KIND_EMA_CROSS)
        gap = indicators.ema_gap
        sign = 0
        if gap is not None and math.isfinite(gap):
            sign = (gap > 0) - (gap < 0)
        new_state = replace(current_state, active=False)
        if (
            not baseline
            and sign != 0
            and current_state.last_sign != 0
            and sign != current_state.last_sign
            and _cooldown_allows(current_state, now_ts, cooldown_seconds)
        ):
            direction = t(
                "ema_direction_above" if sign > 0 else "ema_direction_below"
            )
            alerts.append(
                Alert(
                    asset=asset,
                    kind=KIND_EMA_CROSS,
                    message=t(
                        "alert_ema_cross",
                        ticker=ticker,
                        direction=direction,
                    ),
                    ts=now_ts,
                )
            )
            new_state = replace(new_state, last_fired_ts=now_ts)
        if sign != 0:
            new_state = replace(new_state, last_sign=sign)
        states[(asset, KIND_EMA_CROSS)] = new_state
        updated.append(new_state)

    return AlertEvaluation(alerts=alerts, states=updated, baseline=baseline)


class AlertEngine:
    """Stateful wrapper around `evaluate`, keyed by (asset, kind)."""

    def __init__(self, states: Sequence[AlertState] = ()) -> None:
        self._states: dict[tuple[str, str], AlertState] = {}
        self.replace_states(states)

    def replace_states(self, states: Sequence[AlertState]) -> None:
        self._states = {
            (state.asset, state.kind): state for state in states
        }

    def get(self, asset: str, kind: str) -> Optional[AlertState]:
        return self._states.get((asset, kind))

    def states_for(self, asset: str) -> list[AlertState]:
        return [
            state
            for (key, _), state in sorted(self._states.items())
            if key == asset
        ]

    def prune(self, active_assets: set[str] | frozenset[str]) -> None:
        self._states = {
            key: state
            for key, state in self._states.items()
            if key[0] in active_assets
        }

    def evaluate(
        self,
        asset: str,
        quote: Any,
        bars: Sequence[Bar],
        previous_snapshot: Any,
        rules: AlertRules,
        now: int,
    ) -> AlertEvaluation:
        result = evaluate(
            asset,
            quote,
            bars,
            previous_snapshot,
            self._states,
            rules,
            now,
        )
        for state in result.states:
            self._states[(state.asset, state.kind)] = state
        return result
