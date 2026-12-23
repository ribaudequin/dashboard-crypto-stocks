"""Reusable widgets and formatting helpers for the dashboard UI."""

import math
from datetime import datetime
from typing import Optional

from rich.text import Text
from textual.widgets import Static

from dashboard.analysis import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    technical_signal,
)
from dashboard.logos import LOGO_LINES, asset_accent, logo_lines

# Sparkline characters from lowest to highest
_SPARKLINE_CHARS = "▁▂▃▄▅▆▇█"

# Display tickers and names per asset key (lowercase keys)
ASSET_TICKERS = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "solana": "SOL",
    "zcash": "ZEC",
    "amd": "AMD",
    "ant": "ANT",
    "nvda": "NVDA",
    "tsla": "TSLA",
    "meta": "META",
    "spcx": "SPCX",
    "aapl": "AAPL",
    "ibm": "IBM",
    "googl": "GOOGL",
}

ASSET_NAMES = {
    "bitcoin": "Bitcoin",
    "ethereum": "Ethereum",
    "solana": "Solana",
    "zcash": "Zcash",
    "amd": "AMD",
    "ant": "Anthropic",
    "nvda": "NVIDIA",
    "tsla": "Tesla",
    "meta": "Meta",
    "spcx": "SpaceX",
    "aapl": "Apple",
    "ibm": "IBM",
    "googl": "Alphabet",
}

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
    if percent is None:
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
    return ASSET_TICKERS.get(normalized, key.upper())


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
) -> list[Text]:
    """Build the four text lines that sit beside an asset's logo."""
    normalized = key.strip().lower()
    accent = asset_accent(normalized)
    ticker = ticker_for(normalized)
    name = ASSET_NAMES.get(normalized, ticker)
    dot, dot_color, tag = _status_marker(quote)

    line0 = Text()
    line0.append(dot, style=dot_color)
    line0.append(" ")
    line0.append(ticker, style=f"bold {accent}")
    line0.append(f" {name}", style=COLOR_MUTED)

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
) -> Text:
    """Compose the full card renderable: pixel logo + text lines side by side."""
    text_lines = build_card_lines(key, quote, history, compact=compact)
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
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.key = key
        self.is_crypto = is_crypto
        self.compact = compact
        accent = asset_accent(key)
        if compact:
            self.add_class("compact")
        else:
            self.styles.border = ("round", accent)
            self.styles.border_title_color = accent
            self.styles.border_subtitle_color = COLOR_MUTED
            self.styles.border_subtitle_align = "right"
            self.border_title = f" {ticker_for(key)} "

    def update_quote(self, quote, history: list[float]) -> None:
        """Update the card with the latest quote and price history."""
        self.update(build_card_text(self.key, quote, history, compact=self.compact))
        if not self.compact:
            self.border_subtitle = format_updated_at(
                quote.updated_at if quote is not None else None
            )
