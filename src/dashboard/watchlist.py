"""TOML watchlist loading, validation and display metadata."""

import json
import logging
import math
import os
import re
import tempfile
from dataclasses import dataclass, field, replace
from enum import Enum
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
    YAHOO_PSI20_SYMBOLS,
    YAHOO_STOCK_SYMBOLS,
    default_watchlist_path,
)
from dashboard.i18n import t

logger = logging.getLogger(__name__)

MAX_TICKER_LENGTH = 10
MAX_NAME_LENGTH = 30
_TICKER_RE = re.compile(r"^[A-Za-z0-9.^=-]{1,10}$")
_TOP_LEVEL_FIELDS = {"crypto", "stock", "psi20", "alerts"}
_CRYPTO_FIELDS = {"id", "symbol", "name"}
_STOCK_FIELDS = {"symbol", "name"}
_ALERT_THRESHOLD_FIELDS = (
    "cooldown_minutes",
    "percent_change_abs",
    "rsi_high",
    "rsi_low",
    "signal_change",
    "ema_cross",
)
_ALERT_PROFILE_FIELDS = set(_ALERT_THRESHOLD_FIELDS)
_ALERT_GLOBAL_FIELDS = _ALERT_PROFILE_FIELDS | {
    "first_cycle_baseline",
    "baseline_max_age_hours",
    "market_open",
    "market_close",
    "early_close",
}
_ALERT_FIELDS = _ALERT_GLOBAL_FIELDS | {"asset", "crypto", "stock"}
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
class AlertProfile:
    """Resolved threshold set used for one asset kind."""

    cooldown_minutes: int
    percent_change_abs: float
    rsi_high: float
    rsi_low: float
    signal_change: bool
    ema_cross: bool


CRYPTO_DEFAULT_PROFILE = AlertProfile(
    cooldown_minutes=120,
    percent_change_abs=10.0,
    rsi_high=80.0,
    rsi_low=20.0,
    signal_change=False,
    ema_cross=False,
)
STOCK_DEFAULT_PROFILE = AlertProfile(
    cooldown_minutes=30,
    percent_change_abs=5.0,
    rsi_high=70.0,
    rsi_low=30.0,
    signal_change=False,
    ema_cross=False,
)


@dataclass(frozen=True)
class AlertRules:
    """Parsed [alerts] configuration; consumed by the Phase 5 alert engine.

    The scalar threshold fields are the shared [alerts] values. `crypto` and
    `stock` hold the resolved profile for each asset kind; `for_kind()` returns
    a copy with the scalar fields replaced by that kind's profile.
    """

    cooldown_minutes: int = 60
    percent_change_abs: float = 8.0
    rsi_high: float = 75.0
    rsi_low: float = 25.0
    signal_change: bool = False
    ema_cross: bool = False
    crypto: AlertProfile = field(default_factory=lambda: CRYPTO_DEFAULT_PROFILE)
    stock: AlertProfile = field(default_factory=lambda: STOCK_DEFAULT_PROFILE)
    first_cycle_baseline: bool = True
    baseline_max_age_hours: float = 24.0
    asset_rules: tuple[AssetAlertRule, ...] = ()
    market_open: bool = False
    market_close: bool = False
    early_close: bool = False

    def for_kind(self, kind: str) -> "AlertRules":
        profile = self.crypto if kind == "crypto" else self.stock
        return replace(
            self,
            cooldown_minutes=profile.cooldown_minutes,
            percent_change_abs=profile.percent_change_abs,
            rsi_high=profile.rsi_high,
            rsi_low=profile.rsi_low,
            signal_change=profile.signal_change,
            ema_cross=profile.ema_cross,
        )


@dataclass(frozen=True)
class Watchlist:
    """Active watchlist; source is "defaults" or "file"."""

    crypto: tuple[AssetSpec, ...]
    stocks: tuple[AssetSpec, ...]
    alerts: AlertRules = field(default_factory=AlertRules)
    source: str = "defaults"
    error: Optional[str] = None
    psi20: tuple[AssetSpec, ...] = ()

    def all_specs(self) -> tuple[AssetSpec, ...]:
        return self.crypto + self.stocks + self.psi20


class LoadStatus(str, Enum):
    """How the active watchlist was obtained from disk."""

    OK = "ok"
    ABSENT = "absent"
    INVALID = "invalid"


def load_status(watchlist: Watchlist) -> LoadStatus:
    """Classify a loaded watchlist; INVALID forbids any save over the file."""
    if watchlist.error is not None:
        return LoadStatus.INVALID
    if watchlist.source == "file":
        return LoadStatus.OK
    return LoadStatus.ABSENT


def currency_symbol(key: str) -> str:
    """Display currency: euros for Lisbon (.LS) symbols, dollars otherwise."""
    return "€" if key.strip().upper().endswith(".LS") else "$"


def _default_spec(kind: str, key: str) -> AssetSpec:
    lookup = key.lower()
    ticker = ASSET_TICKERS.get(lookup, key.upper())[:MAX_TICKER_LENGTH]
    fallback_name = ticker if kind == "crypto" else key
    name = ASSET_NAMES.get(lookup, fallback_name)
    return AssetSpec(key=key, kind=kind, ticker=ticker, name=name)


def default_watchlist() -> Watchlist:
    """Built-in fallback: 4 crypto, 9 US stocks and 5 PSI-20 stocks."""
    crypto = tuple(_default_spec("crypto", key.lower()) for key in COINGECKO_CRYPTO_IDS)
    stocks = tuple(_default_spec("stock", key.upper()) for key in YAHOO_STOCK_SYMBOLS)
    psi20 = tuple(_default_spec("stock", key.upper()) for key in YAHOO_PSI20_SYMBOLS)
    return Watchlist(
        crypto=crypto,
        stocks=stocks,
        psi20=psi20,
        alerts=AlertRules(),
        source="defaults",
    )


def _defaults_with_error(message: str) -> Watchlist:
    base = default_watchlist()
    return Watchlist(
        crypto=base.crypto,
        stocks=base.stocks,
        psi20=base.psi20,
        alerts=base.alerts,
        source="defaults",
        error=message,
    )


def _validate_key(value: Any, label: str, *, upper: bool) -> str:
    if not isinstance(value, str):
        raise WatchlistError(t("wl_must_be_string", label=label))
    text = value.strip()
    if not text:
        raise WatchlistError(t("wl_required_non_empty", label=label))
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise WatchlistError(t("wl_invalid_whitespace", label=label))
    return text.upper() if upper else text.lower()


def _validate_ticker(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise WatchlistError(t("wl_must_be_string", label=label))
    text = value.strip()
    if not _TICKER_RE.fullmatch(text):
        raise WatchlistError(
            t(
                "wl_ticker_format",
                label=label,
                pattern=_TICKER_RE.pattern,
                max=MAX_TICKER_LENGTH,
            )
        )
    return text


def _validate_name(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise WatchlistError(t("wl_must_be_string", label=label))
    text = value.strip()
    if not text:
        raise WatchlistError(t("wl_cannot_be_empty", label=label))
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise WatchlistError(t("wl_no_control_chars", label=label))
    if len(text) > MAX_NAME_LENGTH:
        raise WatchlistError(
            t("wl_max_chars", label=label, max=MAX_NAME_LENGTH)
        )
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
        raise WatchlistError(t("wl_must_be_number", label=label))
    number = float(value)
    if not math.isfinite(number):
        raise WatchlistError(t("wl_must_be_finite", label=label))
    if positive and number <= 0:
        raise WatchlistError(t("wl_positive", label=label))
    if minimum is not None and number < minimum:
        raise WatchlistError(t("wl_min", label=label, minimum=minimum))
    if maximum is not None and number > maximum:
        raise WatchlistError(t("wl_max", label=label, maximum=maximum))
    return number


def _validate_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise WatchlistError(t("wl_bool", label=label))
    return value


def _check_fields(entry: dict, allowed: set[str], label: str) -> None:
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise WatchlistError(
            t("wl_unknown_fields", label=label, fields=", ".join(unknown))
        )


def _parse_asset_section(
    data: dict, table: str, *, kind: str, seen: set[str]
) -> tuple[AssetSpec, ...]:
    raw_assets = data.get(table, [])
    if not isinstance(raw_assets, list):
        raise WatchlistError(t("wl_array_of_tables", table=table))
    specs: list[AssetSpec] = []
    for index, entry in enumerate(raw_assets):
        label = f"[[{table}]] #{index + 1}"
        if not isinstance(entry, dict):
            raise WatchlistError(t("wl_must_be_table", label=label))
        _check_fields(entry, _CRYPTO_FIELDS if kind == "crypto" else _STOCK_FIELDS, label)
        required = "id" if kind == "crypto" else "symbol"
        if required not in entry:
            raise WatchlistError(t("wl_required", label=label, required=required))
        key = _validate_key(entry[required], f"{label}.{required}", upper=(kind == "stock"))
        folded = key.lower()
        if folded in seen:
            raise WatchlistError(t("wl_duplicate_asset", key=key))
        seen.add(folded)

        lookup = key.lower()
        if kind == "crypto":
            if "symbol" in entry:
                ticker = _validate_ticker(entry["symbol"], f"{label}.symbol")
            else:
                ticker = ASSET_TICKERS.get(lookup, key.upper())[:MAX_TICKER_LENGTH]
            default_name = ticker
        else:
            ticker = ASSET_TICKERS.get(lookup, key.upper())[:MAX_TICKER_LENGTH]
            default_name = ticker

        if "name" in entry:
            name = _validate_name(entry["name"], f"{label}.name")
        else:
            name = ASSET_NAMES.get(lookup, default_name)
        specs.append(AssetSpec(key=key, kind=kind, ticker=ticker, name=name))
    return tuple(specs)


def _parse_alert_profile_overrides(raw: dict, label: str) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if "cooldown_minutes" in raw:
        cooldown = _validate_number(
            raw["cooldown_minutes"], f"{label}.cooldown_minutes", positive=True
        )
        if not cooldown.is_integer():
            raise WatchlistError(t("wl_cooldown_integer", label=label))
        values["cooldown_minutes"] = int(cooldown)
    if "percent_change_abs" in raw:
        values["percent_change_abs"] = _validate_number(
            raw["percent_change_abs"], f"{label}.percent_change_abs", minimum=0.0
        )
    if "rsi_high" in raw:
        values["rsi_high"] = _validate_number(
            raw["rsi_high"], f"{label}.rsi_high", minimum=0.0, maximum=100.0
        )
    if "rsi_low" in raw:
        values["rsi_low"] = _validate_number(
            raw["rsi_low"], f"{label}.rsi_low", minimum=0.0, maximum=100.0
        )
    if "signal_change" in raw:
        values["signal_change"] = _validate_bool(
            raw["signal_change"], f"{label}.signal_change"
        )
    if "ema_cross" in raw:
        values["ema_cross"] = _validate_bool(
            raw["ema_cross"], f"{label}.ema_cross"
        )
    return values


def _parse_alerts(data: dict, all_specs: tuple[AssetSpec, ...]) -> AlertRules:
    if "alerts" not in data:
        return AlertRules()
    raw = data["alerts"]
    if not isinstance(raw, dict):
        raise WatchlistError(t("wl_alerts_table"))
    _check_fields(raw, _ALERT_FIELDS, "alerts")
    defaults = AlertRules()
    shared_overrides = _parse_alert_profile_overrides(raw, "alerts")
    shared = {
        key: shared_overrides.get(key, getattr(defaults, key))
        for key in _ALERT_THRESHOLD_FIELDS
    }
    if (
        "rsi_high" in shared_overrides
        and "rsi_low" in shared_overrides
        and shared_overrides["rsi_high"] <= shared_overrides["rsi_low"]
    ):
        raise WatchlistError(t("wl_rsi_order", label="alerts"))

    profiles: dict[str, AlertProfile] = {}
    for kind, builtin in (
        ("crypto", CRYPTO_DEFAULT_PROFILE),
        ("stock", STOCK_DEFAULT_PROFILE),
    ):
        label = f"alerts.{kind}"
        raw_kind = raw.get(kind, {})
        if not isinstance(raw_kind, dict):
            raise WatchlistError(t("wl_must_be_table", label=label))
        _check_fields(raw_kind, _ALERT_PROFILE_FIELDS, label)
        kind_overrides = _parse_alert_profile_overrides(raw_kind, label)
        profile = replace(
            replace(builtin, **shared_overrides),
            **kind_overrides,
        )
        if profile.rsi_high <= profile.rsi_low:
            raise WatchlistError(t("wl_rsi_order", label=label))
        profiles[kind] = profile

    baseline_age = _validate_number(
        raw.get("baseline_max_age_hours", defaults.baseline_max_age_hours),
        "alerts.baseline_max_age_hours",
        positive=True,
    )

    raw_rules = raw.get("asset", [])
    if not isinstance(raw_rules, list):
        raise WatchlistError(t("wl_alerts_asset_array"))
    by_key = {spec.key.lower(): spec.key for spec in all_specs}
    seen_rules: set[str] = set()
    rules: list[AssetAlertRule] = []
    for index, entry in enumerate(raw_rules):
        label = f"[[alerts.asset]] #{index + 1}"
        if not isinstance(entry, dict):
            raise WatchlistError(t("wl_must_be_table", label=label))
        _check_fields(entry, _ALERT_ASSET_FIELDS, label)
        if "asset" not in entry:
            raise WatchlistError(
                t("wl_required", label=label, required="asset")
            )
        asset_raw = entry["asset"]
        if not isinstance(asset_raw, str) or not asset_raw.strip():
            raise WatchlistError(t("wl_asset_non_empty", label=label))
        canonical = by_key.get(asset_raw.strip().lower())
        if canonical is None:
            raise WatchlistError(
                t("wl_unknown_alert_asset", label=label, asset=asset_raw)
            )
        if canonical.lower() in seen_rules:
            raise WatchlistError(
                t("wl_duplicate_alert_rule", asset=canonical)
            )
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
            raise WatchlistError(t("wl_price_order", label=label))
        rules.append(AssetAlertRule(asset=canonical, price_above=above, price_below=below))

    return AlertRules(
        cooldown_minutes=shared["cooldown_minutes"],
        percent_change_abs=shared["percent_change_abs"],
        rsi_high=shared["rsi_high"],
        rsi_low=shared["rsi_low"],
        signal_change=shared["signal_change"],
        ema_cross=shared["ema_cross"],
        crypto=profiles["crypto"],
        stock=profiles["stock"],
        first_cycle_baseline=_validate_bool(
            raw.get("first_cycle_baseline", defaults.first_cycle_baseline),
            "alerts.first_cycle_baseline",
        ),
        baseline_max_age_hours=baseline_age,
        asset_rules=tuple(rules),
        market_open=_validate_bool(
            raw.get("market_open", False), "alerts.market_open"
        ),
        market_close=_validate_bool(
            raw.get("market_close", False), "alerts.market_close"
        ),
        early_close=_validate_bool(
            raw.get("early_close", False), "alerts.early_close"
        ),
    )


def _parse_watchlist(data: dict) -> Watchlist:
    """Validate and normalise parsed TOML data; raise WatchlistError on failure."""
    _check_fields(data, _TOP_LEVEL_FIELDS, "watchlist")

    seen: set[str] = set()
    crypto = _parse_asset_section(data, "crypto", kind="crypto", seen=seen)
    stocks = _parse_asset_section(data, "stock", kind="stock", seen=seen)
    psi20 = _parse_asset_section(data, "psi20", kind="stock", seen=seen)
    if not crypto and not stocks and not psi20:
        raise WatchlistError(t("wl_empty"))
    alerts = _parse_alerts(data, crypto + stocks + psi20)
    return Watchlist(
        crypto=crypto,
        stocks=stocks,
        psi20=psi20,
        alerts=alerts,
        source="file",
    )


def _toml_string(value: str) -> str:
    """Quote a TOML basic string, escaping quotes, backslashes and controls."""
    return json.dumps(value, ensure_ascii=False)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise WatchlistError(t("wl_must_be_finite", label="value"))
        return repr(value)
    return _toml_string(str(value))


def serialize_watchlist(watchlist: Watchlist) -> str:
    """Serialize a watchlist to TOML, including sections and alert settings."""
    lines: list[str] = []
    for spec in watchlist.crypto:
        lines.extend(
            [
                "[[crypto]]",
                f"id = {_toml_string(spec.key)}",
                f"symbol = {_toml_string(spec.ticker)}",
                f"name = {_toml_string(spec.name)}",
                "",
            ]
        )
    for section, specs in (
        ("stock", watchlist.stocks),
        ("psi20", watchlist.psi20),
    ):
        for spec in specs:
            lines.extend(
                [
                    f"[[{section}]]",
                    f"symbol = {_toml_string(spec.key)}",
                    f"name = {_toml_string(spec.name)}",
                    "",
                ]
            )
    alerts = watchlist.alerts
    defaults = AlertRules()
    lines.append("[alerts]")
    for key in _ALERT_THRESHOLD_FIELDS:
        value = getattr(alerts, key)
        if value != getattr(defaults, key):
            lines.append(f"{key} = {_toml_value(value)}")
    for key in ("first_cycle_baseline", "baseline_max_age_hours"):
        lines.append(f"{key} = {_toml_value(getattr(alerts, key))}")
    for key in ("market_open", "market_close", "early_close"):
        if getattr(alerts, key):
            lines.append(f"{key} = true")
    for section in ("crypto", "stock"):
        lines.extend(["", f"[alerts.{section}]"])
        profile = getattr(alerts, section)
        for key in _ALERT_THRESHOLD_FIELDS:
            lines.append(f"{key} = {_toml_value(getattr(profile, key))}")
    for rule in alerts.asset_rules:
        lines.extend(["", "[[alerts.asset]]", f"asset = {_toml_string(rule.asset)}"])
        if rule.price_above is not None:
            lines.append(f"price_above = {_toml_value(rule.price_above)}")
        if rule.price_below is not None:
            lines.append(f"price_below = {_toml_value(rule.price_below)}")
    lines.append("")
    return "\n".join(lines)


def _same_watchlist_model(left: Watchlist, right: Watchlist) -> bool:
    """Compare the persisted model, ignoring source and error metadata."""
    return (
        left.crypto == right.crypto
        and left.stocks == right.stocks
        and left.psi20 == right.psi20
        and left.alerts == right.alerts
    )


def _parse_file_text(text: str, error_key: str) -> Watchlist:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise WatchlistError(t(error_key, error=exc)) from exc
    try:
        return _parse_watchlist(data)
    except WatchlistError as exc:
        raise WatchlistError(t(error_key, error=exc)) from exc


def save_watchlist(
    watchlist: Watchlist, path: Optional[Path] = None
) -> Watchlist:
    """Validate, back up the previous file and atomically replace the TOML file.

    Refuses to write over an invalid existing file or a watchlist loaded with
    an error. The serialized content is parsed back and compared to the
    candidate model before `os.replace`. If the target exists, its previous
    contents are copied to `<name>.bak` before replacing it; a no-op save
    leaves both files untouched.
    """
    config_path = Path(path) if path is not None else default_watchlist_path()
    if watchlist.error is not None:
        raise WatchlistError(
            t("wl_invalid_file_refused", error=watchlist.error)
        )
    if config_path.exists():
        try:
            existing_text = config_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise WatchlistError(
                t("wl_invalid_file_refused", error=exc)
            ) from exc
        _parse_file_text(existing_text, "wl_invalid_file_refused")

    content = serialize_watchlist(watchlist)
    parsed = _parse_watchlist(tomllib.loads(content))
    if not _same_watchlist_model(watchlist, parsed):
        raise WatchlistError(t("wl_roundtrip_mismatch"))

    if config_path.exists() and config_path.read_bytes() == content.encode("utf-8"):
        return parsed

    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=config_path.parent,
            prefix=f".{config_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if config_path.exists():
            backup = config_path.with_name(config_path.name + ".bak")
            backup.write_bytes(config_path.read_bytes())
        os.replace(tmp_path, config_path)
        tmp_path = None
        return parsed
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _editor_field(value: Any, label: str, validator) -> Optional[str]:
    """Validate an optional editor field; empty values fall back to defaults."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise WatchlistError(t("wl_must_be_string", label=label))
    text = value.strip()
    return validator(text, label) if text else None


def _editor_spec(kind: str, key: Any, ticker: Any, name: Any) -> AssetSpec:
    """Build a validated AssetSpec using the same rules as TOML entries."""
    if kind not in ("crypto", "stock", "psi20"):
        raise WatchlistError(t("wl_invalid_kind", kind=kind))
    if kind == "crypto":
        normalized = _validate_key(key, "asset.id", upper=False)
    else:
        normalized = _validate_key(key, "asset.symbol", upper=True)
    default_ticker = ASSET_TICKERS.get(normalized.lower(), normalized.upper())[
        :MAX_TICKER_LENGTH
    ]
    validated_ticker = _editor_field(ticker, "asset.symbol", _validate_ticker)
    ticker_value = (
        validated_ticker if kind == "crypto" and validated_ticker else default_ticker
    )
    validated_name = _editor_field(name, "asset.name", _validate_name)
    default_name = ticker_value if kind == "crypto" else default_ticker
    return AssetSpec(
        key=normalized,
        kind="crypto" if kind == "crypto" else "stock",
        ticker=ticker_value,
        name=validated_name or ASSET_NAMES.get(normalized.lower(), default_name),
    )


def _find_section(watchlist: Watchlist, key: str) -> tuple[Optional[str], int, AssetSpec]:
    lowered = key.lower()
    for section in ("crypto", "stocks", "psi20"):
        for index, spec in enumerate(getattr(watchlist, section)):
            if spec.key.lower() == lowered:
                return section, index, spec
    raise WatchlistError(t("wl_asset_missing", key=key))


def _ensure_unique(
    watchlist: Watchlist, key: str, *, ignore_key: Optional[str] = None
) -> None:
    lowered = key.lower()
    ignored = ignore_key.lower() if ignore_key is not None else None
    for spec in watchlist.all_specs():
        if ignored is not None and spec.key.lower() == ignored:
            continue
        if spec.key.lower() == lowered:
            raise WatchlistError(t("wl_duplicate_asset", key=key))


def _copy_sections(watchlist: Watchlist) -> dict[str, list[AssetSpec]]:
    return {
        name: list(getattr(watchlist, name))
        for name in ("crypto", "stocks", "psi20")
    }


def _with_sections(
    watchlist: Watchlist,
    sections: dict[str, list[AssetSpec]],
    alerts: AlertRules,
) -> Watchlist:
    return replace(
        watchlist,
        crypto=tuple(sections["crypto"]),
        stocks=tuple(sections["stocks"]),
        psi20=tuple(sections["psi20"]),
        alerts=alerts,
        source="file",
        error=None,
    )


def add_asset(
    watchlist: Watchlist, kind: str, key: Any, ticker: Any = "", name: Any = ""
) -> Watchlist:
    """Return a copy of the watchlist with a validated asset appended."""
    spec = _editor_spec(kind, key, ticker, name)
    _ensure_unique(watchlist, spec.key)
    crypto, stocks, psi20 = watchlist.crypto, watchlist.stocks, watchlist.psi20
    if kind == "crypto":
        crypto = crypto + (spec,)
    elif kind == "stock":
        stocks = stocks + (spec,)
    else:
        psi20 = psi20 + (spec,)
    return replace(
        watchlist,
        crypto=crypto,
        stocks=stocks,
        psi20=psi20,
        source="file",
        error=None,
    )


def edit_asset(
    watchlist: Watchlist,
    old_key: str,
    kind: str,
    key: Any,
    ticker: Any = "",
    name: Any = "",
) -> Watchlist:
    """Return a copy with an asset edited; moves sections and alert rules."""
    section, index, old_spec = _find_section(watchlist, old_key)
    spec = _editor_spec(kind, key, ticker, name)
    _ensure_unique(watchlist, spec.key, ignore_key=old_spec.key)
    sections = _copy_sections(watchlist)
    sections[section].pop(index)
    target = {"crypto": "crypto", "stock": "stocks", "psi20": "psi20"}[kind]
    if target == section:
        sections[target].insert(index, spec)
    else:
        sections[target].append(spec)
    rules = tuple(
        replace(rule, asset=spec.key)
        if rule.asset.lower() == old_spec.key.lower()
        else rule
        for rule in watchlist.alerts.asset_rules
    )
    alerts = replace(watchlist.alerts, asset_rules=rules)
    return _with_sections(watchlist, sections, alerts)


def remove_asset(watchlist: Watchlist, key: str) -> Watchlist:
    """Return a copy without the asset and its per-asset alert rules."""
    section, index, spec = _find_section(watchlist, key)
    if len(watchlist.all_specs()) <= 1:
        raise WatchlistError(t("wl_last_asset"))
    sections = _copy_sections(watchlist)
    sections[section].pop(index)
    rules = tuple(
        rule
        for rule in watchlist.alerts.asset_rules
        if rule.asset.lower() != spec.key.lower()
    )
    alerts = replace(watchlist.alerts, asset_rules=rules)
    return _with_sections(watchlist, sections, alerts)


_PREVIEW_GROUP_KEYS = {
    "crypto": "wl_preview_group_crypto",
    "stock": "wl_preview_group_stock",
    "psi20": "wl_preview_group_psi20",
}
_SECTION_KINDS = {"crypto": "crypto", "stocks": "stock", "psi20": "psi20"}


def _preview_group(kind: str) -> str:
    return t(_PREVIEW_GROUP_KEYS[kind])


def _preview_counts(watchlist: Watchlist) -> str:
    crypto = t("wl_preview_count_crypto", count=len(watchlist.crypto))
    stocks = (
        t("wl_preview_count_stock_one")
        if len(watchlist.stocks) == 1
        else t("wl_preview_count_stock", count=len(watchlist.stocks))
    )
    psi20 = t("wl_preview_count_psi20", count=len(watchlist.psi20))
    return t("wl_preview_counts", crypto=crypto, stocks=stocks, psi20=psi20)


def _preview_rule_note(count: int) -> str:
    if count == 1:
        return t("wl_preview_remove_rule_one")
    return t("wl_preview_remove_rules", count=count)


def build_editor_preview(
    watchlist: Watchlist,
    action: str,
    kind: str,
    key: Any,
    ticker: Any = "",
    name: Any = "",
    *,
    selected_key: Optional[str] = None,
) -> str:
    """Build the read-only editor preview without modifying the watchlist.

    Uses the same defaults and validation as add/edit/remove. Returns an
    empty string when the fields cannot produce a valid candidate or when
    the watchlist is invalid (read-only editor).
    """
    if load_status(watchlist) is LoadStatus.INVALID:
        return ""
    if action == "remove":
        target_key = selected_key if selected_key is not None else key
        try:
            section, _, spec = _find_section(watchlist, str(target_key))
            candidate = remove_asset(watchlist, spec.key)
        except WatchlistError:
            return ""
        dropped = sum(
            1
            for rule in watchlist.alerts.asset_rules
            if rule.asset.lower() == spec.key.lower()
        )
        first = t(
            "wl_preview_remove",
            group=_preview_group(_SECTION_KINDS[section]),
            ticker=spec.ticker,
            name=spec.name,
        )
        second = f"{_preview_counts(candidate)} · {_preview_rule_note(dropped)}"
        return f"{first}\n{second}"
    if action not in ("add", "edit"):
        return ""
    if action == "edit" and selected_key is None:
        return ""
    try:
        spec = _editor_spec(kind, key, ticker, name)
        if action == "add":
            candidate = add_asset(watchlist, kind, key, ticker, name)
            label_key = "wl_preview_new"
        else:
            candidate = edit_asset(
                watchlist, selected_key, kind, key, ticker, name
            )
            label_key = "wl_preview_edit"
    except WatchlistError:
        return ""
    first = t(
        label_key,
        group=_preview_group(kind),
        ticker=spec.ticker,
        name=spec.name,
    )
    return f"{first}\n{_preview_counts(candidate)}"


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
        message = t("wl_read_error", path=config_path, error=exc)
        logger.error(message)
        return _defaults_with_error(message)

    try:
        return _parse_watchlist(data)
    except WatchlistError as exc:
        message = t("wl_invalid", path=config_path, error=exc)
        logger.error(message)
        return _defaults_with_error(message)
