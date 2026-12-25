"""Current watchlist snapshot rows and CSV/JSON export."""

import csv
import io
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

from dashboard.analysis import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    ema_gap_percent,
    macd,
    rsi,
    technical_signal,
)
from dashboard.config import APP_DIR_NAME
from dashboard.markets import market_for_symbol
from dashboard.models import to_finite_float
from dashboard.watchlist import Watchlist, currency_symbol

EXPORT_SCHEMA_VERSION = 1
EXPORT_FIELDS = (
    "asset",
    "ticker",
    "name",
    "market",
    "price",
    "currency",
    "change_percent_24h",
    "signal",
    "score",
    "rsi",
    "ema_gap_pct",
    "macd_histogram_pct",
    "volume",
    "day_low",
    "day_high",
    "source",
    "updated_at",
    "status",
    "cached",
)
CSV_COLUMNS = ("schema_version",) + EXPORT_FIELDS
CSV_FILENAME = "snapshot.csv"
JSON_FILENAME = "snapshot.json"
EXPORT_DIR_NAME = "exports"

STATUS_LIVE = "live"
STATUS_CACHED = "cached"
STATUS_STALE = "stale"
STATUS_OFFLINE = "offline"
STATUS_UNAVAILABLE = "unavailable"

_SIGNAL_LABELS = {
    SIGNAL_BUY: "buy",
    SIGNAL_SELL: "sell",
    SIGNAL_HOLD: "hold",
}
_CSV_FORMULA_PREFIXES = (
    "=",
    "+",
    "-",
    "@",
    "\t",
    "\r",
    "\n",
    "＝",
    "＋",
    "－",
    "＠",
)


@dataclass(frozen=True)
class SnapshotRow:
    """One asset row shared by the dashboard screen and snapshot export."""

    asset: str
    ticker: str
    name: str
    market: str
    price: Optional[float]
    currency: str
    change_percent_24h: Optional[float]
    signal: Optional[str]
    score: Optional[int]
    rsi: Optional[float]
    ema_gap_pct: Optional[float]
    macd_histogram_pct: Optional[float]
    volume: Optional[float]
    day_low: Optional[float]
    day_high: Optional[float]
    source: str
    updated_at: Optional[str]
    status: str
    cached: bool
    quote: Any = field(default=None, repr=False, compare=False)
    history: tuple[float, ...] = field(default=(), repr=False, compare=False)

    def export_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in EXPORT_FIELDS}


@dataclass(frozen=True)
class ExportPaths:
    """Paths written by export_snapshot."""

    csv: Path
    json: Path


def quote_status_key(quote) -> str:
    """Stable English status key shared by widgets, screen rows and export."""
    if quote is None:
        return STATUS_UNAVAILABLE
    price = to_finite_float(getattr(quote, "price", None))
    error = getattr(quote, "error", None)
    if price is None and error is not None:
        return STATUS_OFFLINE
    if error:
        return STATUS_STALE
    if getattr(quote, "cached", False):
        return STATUS_CACHED
    if price is not None:
        return STATUS_LIVE
    return STATUS_UNAVAILABLE


def _iso_utc(value: Any) -> Optional[str]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _export_signal(signal) -> Optional[str]:
    if signal is None:
        return None
    return _SIGNAL_LABELS.get(signal.label, str(signal.label))


def build_snapshot_rows(
    watchlist: Watchlist,
    quotes: dict[str, Any],
    history_for: Callable[[str], Sequence[float]],
    *,
    keys: Optional[Iterable[str]] = None,
) -> tuple[SnapshotRow, ...]:
    """Build snapshot rows in watchlist order for the screen or export."""
    wanted = set(keys) if keys is not None else None
    rows: list[SnapshotRow] = []
    for spec in watchlist.all_specs():
        if wanted is not None and spec.key not in wanted:
            continue
        quote = quotes.get(spec.key)
        history = list(history_for(spec.key) or ())
        signal = technical_signal(history)
        macd_result = macd(history)
        rows.append(
            SnapshotRow(
                asset=spec.key,
                ticker=spec.ticker,
                name=spec.name,
                market=(
                    "crypto" if spec.kind == "crypto" else market_for_symbol(spec.key)
                ),
                price=to_finite_float(getattr(quote, "price", None)),
                currency=currency_symbol(spec.key),
                change_percent_24h=to_finite_float(
                    getattr(quote, "change_percent_24h", None)
                ),
                signal=_export_signal(signal),
                score=signal.score if signal is not None else None,
                rsi=to_finite_float(rsi(history)),
                ema_gap_pct=to_finite_float(ema_gap_percent(history)),
                macd_histogram_pct=(
                    to_finite_float(macd_result.histogram_pct)
                    if macd_result is not None
                    else None
                ),
                volume=to_finite_float(getattr(quote, "volume", None)),
                day_low=to_finite_float(getattr(quote, "day_low", None)),
                day_high=to_finite_float(getattr(quote, "day_high", None)),
                source=str(getattr(quote, "source", "") or ""),
                updated_at=_iso_utc(getattr(quote, "updated_at", None)),
                status=quote_status_key(quote),
                cached=bool(getattr(quote, "cached", False)),
                quote=quote,
                history=tuple(history),
            )
        )
    return tuple(rows)


def rows_for_service(service, watchlist: Watchlist) -> tuple[SnapshotRow, ...]:
    """Build snapshot rows from a DashboardService-like object, offline."""
    getter = getattr(service, "all_quotes", None)
    quotes = (getter() or {}) if callable(getter) else {}
    history_getter = getattr(service, "get_price_history", None)

    def history_for(key: str) -> Sequence[float]:
        return history_getter(key) if callable(history_getter) else []

    return build_snapshot_rows(watchlist, quotes, history_for)


def default_export_dir() -> Path:
    """State export directory; relative XDG_STATE_HOME values are ignored."""
    raw = os.environ.get("XDG_STATE_HOME")
    base = Path.home() / ".local" / "state"
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            base = candidate
    return base / APP_DIR_NAME / EXPORT_DIR_NAME


def _neutralize_csv_text(text: str) -> str:
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _csv_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return value
    return _neutralize_csv_text(str(value))


def format_csv(rows: Sequence[SnapshotRow]) -> str:
    """Render rows as RFC 4180 CSV with string-only formula neutralisation."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        data = row.export_dict()
        values = [EXPORT_SCHEMA_VERSION]
        values.extend(_csv_cell(data[name]) for name in EXPORT_FIELDS)
        writer.writerow(values)
    return buffer.getvalue()


def format_json(rows: Sequence[SnapshotRow]) -> str:
    """Render rows as versioned, lossless JSON."""
    payload = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "rows": [row.export_dict() for row in rows],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _atomic_write_text(path: Path, content: str) -> None:
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def export_snapshot(
    rows: Sequence[SnapshotRow], directory: Optional[Path] = None
) -> ExportPaths:
    """Write snapshot.csv and snapshot.json atomically; keep old files on error."""
    target_dir = Path(directory) if directory is not None else default_export_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    csv_path = target_dir / CSV_FILENAME
    json_path = target_dir / JSON_FILENAME
    _atomic_write_text(csv_path, format_csv(rows))
    _atomic_write_text(json_path, format_json(rows))
    return ExportPaths(csv=csv_path, json=json_path)


def export_service_snapshot(
    service, watchlist: Watchlist, directory: Optional[Path] = None
) -> ExportPaths:
    """Build rows from the service and write both export files."""
    return export_snapshot(rows_for_service(service, watchlist), directory=directory)
