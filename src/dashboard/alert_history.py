"""Read-only alert history view renderer (plan v3, Phase 9)."""

from datetime import datetime
from typing import Any, Optional, Sequence

from rich.console import Console
from rich.text import Text

from dashboard.i18n import t
from dashboard.widgets import COLOR_ACCENT, COLOR_MUTED, COLOR_TEXT


def format_alert_timestamp(ts: Any, *, now: Optional[datetime] = None) -> str:
    """Local time: HH:MM:SS for today, DD/MM HH:MM for older alerts."""
    try:
        moment = datetime.fromtimestamp(int(ts)).astimezone()
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"
    current = now.astimezone() if now is not None else datetime.now().astimezone()
    if moment.date() == current.date():
        return moment.strftime("%H:%M:%S")
    return moment.strftime("%d/%m %H:%M")


def _asset_labels(watchlist: Any) -> dict[str, str]:
    """Map lowercase asset keys to 'TICKER Name' from the current watchlist."""
    labels: dict[str, str] = {}
    getter = getattr(watchlist, "all_specs", None)
    specs = getter() if callable(getter) else ()
    for spec in specs:
        key = str(getattr(spec, "key", "")).strip().lower()
        ticker = str(getattr(spec, "ticker", "") or "").strip()
        name = str(getattr(spec, "name", "") or "").strip()
        if ticker and name and name != ticker:
            labels[key] = f"{ticker} {name}"
        elif ticker or name:
            labels[key] = ticker or name
    return labels


def _alert_asset_label(asset: Any, labels: dict[str, str]) -> str:
    raw = str(asset or "").strip()
    return labels.get(raw.lower()) or raw.upper() or "—"


def _wrap_text(text: Text, width: int) -> list[Text]:
    console = Console(
        width=width,
        force_terminal=False,
        color_system=None,
        legacy_windows=False,
    )
    wrapped = list(text.wrap(console, width))
    for line in wrapped:
        line.rstrip()
    return wrapped or [Text()]


def build_alert_history_lines(
    alerts: Sequence[Any],
    watchlist: Any,
    width: int,
    *,
    available: bool = True,
    now: Optional[datetime] = None,
) -> list[Text]:
    """Return the wrapped alert history lines (title first, newest first)."""
    width = max(1, int(width))
    lines: list[Text] = [
        Text(t("alert_history_title"), style=f"bold {COLOR_ACCENT}"),
        Text(),
    ]
    if not available:
        lines.extend(
            _wrap_text(
                Text(t("alert_history_unavailable"), style=COLOR_MUTED),
                width,
            )
        )
        return lines
    if not alerts:
        lines.extend(
            _wrap_text(Text(t("alert_history_empty"), style=COLOR_MUTED), width)
        )
        return lines
    labels = _asset_labels(watchlist)
    for alert in alerts:
        row = Text()
        row.append(
            format_alert_timestamp(getattr(alert, "ts", None), now=now),
            style=COLOR_MUTED,
        )
        row.append("  ")
        row.append(
            _alert_asset_label(getattr(alert, "asset", None), labels),
            style=f"bold {COLOR_ACCENT}",
        )
        row.append("  ")
        row.append(str(getattr(alert, "message", "")), style=COLOR_TEXT)
        lines.extend(_wrap_text(row, width))
    return lines


def join_alert_history_lines(
    lines: Sequence[Text], height: int, scroll: int = 0
) -> Text:
    """Join one viewport of rendered lines for the current scroll offset."""
    height = max(1, int(height))
    start = max(0, min(int(scroll), max(0, len(lines) - height)))
    result = Text()
    for index, line in enumerate(lines[start : start + height]):
        if index:
            result.append("\n")
        result.append_text(line)
    return result


def build_alert_history_screen(
    alerts: Sequence[Any],
    watchlist: Any,
    width: int,
    height: int,
    *,
    available: bool = True,
    now: Optional[datetime] = None,
    scroll: int = 0,
) -> Text:
    """Render the full-screen alert history body for the given size."""
    width = max(1, int(width))
    height = max(1, int(height))
    lines = build_alert_history_lines(
        alerts, watchlist, width, available=available, now=now
    )
    return join_alert_history_lines(lines, height, scroll)
