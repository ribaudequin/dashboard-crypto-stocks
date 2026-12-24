"""Reusable widgets and formatting helpers for the dashboard UI."""

import math
from datetime import datetime
from typing import Optional

from rich.text import Text
from textual.widgets import Static

from dashboard.analysis import (
    EMA_FAST,
    EMA_SLOW,
    MIN_HISTORY,
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    ema,
    ema_gap_percent,
    macd,
    rsi,
    technical_signal,
)
from dashboard.config import ASSET_NAMES, ASSET_TICKERS
from dashboard.logos import LOGO_LINES, asset_accent, logo_lines
from dashboard.watchlist import AssetSpec, MAX_NAME_LENGTH, MAX_TICKER_LENGTH

# Sparkline characters from lowest to highest
_SPARKLINE_CHARS = "▁▂▃▄▅▆▇█"

# Palette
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
COMPACT_CARD_HEADER_WIDTH = 16
COMFORTABLE_CARD_HEADER_WIDTH = 26

SIGNAL_COLORS = {
    SIGNAL_BUY: COLOR_UP,
    SIGNAL_SELL: COLOR_DOWN,
    SIGNAL_HOLD: COLOR_FLAT,
}


def format_price(price: Optional[float]) -> str:
    if price is None:
        return "N/D"
    return f"${price:,.2f}"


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
    if quote is None:
        return "○", COLOR_MUTED, ""
    if quote.error and quote.price is None:
        return "○", COLOR_OFFLINE, " offline"
    if quote.error:
        return "◐", COLOR_STALE, " stale"
    return "●", COLOR_LIVE, ""


def build_card_lines(
    key: str,
    quote,
    history: list[float],
    *,
    compact: bool = False,
    spec: Optional[AssetSpec] = None,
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

    price = quote.price if quote is not None else None
    line1 = Text(format_price(price), style=f"bold {COLOR_TEXT}")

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
    if compact:
        # Tight width: percent without its own arrow (colour and sign carry
        # direction), no text tag (the status dot already shows it), so the
        # full signal fits in 16 characters beside the logo at 104 columns.
        line2.append(
            format_percent_only(percent), style=f"bold {change_color(percent)}"
        )
        if signal is not None:
            line2.append(" ")
            line2.append(
                f"{signal.icon} {signal.label}",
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
                f"{signal.icon} {signal.label}",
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
    else:
        spark = render_sparkline(history, width=SPARKLINE_WIDTH)
        line3 = Text(spark, style=spark_color(history))

    return [line0, line1, line2, line3]


def build_card_text(
    key: str,
    quote,
    history: list[float],
    *,
    compact: bool = False,
    spec: Optional[AssetSpec] = None,
) -> Text:
    """Compose the full card renderable: pixel logo + text lines side by side."""
    text_lines = build_card_lines(key, quote, history, compact=compact, spec=spec)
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
    "asset": 17,
    "price": 12,
    "percent": 8,
    "signal": 7,
    "rsi": 5,
    "ema": 8,
    "macd": 8,
    "vol": 7,
    "spark": 14,
    "source": 9,
    "updated": 8,
    "status": 7,
}
PRO_COLUMN_HEADERS = {
    "asset": "ASSET",
    "price": "PRICE",
    "percent": "24H %",
    "signal": "SIGNAL",
    "rsi": "RSI",
    "ema": "EMA GAP",
    "macd": "MACD",
    "vol": "VOL",
    "spark": "TREND",
    "source": "SOURCE",
    "updated": "UPDATED",
    "status": "STATUS",
}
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


def _quote_status(quote) -> tuple[str, str]:
    """Return (status word, colour) for the professional table."""
    if quote is None:
        return "—", COLOR_MUTED
    if quote.is_offline:
        return "offline", COLOR_OFFLINE
    if quote.is_stale:
        return "stale", COLOR_STALE
    if quote.is_live:
        return "live", COLOR_LIVE
    return "—", COLOR_MUTED


def build_table_header(columns: tuple[str, ...], widths: tuple[int, ...]) -> Text:
    """Build the column header line; all value columns align right."""
    header = Text()
    style = f"bold {COLOR_MUTED}"
    for i, (column, width) in enumerate(zip(columns, widths)):
        if i:
            header.append("  ")
        if column == "asset":
            _append_cell(header, "  " + PRO_COLUMN_HEADERS[column], width, "left", style)
        else:
            _append_cell(header, PRO_COLUMN_HEADERS[column], width, "right", style)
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
            _append_cell(row, format_price(price), width, "right", f"bold {COLOR_TEXT}")
        elif column == "percent":
            _append_cell(
                row,
                format_percent_only(percent),
                width,
                "right",
                f"bold {change_color(percent)}",
            )
        elif column == "signal":
            if signal is None:
                _append_cell(row, "—", width, "right", COLOR_MUTED)
            else:
                _append_cell(
                    row, signal.label, width, "right", f"bold {SIGNAL_COLORS[signal.label]}"
                )
        elif column == "rsi":
            text = f"{rsi_value:.1f}" if rsi_value is not None else "—"
            _append_cell(row, text, width, "right", COLOR_TEXT)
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
            text, color = _quote_status(quote)
            _append_cell(row, text, width, "right", color)
    return row


def _dash_price(value: Optional[float]) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return f"${value:,.2f}"


def _signed_number(value: Optional[float]) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if abs(value) >= 1:
        return f"{value:+,.2f}"
    return f"{value:+.4f}"


def _detail_is_crypto(data) -> bool:
    spec = getattr(data, "spec", None)
    if spec is not None:
        return spec.kind == "crypto"
    quote = getattr(data, "quote", None)
    return quote is not None and quote.source == "coingecko"


def _detail_spark_width(width: int, suffix: str) -> int:
    """Long sparkline width clamped to 40–60 columns when space allows."""
    available = width - len(suffix) - 1
    return max(40, min(60, available))


def build_detail_text(data, width: int) -> Text:
    """Render the fixed 10-line asset detail panel for the given width."""
    width = max(1, int(width))
    spec = getattr(data, "spec", None)
    quote = getattr(data, "quote", None)
    bars = list(getattr(data, "bars", ()) or ())
    indicators = getattr(data, "indicators", None)
    closes = [bar.close for bar in bars]

    if spec is not None:
        key = spec.key
        ticker, name = _display_metadata(key, spec)
    elif quote is not None:
        key = (quote.symbol or "").lower()
        ticker = quote.symbol or "—"
        name = quote.name or ticker
    else:
        key, ticker, name = "", "—", ""
    accent = asset_accent(key) if key else COLOR_TEXT

    # 1. Header: asset bar/ticker/name, source, status, updated time
    header = Text()
    header.append("▌ ", style=accent)
    header.append(ticker, style=f"bold {accent}")
    if name and name != ticker:
        header.append(f" {name}", style=accent)
    source_label = "—"
    if quote is not None and quote.source:
        source_label = PRO_SOURCE_LABELS.get(quote.source, quote.source)
    status_text, status_color = _quote_status(quote)
    updated_text = format_updated_at(
        quote.updated_at if quote is not None else None
    )
    header.append(" · ", style=COLOR_MUTED)
    header.append(source_label, style=COLOR_MUTED)
    header.append(" · ", style=COLOR_MUTED)
    header.append(status_text, style=status_color)
    header.append(" · ", style=COLOR_MUTED)
    header.append(updated_text, style=COLOR_MUTED)

    # 2. Price and 24h change (absolute when available)
    price = quote.price if quote is not None else None
    percent = quote.change_percent_24h if quote is not None else None
    change_abs = quote.change_24h if quote is not None else None
    price_line = Text()
    price_line.append("Preço ", style=COLOR_MUTED)
    price_line.append(_dash_price(price), style=f"bold {COLOR_TEXT}")
    price_line.append(" · 24h ", style=COLOR_MUTED)
    if percent is None:
        price_line.append("—", style=COLOR_MUTED)
    else:
        change_text = format_percent_only(percent)
        if change_abs is not None and math.isfinite(change_abs):
            change_text += f" ({change_abs:+,.2f})"
        price_line.append(
            change_text, style=f"bold {change_color(percent)}"
        )

    # 3. Signal word + score + reasons (RSI/EMA/momentum/trend)
    signal_line = Text()
    signal = indicators.signal if indicators is not None else None
    if signal is None:
        signal_line.append("Sinal ", style=COLOR_MUTED)
        signal_line.append("—", style=COLOR_MUTED)
    else:
        signal_line.append("Sinal ", style=COLOR_MUTED)
        signal_line.append(
            f"{signal.icon} {signal.label}",
            style=f"bold {SIGNAL_COLORS[signal.label]}",
        )
        signal_line.append(f" ({signal.score:+d})", style=COLOR_TEXT)
        if signal.reasons:
            signal_line.append(
                " · " + " · ".join(signal.reasons), style=COLOR_MUTED
            )

    # 4. RSI(14), EMA(9), EMA(21), EMA GAP
    rsi_value = indicators.rsi if indicators is not None else None
    rsi_text = (
        f"{rsi_value:.1f}"
        if rsi_value is not None and math.isfinite(rsi_value)
        else "—"
    )
    ema_fast_text = "—"
    ema_slow_text = "—"
    if len(closes) >= MIN_HISTORY:
        ema_fast_text = _dash_price(ema(closes, EMA_FAST))
        ema_slow_text = _dash_price(ema(closes, EMA_SLOW))
    gap_value = indicators.ema_gap if indicators is not None else None
    averages_line = Text()
    averages_line.append("RSI(14) ", style=COLOR_MUTED)
    averages_line.append(rsi_text, style=COLOR_TEXT)
    averages_line.append(" · EMA(9) ", style=COLOR_MUTED)
    averages_line.append(ema_fast_text, style=COLOR_TEXT)
    averages_line.append(" · EMA(21) ", style=COLOR_MUTED)
    averages_line.append(ema_slow_text, style=COLOR_TEXT)
    averages_line.append(" · GAP ", style=COLOR_MUTED)
    averages_line.append(
        format_percent_only(gap_value), style=f"bold {change_color(gap_value)}"
    )

    # 5. MACD line, signal and histogram (absolute and %)
    macd_line = Text()
    macd_result = indicators.macd if indicators is not None else None
    macd_line.append("MACD ", style=COLOR_MUTED)
    macd_line.append(_signed_number(macd_result.macd if macd_result else None), style=COLOR_TEXT)
    macd_line.append(" · sinal ", style=COLOR_MUTED)
    macd_line.append(_signed_number(macd_result.signal if macd_result else None), style=COLOR_TEXT)
    macd_line.append(" · hist ", style=COLOR_MUTED)
    macd_line.append(_signed_number(macd_result.histogram if macd_result else None), style=COLOR_TEXT)
    macd_line.append(" (", style=COLOR_MUTED)
    macd_line.append(
        format_percent_only(macd_result.histogram_pct if macd_result else None),
        style=COLOR_TEXT,
    )
    macd_line.append(")", style=COLOR_MUTED)

    # 6. Bollinger mid/upper/lower
    bollinger_line = Text()
    bollinger = indicators.bollinger if indicators is not None else None
    bollinger_line.append("Bollinger mid ", style=COLOR_MUTED)
    bollinger_line.append(_dash_price(bollinger.mid if bollinger else None), style=COLOR_TEXT)
    bollinger_line.append(" · upper ", style=COLOR_MUTED)
    bollinger_line.append(_dash_price(bollinger.upper if bollinger else None), style=COLOR_TEXT)
    bollinger_line.append(" · lower ", style=COLOR_MUTED)
    bollinger_line.append(_dash_price(bollinger.lower if bollinger else None), style=COLOR_TEXT)

    # 7. ATR% (or ATR% (proxy)) and source-aware volume
    is_crypto = _detail_is_crypto(data)
    atr_line = Text()
    atr_result = indicators.atr if indicators is not None else None
    atr_label = "ATR%"
    if atr_result is not None and atr_result.is_proxy:
        atr_label = "ATR% (proxy)"
    atr_line.append(atr_label + " ", style=COLOR_MUTED)
    atr_line.append(
        f"{atr_result.value_percent:.2f}%" if atr_result is not None else "—",
        style=COLOR_TEXT,
    )
    volume_label = "Vol. 24h" if is_crypto else "Vol. dia"
    atr_line.append(f" · {volume_label} ", style=COLOR_MUTED)
    atr_line.append(
        format_volume(quote.volume if quote is not None else None),
        style=COLOR_TEXT,
    )

    # 8. Source-aware high/low range
    range_label = "Máx/Mín 24h" if is_crypto else "Máx/Mín dia"
    high = quote.day_high if quote is not None else None
    low = quote.day_low if quote is not None else None
    range_line = Text()
    range_line.append(f"{range_label} ", style=COLOR_MUTED)
    range_line.append(
        f"{_dash_price(high)} / {_dash_price(low)}", style=COLOR_TEXT
    )

    # 9. Long sparkline from up to 60 bars + min/max
    min_price = min(closes) if closes else None
    max_price = max(closes) if closes else None
    suffix = (
        f"  min {_dash_price(min_price)} · max {_dash_price(max_price)}"
    )
    spark_width = _detail_spark_width(width, suffix)
    spark_line = Text(
        render_sparkline(closes, width=spark_width),
        style=spark_color(closes),
    )
    spark_line.append(suffix, style=COLOR_MUTED)

    # 10. Muted informational note
    note = Text("not financial advice", style=f"italic {COLOR_MUTED}")

    lines = [
        header,
        price_line,
        signal_line,
        averages_line,
        macd_line,
        bollinger_line,
        atr_line,
        range_line,
        spark_line,
        note,
    ]
    detail = Text()
    for index, line in enumerate(lines):
        if index:
            detail.append("\n")
        line.truncate(width)
        detail.append_text(line)
    return detail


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

    def update_quote(self, quote, history: list[float]) -> None:
        """Update the card with the latest quote and price history."""
        self.update(
            build_card_text(
                self.key, quote, history, compact=self.compact, spec=self.spec
            )
        )
        if not self.compact:
            self.border_subtitle = format_updated_at(
                quote.updated_at if quote is not None else None
            )
