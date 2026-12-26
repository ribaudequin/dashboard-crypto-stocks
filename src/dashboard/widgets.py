"""Reusable widgets and formatting helpers for the dashboard UI."""

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Sequence

from rich.text import Text
from textual.widgets import Static

from dashboard.analysis import (
    RSI_OVERBOUGHT,
    RSI_OVERSOLD,
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    ema_gap_percent,
    macd,
    rsi,
    technical_signal,
)
from dashboard.config import ASSET_NAMES, ASSET_TICKERS
from dashboard.i18n import error_reason_label, signal_label, t
from dashboard.logos import LOGO_LINES, LOGO_WIDTH, asset_accent, logo_lines
from dashboard.snapshot import (
    STATUS_CACHED,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_STALE,
    STATUS_UNAVAILABLE,
    quote_status_key,
)

from dashboard.watchlist import AssetSpec, MAX_NAME_LENGTH, MAX_TICKER_LENGTH, currency_symbol

# Sparkline characters from lowest to highest
_SPARKLINE_CHARS = "▁▂▃▄▅▆▇█"

# Palette
COLOR_ACCENT = "#22d3ee"
COLOR_UP = "#00ffa3"
COLOR_DOWN = "#ff3b5c"
COLOR_FLAT = "#ffd166"
COLOR_MUTED = "#94a3b8"
COLOR_TEXT = "#e2e8f0"
COLOR_LIVE = "#00ffa3"
COLOR_STALE = "#ffd166"
COLOR_OFFLINE = "#ff3b5c"

SPARKLINE_WIDTH = 14
COMPACT_SPARKLINE_WIDTH = 10
MIN_CARD_SPARKLINE_WIDTH = 6
RSI_CELL_MAX_WIDTH = 5
LOADING_PLACEHOLDER = "…"
COMPACT_CARD_HEADER_WIDTH = 16
COMFORTABLE_CARD_HEADER_WIDTH = 26

SIGNAL_COLORS = {
    SIGNAL_BUY: COLOR_UP,
    SIGNAL_SELL: COLOR_DOWN,
    SIGNAL_HOLD: COLOR_FLAT,
}


def format_price(price: Optional[float], currency: str = "$") -> str:
    if price is None:
        return t("not_available")
    rounded = round(price, 4)
    decimals = 4 if 0.0 < abs(rounded) < 0.10 else 2
    return f"{currency}{price:,.{decimals}f}"


def format_change(change: Optional[float], percent: Optional[float]) -> str:
    if change is None or percent is None:
        return "—"
    sign = "+" if change >= 0 else ""
    return f"{sign}{change:,.2f} ({sign}{percent:.2f}%)"


def format_percent_only(percent: Optional[float]) -> str:
    """Format just the percentage with a sign and no absolute value."""
    if percent is None or not math.isfinite(percent):
        return "—"
    sign = "+" if percent >= 0 else ""
    return f"{sign}{percent:.2f}%"


def change_style(change: Optional[float]) -> str:
    if change is None:
        return "price-neutral"
    if change > 0:
        return "price-up"
    if change < 0:
        return "price-down"
    return "price-neutral"


def change_color(change: Optional[float]) -> str:
    """Return a hex colour for a percentage change."""
    if change is None:
        return COLOR_MUTED
    if change > 0:
        return COLOR_UP
    if change < 0:
        return COLOR_DOWN
    return COLOR_FLAT


def format_volume(volume: Optional[float]) -> str:
    """Format a volume compactly: 1.2B, 450M, 12K, 0 or an em-dash."""
    if volume is None or not math.isfinite(volume):
        return "—"
    if volume == 0:
        return "0"
    sign = "-" if volume < 0 else ""
    value = abs(volume)
    for threshold, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if value >= threshold:
            scaled = f"{value / threshold:.1f}".rstrip("0").rstrip(".")
            return f"{sign}{scaled}{suffix}"
    return f"{sign}{value:.0f}"


def format_updated_at(updated_at: Optional[datetime]) -> str:
    if updated_at is None:
        return "—"
    return updated_at.strftime("%H:%M:%S")


def format_time_short(updated_at: Optional[datetime]) -> str:
    if updated_at is None:
        return "—"
    return updated_at.strftime("%H:%M")


def countdown_seconds(elapsed_since_cycle_end: float, interval: float) -> int:
    """Seconds left until the next auto-refresh, never below 1."""
    return max(1, math.ceil(interval - elapsed_since_cycle_end))


def ticker_for(key: str) -> str:
    """Return the short ticker label for an asset key."""
    normalized = key.strip().lower()
    return ASSET_TICKERS.get(normalized, key.upper())[:MAX_TICKER_LENGTH]


def _display_metadata(key: str, spec: Optional[AssetSpec]) -> tuple[str, str]:
    """Resolve display (ticker, name): spec first, then built-ins, then fallback."""
    normalized = key.strip().lower()
    if spec is not None:
        ticker = spec.ticker.strip()[:MAX_TICKER_LENGTH] or key.strip().upper()[:MAX_TICKER_LENGTH]
        name = spec.name.strip()[:MAX_NAME_LENGTH] or ticker
    else:
        ticker = ticker_for(normalized)
        name = ASSET_NAMES.get(normalized, ticker)[:MAX_NAME_LENGTH]
    return ticker, name


def _resample(values: list[float], width: int) -> list[float]:
    """Resample a series to exactly `width` points, keeping first and last."""
    n = len(values)
    if width <= 0:
        return []
    if n == width:
        return list(values)
    if n == 1:
        return [values[0]] * width
    step = (n - 1) / (width - 1)
    return [values[round(i * step)] for i in range(width)]


def render_sparkline(prices: list[float], width: int = 20) -> str:
    """Render a unicode sparkline from a list of prices.

    Resamples the whole series to the given width, so the first and last
    points of the history window always appear in the output.
    Empty or single-value history returns a flat line.
    """
    if not prices or len(prices) < 2:
        return "▁" * width

    sample = _resample(prices, width)
    mn = min(sample)
    mx = max(sample)
    if mx == mn:
        return "▄" * width  # flat line

    chars = []
    for p in sample:
        idx = int((p - mn) / (mx - mn) * (len(_SPARKLINE_CHARS) - 1))
        idx = max(0, min(len(_SPARKLINE_CHARS) - 1, idx))
        chars.append(_SPARKLINE_CHARS[idx])
    return "".join(chars)


def rsi_zone(value: Optional[float]) -> Optional[str]:
    """Classify an RSI value as overbought, oversold, neutral or None."""
    if value is None or not math.isfinite(value):
        return None
    if value <= RSI_OVERSOLD:
        return "oversold"
    if value >= RSI_OVERBOUGHT:
        return "overbought"
    return "neutral"


def format_rsi_cell(value: Optional[float]) -> tuple[str, str]:
    """Return the table RSI cell text and style, with a `!` extreme marker."""
    zone = rsi_zone(value)
    if zone is None:
        return "—", COLOR_MUTED
    text = f"{value:.1f}"
    if len(text) >= RSI_CELL_MAX_WIDTH:
        text = f"{value:.0f}"
    if zone == "overbought":
        return "!" + text, f"bold {COLOR_FLAT}"
    if zone == "oversold":
        return "!" + text, f"bold {COLOR_ACCENT}"
    return text, COLOR_TEXT


def sparkline_style(prices: list[float]) -> str:
    """Return a style class based on the trend of the price history."""
    if len(prices) < 2:
        return "price-neutral"
    if prices[-1] > prices[0]:
        return "price-up"
    if prices[-1] < prices[0]:
        return "price-down"
    return "price-neutral"


def spark_color(prices: list[float]) -> str:
    """Return a hex colour for a sparkline based on its trend."""
    if len(prices) < 2:
        return COLOR_MUTED
    if prices[-1] > prices[0]:
        return COLOR_UP
    if prices[-1] < prices[0]:
        return COLOR_DOWN
    return COLOR_FLAT


def _status_marker(quote: Optional["Quote"]) -> tuple[str, str, str]:
    """Return (dot, colour, tag) describing a quote's freshness."""
    status = quote_status_key(quote)
    if status == STATUS_UNAVAILABLE:
        return "○", COLOR_MUTED, ""
    if status == STATUS_OFFLINE:
        return "○", COLOR_OFFLINE, t("status_tag_offline")
    if status == STATUS_STALE:
        return "◐", COLOR_STALE, t("status_tag_stale")
    if status == STATUS_CACHED:
        return "◐", COLOR_STALE, t("status_tag_cached")
    return "●", COLOR_LIVE, ""


def _card_rsi_text(history: list[float]) -> tuple[str, Optional[float]]:
    """Return the short RSI label text and its value (None when missing)."""
    value = rsi(history)
    label = f"{t('header_rsi')} "
    return label + (f"{value:.1f}" if value is not None else "—"), value


def build_card_lines(
    key: str,
    quote,
    history: list[float],
    *,
    compact: bool = False,
    spec: Optional[AssetSpec] = None,
    text_width: Optional[int] = None,
) -> list[Text]:
    """Build the four text lines that sit beside an asset's logo."""
    normalized = key.strip().lower()
    accent = asset_accent(normalized)
    ticker, name = _display_metadata(normalized, spec)
    dot, dot_color, tag = _status_marker(quote)

    line0 = Text()
    header_limit = COMPACT_CARD_HEADER_WIDTH if compact else COMFORTABLE_CARD_HEADER_WIDTH
    prefix = f"{dot} "
    ticker = ticker[: max(1, header_limit - len(prefix))]
    name_width = max(0, header_limit - len(prefix) - len(ticker) - 1)
    line0.append(dot, style=dot_color)
    line0.append(" ")
    line0.append(ticker, style=f"bold {accent}")
    if name_width > 0 and name:
        shown_name = name[:name_width]
        line0.append(" ")
        line0.append(shown_name, style=COLOR_MUTED)
    line0_padding = header_limit - len(line0.plain)
    if line0_padding > 0:
        line0.append(" " * line0_padding)

    loading = quote is None
    price = quote.price if quote is not None else None
    if loading:
        line1 = Text(LOADING_PLACEHOLDER, style=COLOR_MUTED)
    else:
        line1 = Text(
            format_price(price, currency_symbol(key)), style=f"bold {COLOR_TEXT}"
        )

    percent = quote.change_percent_24h if quote is not None else None
    if percent is None:
        arrow = "■"
    elif percent > 0:
        arrow = "▲"
    elif percent < 0:
        arrow = "▼"
    else:
        arrow = "■"
    signal = technical_signal(history)
    line2 = Text()
    if loading:
        line2.append(LOADING_PLACEHOLDER, style=COLOR_MUTED)
    elif compact:
        # Tight width: percent without its own arrow (colour and sign carry
        # direction), no text tag (the status dot already shows it), so the
        # full signal fits in 16 characters beside the logo at 104 columns.
        line2.append(
            format_percent_only(percent), style=f"bold {change_color(percent)}"
        )
        if signal is not None:
            line2.append(" ")
            line2.append(
                f"{signal.icon} {signal_label(signal.label)}",
                style=f"bold {SIGNAL_COLORS[signal.label]}",
            )
    else:
        line2.append(f"{arrow} ", style=change_color(percent))
        line2.append(
            format_percent_only(percent), style=f"bold {change_color(percent)}"
        )
        if signal is not None:
            line2.append("  ")
            line2.append(
                f"{signal.icon} {signal_label(signal.label)}",
                style=f"bold {SIGNAL_COLORS[signal.label]}",
            )
        if tag:
            line2.append(tag, style=dot_color)

    if compact:
        spark = render_sparkline(history, width=COMPACT_SPARKLINE_WIDTH)
        line3 = Text(spark, style=spark_color(history))
        if quote is not None and quote.updated_at is not None:
            line3.append(" ")
            line3.append(format_time_short(quote.updated_at), style=COLOR_MUTED)
        if text_width is not None:
            rsi_text, rsi_value = _card_rsi_text(history)
            if line3.cell_len + 2 + len(rsi_text) <= text_width:
                line3.append("  ")
                line3.append(t("header_rsi") + " ", style=COLOR_MUTED)
                line3.append(
                    f"{rsi_value:.1f}" if rsi_value is not None else "—",
                    style=COLOR_TEXT if rsi_value is not None else COLOR_MUTED,
                )
    else:
        rsi_text, rsi_value = _card_rsi_text(history)
        gap = ema_gap_percent(history)
        gap_label = t("header_ema")
        gap_value = format_percent_only(gap) if gap is not None else ""
        rsi_len = 2 + len(rsi_text)
        gap_len = 2 + len(gap_label) + 1 + len(gap_value) if gap is not None else 0
        spark_width = SPARKLINE_WIDTH
        show_rsi = text_width is not None
        show_gap = False
        if text_width is not None:
            if text_width >= MIN_CARD_SPARKLINE_WIDTH + rsi_len + gap_len:
                spark_width = min(SPARKLINE_WIDTH, text_width - rsi_len - gap_len)
                show_gap = gap is not None
            elif text_width >= MIN_CARD_SPARKLINE_WIDTH + rsi_len:
                spark_width = min(SPARKLINE_WIDTH, text_width - rsi_len)
            else:
                show_rsi = False
        spark = render_sparkline(history, width=spark_width)
        line3 = Text(spark, style=spark_color(history))
        if show_rsi:
            line3.append("  ")
            line3.append(t("header_rsi") + " ", style=COLOR_MUTED)
            line3.append(
                f"{rsi_value:.1f}" if rsi_value is not None else "—",
                style=COLOR_TEXT if rsi_value is not None else COLOR_MUTED,
            )
        if show_gap:
            line3.append("  ")
            line3.append(gap_label + " ", style=COLOR_MUTED)
            line3.append(gap_value, style=f"bold {change_color(gap)}")

    return [line0, line1, line2, line3]


def build_card_text(
    key: str,
    quote,
    history: list[float],
    *,
    compact: bool = False,
    spec: Optional[AssetSpec] = None,
    text_width: Optional[int] = None,
) -> Text:
    """Compose the full card renderable: pixel logo + text lines side by side."""
    text_lines = build_card_lines(
        key,
        quote,
        history,
        compact=compact,
        spec=spec,
        text_width=text_width,
    )
    logos = logo_lines(key)
    accent = asset_accent(key)
    card = Text()
    for i in range(LOGO_LINES):
        if i:
            card.append("\n")
        if compact:
            card.append("▌ ", style=accent)
        card.append_text(logos[i])
        card.append("  ")
        card.append_text(text_lines[i])
    return card


# Professional table mode (default): one plain-text line per asset, no logos
PRO_COLUMN_WIDTHS = {
    "asset": 16,
    "price": 11,
    "percent": 7,
    "signal": 6,
    "rsi": RSI_CELL_MAX_WIDTH,
    "ema": 7,
    "macd": 8,
    "vol": 7,
    "spark": 14,
    "source": 9,
    "updated": 8,
    "status": 12,
}
_PRO_HEADER_KEYS = {
    "asset": "header_asset",
    "price": "header_price",
    "percent": "header_percent",
    "signal": "header_signal",
    "rsi": "header_rsi",
    "ema": "header_ema",
    "macd": "header_macd",
    "vol": "header_vol",
    "spark": "header_spark",
    "source": "header_source",
    "updated": "header_updated",
    "status": "header_status",
}


def pro_column_headers() -> dict[str, str]:
    return {column: t(key) for column, key in _PRO_HEADER_KEYS.items()}
PRO_FULL_COLUMNS = (
    "asset",
    "price",
    "percent",
    "signal",
    "rsi",
    "ema",
    "spark",
    "source",
    "updated",
    "status",
)
PRO_MID_COLUMNS = (
    "asset",
    "price",
    "percent",
    "signal",
    "rsi",
    "ema",
    "spark",
    "status",
)
PRO_NARROW_COLUMNS = (
    "asset",
    "price",
    "percent",
    "signal",
    "rsi",
    "ema",
    "status",
)
PRO_EXTENDED_COLUMNS = (
    "asset",
    "price",
    "percent",
    "signal",
    "rsi",
    "ema",
    "macd",
    "vol",
    "spark",
    "source",
    "updated",
    "status",
)


def _min_screen_width(columns: tuple[str, ...]) -> int:
    """Smallest terminal width that fits a column set (base widths + padding)."""
    return sum(PRO_COLUMN_WIDTHS[c] for c in columns) + 2 * (len(columns) - 1) + 4


PRO_FULL_MIN_WIDTH = _min_screen_width(PRO_FULL_COLUMNS)
PRO_MID_MIN_WIDTH = _min_screen_width(PRO_MID_COLUMNS)
PRO_EXTENDED_MIN_WIDTH = _min_screen_width(PRO_EXTENDED_COLUMNS)
PRO_SOURCE_LABELS = {"coingecko": "CoinGecko", "yfinance": "Yahoo"}


def pro_columns_for_width(width: int) -> tuple[str, ...]:
    """Choose the professional table columns that fit the terminal width."""
    if width >= PRO_EXTENDED_MIN_WIDTH:
        return PRO_EXTENDED_COLUMNS
    if width >= PRO_FULL_MIN_WIDTH:
        return PRO_FULL_COLUMNS
    if width >= PRO_MID_MIN_WIDTH:
        return PRO_MID_COLUMNS
    return PRO_NARROW_COLUMNS


def pro_column_widths(columns: tuple[str, ...], total_width: int) -> tuple[int, ...]:
    """Base column widths plus an equal share of any spare table width."""
    widths = [PRO_COLUMN_WIDTHS[column] for column in columns]
    gaps = 2 * (len(columns) - 1)
    extra = max(0, total_width - sum(widths) - gaps)
    if extra:
        share, remainder = divmod(extra, len(widths))
        widths = [
            width + share + (1 if i < remainder else 0)
            for i, width in enumerate(widths)
        ]
    return tuple(widths)


def _append_cell(
    line: Text,
    text: str,
    width: int,
    align: str = "left",
    style: Optional[str] = None,
) -> None:
    """Append a fixed-width, optionally right-aligned/truncated cell."""
    plain = text[:width]
    padding = " " * (width - len(plain))
    line.append((padding + plain) if align == "right" else (plain + padding), style=style)


def _quote_age_seconds(quote, now: Optional[datetime] = None) -> Optional[float]:
    updated = getattr(quote, "updated_at", None)
    if not isinstance(updated, datetime):
        return None
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    reference = now if now is not None else datetime.now(timezone.utc)
    return max(0.0, (reference - updated).total_seconds())


def _format_age(seconds: float, *, compact: bool = False) -> str:
    prefix = "age_short" if compact else "age"
    minutes = max(0, int(seconds // 60))
    if minutes < 60:
        return t(f"{prefix}_minutes", count=minutes)
    hours = minutes // 60
    if hours < 24:
        return t(f"{prefix}_hours", count=hours)
    return t(f"{prefix}_days", count=hours // 24)


def _quote_status(
    quote,
    *,
    age_seconds: Optional[float] = None,
    now: Optional[datetime] = None,
    compact: bool = False,
) -> tuple[str, str]:
    """Return (status text, colour) for the table, cards and detail."""
    status = quote_status_key(quote)
    if status == STATUS_UNAVAILABLE:
        return "—", COLOR_MUTED
    reason = error_reason_label(
        getattr(quote, "error", None), compact=compact
    )
    if status == STATUS_OFFLINE:
        text = t("status_offline")
        if reason and not compact:
            text += f" · {reason}"
        return text, COLOR_OFFLINE
    if status == STATUS_STALE:
        age = age_seconds
        if age is None:
            age = _quote_age_seconds(quote, now)
        if compact:
            age_text = (
                _format_age(age, compact=True) if age is not None else ""
            )
            if age_text and reason:
                text = t("status_failed_compact", age=age_text, reason=reason)
            else:
                text = reason or age_text or t("status_stale")
            return text, COLOR_STALE
        if age is None:
            text = t("status_stale")
        else:
            text = t("status_stale_failed", age=_format_age(age))
        if reason:
            text += f" · {reason}"
        return text, COLOR_STALE
    if status == STATUS_CACHED:
        return t("status_cached"), COLOR_STALE
    if status == STATUS_LIVE:
        return t("status_live"), COLOR_LIVE
    return "—", COLOR_MUTED


@dataclass(frozen=True)
class MarketSummary:
    """Whole-watchlist 24h change summary for the top summary bar."""

    counted: int
    up: int
    down: int
    flat: int
    average_percent: Optional[float]
    best: Optional[tuple[str, float]]
    worst: Optional[tuple[str, float]]


def summarize_market(
    specs: Sequence[AssetSpec], quotes: dict
) -> MarketSummary:
    """Count up/down/flat and best/worst 24h change in watchlist order."""
    up = down = flat = counted = 0
    total = 0.0
    best: Optional[tuple[str, float]] = None
    worst: Optional[tuple[str, float]] = None
    for spec in specs:
        quote = quotes.get(spec.key) if quotes else None
        percent = (
            getattr(quote, "change_percent_24h", None)
            if quote is not None
            else None
        )
        if (
            percent is None
            or isinstance(percent, bool)
            or not isinstance(percent, (int, float))
            or not math.isfinite(float(percent))
        ):
            continue
        value = float(percent)
        counted += 1
        total += value
        if value > 0:
            up += 1
        elif value < 0:
            down += 1
        else:
            flat += 1
        ticker = (spec.ticker or "").strip() or spec.key.upper()
        if best is None or value > best[1]:
            best = (ticker, value)
        if worst is None or value < worst[1]:
            worst = (ticker, value)
    average = total / counted if counted else None
    return MarketSummary(
        counted=counted,
        up=up,
        down=down,
        flat=flat,
        average_percent=average,
        best=best,
        worst=worst,
    )


def _summary_value_segment(
    label: str, ticker: str, percent: float
) -> list[Text]:
    return [
        Text(label + " ", style=COLOR_MUTED),
        Text(ticker + " ", style=f"bold {COLOR_TEXT}"),
        Text(
            format_percent_only(percent),
            style=f"bold {change_color(percent)}",
        ),
    ]


@dataclass(frozen=True)
class QuoteHealth:
    """Counts of quote freshness states for the status bar."""

    live: int
    cached: int
    failed: int

    @property
    def total(self) -> int:
        return self.live + self.cached + self.failed


def summarize_quote_health(quotes) -> QuoteHealth:
    """Count live, cached and failed (stale + offline) quotes."""
    values = quotes.values() if isinstance(quotes, dict) else (quotes or ())
    live = cached = failed = 0
    for quote in values:
        if quote is None:
            continue
        status = quote_status_key(quote)
        if status == STATUS_LIVE:
            live += 1
        elif status == STATUS_CACHED:
            cached += 1
        elif status in (STATUS_STALE, STATUS_OFFLINE):
            failed += 1
    return QuoteHealth(live=live, cached=cached, failed=failed)


def build_quote_health_text(health: QuoteHealth) -> Optional[Text]:
    """Build the status-bar health segment, or None when there are no quotes."""
    if health.total == 0:
        return None
    parts: list[Text] = []
    if health.live:
        parts.append(
            Text(t("status_health_live", count=health.live), style=COLOR_UP)
        )
    if health.cached:
        parts.append(
            Text(
                t("status_health_cached", count=health.cached),
                style=COLOR_FLAT,
            )
        )
    if health.failed:
        key = (
            "status_health_failed_one"
            if health.failed == 1
            else "status_health_failed"
        )
        parts.append(
            Text(t(key, count=health.failed), style=f"bold {COLOR_DOWN}")
        )
    line = Text(t("status_health_prefix"), style=COLOR_MUTED)
    for index, part in enumerate(parts):
        if index:
            line.append(" · ", style=COLOR_MUTED)
        line.append_text(part)
    return line


def build_summary_bar(summary: MarketSummary, width: int) -> Text:
    """Build the one-line market summary, dropping detail that does not fit."""
    width = max(1, int(width))
    if summary.counted == 0:
        line = Text(t("summary_empty"), style=COLOR_MUTED)
        line.truncate(width, overflow="ellipsis")
        return line

    counts = Text()
    counts.append("▲ ", style=f"bold {COLOR_UP}")
    counts.append(f"{summary.up} {t('summary_up')}", style=COLOR_UP)
    counts.append(" · ", style=COLOR_MUTED)
    counts.append("▼ ", style=f"bold {COLOR_DOWN}")
    counts.append(f"{summary.down} {t('summary_down')}", style=COLOR_DOWN)
    counts.append(" · ", style=COLOR_MUTED)
    counts.append("■ ", style=f"bold {COLOR_FLAT}")
    flat_key = "summary_flat_one" if summary.flat == 1 else "summary_flat"
    counts.append(f"{summary.flat} {t(flat_key)}", style=COLOR_FLAT)
    segments: list[list[Text]] = [[counts]]
    if summary.average_percent is not None:
        segments.append(
            [
                Text(t("summary_average") + " ", style=COLOR_MUTED),
                Text(
                    format_percent_only(summary.average_percent),
                    style=f"bold {change_color(summary.average_percent)}",
                ),
            ]
        )
    extras: list[list[Text]] = []
    if summary.best is not None:
        extras.append(
            _summary_value_segment(t("summary_best"), *summary.best)
        )
    if summary.worst is not None and summary.worst != summary.best:
        extras.append(
            _summary_value_segment(t("summary_worst"), *summary.worst)
        )

    def render(parts: list[list[Text]]) -> Text:
        line = Text()
        for index, segment in enumerate(parts):
            if index:
                line.append(" · ", style=COLOR_MUTED)
            for piece in segment:
                line.append_text(piece)
        return line

    for extra in extras:
        if render(segments + [extra]).cell_len <= width:
            segments.append(extra)
        else:
            break
    line = render(segments)
    if line.cell_len > width:
        line.truncate(width, overflow="ellipsis")
    return line


def build_table_header(columns: tuple[str, ...], widths: tuple[int, ...]) -> Text:
    """Build the column header line; all value columns align right."""
    header = Text()
    headers = pro_column_headers()
    style = f"bold {COLOR_MUTED}"
    for i, (column, width) in enumerate(zip(columns, widths)):
        if i:
            header.append("  ")
        if column == "asset":
            _append_cell(header, "  " + headers[column], width, "left", style)
        else:
            _append_cell(header, headers[column], width, "right", style)
    return header


def build_table_row(
    key: str,
    quote,
    history: list[float],
    columns: tuple[str, ...],
    widths: tuple[int, ...],
    spec: Optional[AssetSpec] = None,
) -> Text:
    """Build one professional table row: no logos, no signal icons."""
    normalized = key.strip().lower()
    accent = asset_accent(normalized)
    ticker, name = _display_metadata(normalized, spec)
    loading = quote is None
    price = quote.price if quote is not None else None
    percent = quote.change_percent_24h if quote is not None else None
    signal = technical_signal(history)
    rsi_value = rsi(history)
    ema_gap = ema_gap_percent(history)
    macd_result = macd(history)

    row = Text()
    for i, (column, width) in enumerate(zip(columns, widths)):
        if i:
            row.append("  ")
        if column == "asset":
            shown_ticker = ticker[: max(1, width - 2)]
            beam = "▌ "
            if len(beam) + len(shown_ticker) > width:
                shown_ticker = shown_ticker[: max(0, width - len(beam))]
            row.append(beam, style=accent)
            row.append(shown_ticker, style=f"bold {accent}")
            name_width = max(0, width - 2 - len(shown_ticker) - 1)
            if name_width > 0 and name:
                shown = name[:name_width]
                row.append(" ")
                row.append(shown, style=accent)
                row.append(" " * (name_width - len(shown)))
            else:
                row.append(" " * max(0, width - 2 - len(shown_ticker)))
        elif column == "price":
            if loading:
                _append_cell(row, LOADING_PLACEHOLDER, width, "right", COLOR_MUTED)
            else:
                _append_cell(
                    row,
                    format_price(price, currency_symbol(key)),
                    width,
                    "right",
                    f"bold {COLOR_TEXT}",
                )
        elif column == "percent":
            if loading:
                _append_cell(row, LOADING_PLACEHOLDER, width, "right", COLOR_MUTED)
            else:
                _append_cell(
                    row,
                    format_percent_only(percent),
                    width,
                    "right",
                    f"bold {change_color(percent)}",
                )
        elif column == "signal":
            if loading:
                _append_cell(row, LOADING_PLACEHOLDER, width, "right", COLOR_MUTED)
            elif signal is None:
                _append_cell(row, "—", width, "right", COLOR_MUTED)
            else:
                _append_cell(
                    row,
                    signal_label(signal.label),
                    width,
                    "right",
                    f"bold {SIGNAL_COLORS[signal.label]}",
                )
        elif column == "rsi":
            text, style = format_rsi_cell(rsi_value)
            _append_cell(row, text, width, "right", style)
        elif column == "ema":
            _append_cell(
                row,
                format_percent_only(ema_gap),
                width,
                "right",
                f"bold {change_color(ema_gap)}",
            )
        elif column == "macd":
            histogram_pct = (
                macd_result.histogram_pct if macd_result is not None else None
            )
            _append_cell(
                row,
                format_percent_only(histogram_pct),
                width,
                "right",
                f"bold {change_color(histogram_pct)}",
            )
        elif column == "vol":
            volume = quote.volume if quote is not None else None
            _append_cell(row, format_volume(volume), width, "right", COLOR_MUTED)
        elif column == "spark":
            spark = render_sparkline(history, width=width)
            _append_cell(row, spark, width, "right", spark_color(history))
        elif column == "source":
            source = quote.source if quote is not None else ""
            label = PRO_SOURCE_LABELS.get(source, source or "—")
            _append_cell(row, label, width, "right", COLOR_MUTED)
        elif column == "updated":
            updated = quote.updated_at if quote is not None else None
            _append_cell(row, format_updated_at(updated), width, "right", COLOR_MUTED)
        elif column == "status":
            text, color = _quote_status(quote, compact=True)
            _append_cell(row, text, width, "right", color)
    return row


class AssetRow(Static):
    """One single-line row in the professional table layout."""

    def __init__(
        self,
        key: str,
        *,
        is_crypto: bool,
        columns: tuple[str, ...],
        widths: tuple[int, ...],
        spec: Optional[AssetSpec] = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.key = key
        self.is_crypto = is_crypto
        self.columns = columns
        self.widths = widths
        self.spec = spec
        self.add_class("pro-row")

    def update_quote(self, quote, history: list[float]) -> None:
        """Update the row with the latest quote and price history."""
        self.update(
            build_table_row(
                self.key, quote, history, self.columns, self.widths, spec=self.spec
            )
        )


class AssetCard(Static):
    """A card showing one asset's pixel logo, price and sparkline.

    Comfortable mode: rounded border in the asset's brand colour, ticker in the
    border title, timestamp in the border subtitle.
    Compact mode: shorter card with a coloured accent bar on the left, so three
    cards fit per row and every asset fits on one screen.
    """

    def __init__(
        self,
        key: str,
        *,
        is_crypto: bool,
        compact: bool = False,
        spec: Optional[AssetSpec] = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.key = key
        self.is_crypto = is_crypto
        self.compact = compact
        self.spec = spec
        self._quote = None
        self._history: list[float] = []
        self._has_quote = False
        accent = asset_accent(key)
        if compact:
            self.add_class("compact")
        else:
            self.styles.border = ("round", accent)
            self.styles.border_title_color = accent
            self.styles.border_subtitle_color = COLOR_MUTED
            self.styles.border_subtitle_align = "right"
            ticker, _ = _display_metadata(key, spec)
            self.border_title = f" {ticker} "

    def _card_text_width(self) -> Optional[int]:
        """Inner width left for text beside the logo, once laid out."""
        if self.size.width <= 0:
            return None
        return max(1, self.size.width - LOGO_WIDTH - 6)

    def _render_current(self) -> None:
        self.update(
            build_card_text(
                self.key,
                self._quote,
                self._history,
                compact=self.compact,
                spec=self.spec,
                text_width=self._card_text_width(),
            )
        )

    def update_quote(self, quote, history: list[float]) -> None:
        """Update the card with the latest quote and price history."""
        self._quote = quote
        self._history = list(history)
        self._has_quote = True
        self._render_current()
        if not self.compact:
            self.border_subtitle = format_updated_at(
                quote.updated_at if quote is not None else None
            )

    def on_resize(self, event) -> None:
        """Re-render so RSI and gap follow the new card width."""
        if self._has_quote:
            self._render_current()
