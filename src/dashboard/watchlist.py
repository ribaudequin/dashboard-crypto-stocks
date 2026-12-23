"""TOML watchlist loading, validation and display metadata."""

import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from dashboard.config import (
    ASSET_NAMES,
    ASSET_TICKERS,
    COINGECKO_CRYPTO_IDS,
    YAHOO_STOCK_SYMBOLS,
    default_watchlist_path,
)

logger = logging.getLogger(__name__)

MAX_TICKER_LENGTH = 10
MAX_NAME_LENGTH = 30
_TICKER_RE = re.compile(r"^[A-Za-z0-9.^=-]{1,10}$")
_TOP_LEVEL_FIELDS = {"crypto", "stock", "alerts"}
_CRYPTO_FIELDS = {"id", "symbol", "name"}
_STOCK_FIELDS = {"symbol", "name"}
_ALERT_GLOBAL_FIELDS = {
    "cooldown_minutes",
    "percent_change_abs",
    "rsi_high",
    "rsi_low",
    "signal_change",
    "ema_cross",
    "first_cycle_baseline",
    "baseline_max_age_hours",
}
_ALERT_FIELDS = _ALERT_GLOBAL_FIELDS | {"asset"}
_ALERT_ASSET_FIELDS = {"asset", "price_above", "price_below"}


class WatchlistError(ValueError):
    """User-readable watchlist validation error."""


@dataclass(frozen=True)
class AssetSpec:
    """One tracked asset with its normalized key and display metadata."""

    key: str          # crypto id lowercase or stock symbol uppercase
    kind: str         # "crypto" | "stock"
    ticker: str       # display ticker, max 10 characters
    name: str         # display name, max 30 characters


@dataclass(frozen=True)
class AssetAlertRule:
    """Optional per-asset price thresholds from [[alerts.asset]]."""

    asset: str
    price_above: Optional[float] = None
    price_below: Optional[float] = None


@dataclass(frozen=True)
class AlertRules:
    """Parsed [alerts] configuration; consumed by the Phase 5 alert engine."""

    cooldown_minutes: int = 15
    percent_change_abs: float = 5.0
    rsi_high: float = 70.0
    rsi_low: float = 30.0
    signal_change: bool = True
    ema_cross: bool = True
    first_cycle_baseline: bool = True
    baseline_max_age_hours: float = 24.0
    asset_rules: tuple[AssetAlertRule, ...] = ()


@dataclass(frozen=True)
class Watchlist:
    """Active watchlist; source is "defaults" or "file"."""

    crypto: tuple[AssetSpec, ...]
    stocks: tuple[AssetSpec, ...]
    alerts: AlertRules = field(default_factory=AlertRules)
    source: str = "defaults"
    error: Optional[str] = None

    def all_specs(self) -> tuple[AssetSpec, ...]:
        return self.crypto + self.stocks


def _default_spec(kind: str, key: str) -> AssetSpec:
    lookup = key.lower()
    if kind == "crypto":
        ticker = ASSET_TICKERS.get(lookup, key.upper())[:MAX_TICKER_LENGTH]
        name = ASSET_NAMES.get(lookup, ticker)
    else:
        ticker = key[:MAX_TICKER_LENGTH]
        name = ASSET_NAMES.get(lookup, key)
    return AssetSpec(key=key, kind=kind, ticker=ticker, name=name)


def default_watchlist() -> Watchlist:
    """Built-in fallback: 4 crypto and 9 stocks with built-in display names."""
    crypto = tuple(_default_spec("crypto", key.lower()) for key in COINGECKO_CRYPTO_IDS)
    stocks = tuple(_default_spec("stock", key.upper()) for key in YAHOO_STOCK_SYMBOLS)
    return Watchlist(crypto=crypto, stocks=stocks, alerts=AlertRules(), source="defaults")


def _defaults_with_error(message: str) -> Watchlist:
    base = default_watchlist()
    return Watchlist(
        crypto=base.crypto,
        stocks=base.stocks,
        alerts=base.alerts,
        source="defaults",
        error=message,
    )


def _validate_key(value: Any, label: str, *, upper: bool) -> str:
    if not isinstance(value, str):
        raise WatchlistError(f"{label} must be a string")
    text = value.strip()
    if not text:
        raise WatchlistError(f"{label} is required and cannot be empty")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise WatchlistError(f"{label} contains invalid whitespace or control characters")
    return text.upper() if upper else text.lower()


def _validate_ticker(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise WatchlistError(f"{label} must be a string")
    text = value.strip()
    if not _TICKER_RE.fullmatch(text):
        raise WatchlistError(
            f"{label} must match {_TICKER_RE.pattern} (max {MAX_TICKER_LENGTH} characters)"
        )
    return text


def _validate_name(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise WatchlistError(f"{label} must be a string")
    text = value.strip()
    if not text:
        raise WatchlistError(f"{label} cannot be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise WatchlistError(f"{label} cannot contain control characters or newlines")
    if len(text) > MAX_NAME_LENGTH:
        raise WatchlistError(f"{label} cannot exceed {MAX_NAME_LENGTH} characters")
    return text


def _validate_number(
    value: Any,
    label: str,
    *,
    minimum: Optional[float] = None,
    maximum: Optional[float] = None,
    positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WatchlistError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise WatchlistError(f"{label} must be finite")
    if positive and number <= 0:
        raise WatchlistError(f"{label} must be greater than zero")
    if minimum is not None and number < minimum:
        raise WatchlistError(f"{label} must be at least {minimum:g}")
    if maximum is not None and number > maximum:
        raise WatchlistError(f"{label} must be at most {maximum:g}")
    return number


def _validate_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise WatchlistError(f"{label} must be true or false")
    return value


def _check_fields(entry: dict, allowed: set[str], label: str) -> None:
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise WatchlistError(f"{label} has unknown field(s): {', '.join(unknown)}")


def _parse_asset_section(
    data: dict, table: str, *, kind: str, seen: set[str]
) -> tuple[AssetSpec, ...]:
    raw_assets = data.get(table, [])
    if not isinstance(raw_assets, list):
        raise WatchlistError(f"{table} must be an array of tables")
    specs: list[AssetSpec] = []
    for index, entry in enumerate(raw_assets):
        label = f"[[{table}]] #{index + 1}"
        if not isinstance(entry, dict):
            raise WatchlistError(f"{label} must be a table")
        _check_fields(entry, _CRYPTO_FIELDS if kind == "crypto" else _STOCK_FIELDS, label)
        required = "id" if kind == "crypto" else "symbol"
        if required not in entry:
            raise WatchlistError(f"{label}.{required} is required")
        key = _validate_key(entry[required], f"{label}.{required}", upper=(kind == "stock"))
        folded = key.lower()
        if folded in seen:
            raise WatchlistError(f"duplicate asset key (case-insensitive): {key}")
        seen.add(folded)

        lookup = key.lower()
        if kind == "crypto":
            if "symbol" in entry:
                ticker = _validate_ticker(entry["symbol"], f"{label}.symbol")
            else:
                ticker = ASSET_TICKERS.get(lookup, key.upper())[:MAX_TICKER_LENGTH]
            default_name = ticker
        else:
            ticker = key[:MAX_TICKER_LENGTH]
            default_name = key

        if "name" in entry:
            name = _validate_name(entry["name"], f"{label}.name")
        else:
            name = ASSET_NAMES.get(lookup, default_name)
        specs.append(AssetSpec(key=key, kind=kind, ticker=ticker, name=name))
    return tuple(specs)


def _parse_alerts(data: dict, all_specs: tuple[AssetSpec, ...]) -> AlertRules:
    if "alerts" not in data:
        return AlertRules()
    raw = data["alerts"]
    if not isinstance(raw, dict):
        raise WatchlistError("alerts must be a table")
    _check_fields(raw, _ALERT_FIELDS, "alerts")

    cooldown_raw = raw.get("cooldown_minutes", 15)
    cooldown = _validate_number(cooldown_raw, "alerts.cooldown_minutes", positive=True)
    if not cooldown.is_integer():
        raise WatchlistError("alerts.cooldown_minutes must be a whole number")
    percent_change_abs = _validate_number(
        raw.get("percent_change_abs", 5.0), "alerts.percent_change_abs", minimum=0.0
    )
    rsi_high = _validate_number(
        raw.get("rsi_high", 70), "alerts.rsi_high", minimum=0.0, maximum=100.0
    )
    rsi_low = _validate_number(
        raw.get("rsi_low", 30), "alerts.rsi_low", minimum=0.0, maximum=100.0
    )
    if rsi_high <= rsi_low:
        raise WatchlistError("alerts.rsi_high must be greater than alerts.rsi_low")
    baseline_age = _validate_number(
        raw.get("baseline_max_age_hours", 24),
        "alerts.baseline_max_age_hours",
        positive=True,
    )

    raw_rules = raw.get("asset", [])
    if not isinstance(raw_rules, list):
        raise WatchlistError("alerts.asset must be an array of tables")
    by_key = {spec.key.lower(): spec.key for spec in all_specs}
    seen_rules: set[str] = set()
    rules: list[AssetAlertRule] = []
    for index, entry in enumerate(raw_rules):
        label = f"[[alerts.asset]] #{index + 1}"
        if not isinstance(entry, dict):
            raise WatchlistError(f"{label} must be a table")
        _check_fields(entry, _ALERT_ASSET_FIELDS, label)
        if "asset" not in entry:
            raise WatchlistError(f"{label}.asset is required")
        asset_raw = entry["asset"]
        if not isinstance(asset_raw, str) or not asset_raw.strip():
            raise WatchlistError(f"{label}.asset must be a non-empty string")
        canonical = by_key.get(asset_raw.strip().lower())
        if canonical is None:
            raise WatchlistError(f"{label}.asset does not match any watchlist asset: {asset_raw}")
        if canonical.lower() in seen_rules:
            raise WatchlistError(f"duplicate alerts.asset rule for {canonical}")
        seen_rules.add(canonical.lower())

        above = (
            _validate_number(entry["price_above"], f"{label}.price_above", positive=True)
            if "price_above" in entry
            else None
        )
        below = (
            _validate_number(entry["price_below"], f"{label}.price_below", positive=True)
            if "price_below" in entry
            else None
        )
        if above is not None and below is not None and below >= above:
            raise WatchlistError(f"{label}.price_below must be less than price_above")
        rules.append(AssetAlertRule(asset=canonical, price_above=above, price_below=below))

    return AlertRules(
        cooldown_minutes=int(cooldown),
        percent_change_abs=percent_change_abs,
        rsi_high=rsi_high,
        rsi_low=rsi_low,
        signal_change=_validate_bool(raw.get("signal_change", True), "alerts.signal_change"),
        ema_cross=_validate_bool(raw.get("ema_cross", True), "alerts.ema_cross"),
        first_cycle_baseline=_validate_bool(
            raw.get("first_cycle_baseline", True), "alerts.first_cycle_baseline"
        ),
        baseline_max_age_hours=baseline_age,
        asset_rules=tuple(rules),
    )


def _parse_watchlist(data: dict) -> Watchlist:
    """Validate and normalise parsed TOML data; raise WatchlistError on failure."""
    _check_fields(data, _TOP_LEVEL_FIELDS, "watchlist")

    seen: set[str] = set()
    crypto = _parse_asset_section(data, "crypto", kind="crypto", seen=seen)
    stocks = _parse_asset_section(data, "stock", kind="stock", seen=seen)
    if not crypto and not stocks:
        raise WatchlistError("watchlist must contain at least one crypto or stock asset")
    alerts = _parse_alerts(data, crypto + stocks)
    return Watchlist(crypto=crypto, stocks=stocks, alerts=alerts, source="file")


def load_watchlist(path: Optional[Path] = None) -> Watchlist:
    """Load a TOML watchlist, falling back to defaults and reporting errors.

    A missing file is valid and returns built-in defaults with no error.
    Invalid TOML/schema logs one error and returns defaults with `error` set.
    The file is never created or modified here.
    """
    config_path = Path(path) if path is not None else default_watchlist_path()
    if not config_path.exists():
        return default_watchlist()

    try:
        content = config_path.read_text(encoding="utf-8")
        data = tomllib.loads(content)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        message = f"cannot read watchlist {config_path}: {exc}"
        logger.error(message)
        return _defaults_with_error(message)

    try:
        return _parse_watchlist(data)
    except WatchlistError as exc:
        message = f"invalid watchlist {config_path}: {exc}"
        logger.error(message)
        return _defaults_with_error(message)
