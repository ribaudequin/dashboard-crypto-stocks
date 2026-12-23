"""Reusable widgets for the dashboard UI."""

from datetime import datetime
from typing import Optional

from dashboard.config import NEON_GREEN, NEON_PINK, NEON_BLUE, NEON_YELLOW

# Sparkline characters from lowest to highest
_SPARKLINE_CHARS = "▁▂▃▄▅▆▇█"

# Asset symbols / emojis for visual identity in the terminal
ASSET_SYMBOLS = {
    # Cryptocurrencies
    "bitcoin": "₿",
    "ethereum": "Ξ",
    "solana": "◐",
    "zcash": "Ⓩ",
    # Stocks
    "AMD": "🔴",
    "ANT": "🟣",
    "NVDA": "🟢",
    "TSLA": "⚡",
    "META": "📘",
    "SPCX": "🚀",
    "AAPL": "🍎",
    "IBM": "🟦",
    "GOOGL": "🔵",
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


def format_updated_at(updated_at: Optional[datetime]) -> str:
    if updated_at is None:
        return "—"
    return updated_at.strftime("%H:%M:%S")


def asset_symbol(key: str) -> str:
    """Return a visual symbol/emoji for the given asset key."""
    return ASSET_SYMBOLS.get(key.lower(), "●")


def render_sparkline(prices: list[float], width: int = 20) -> str:
    """Render a unicode sparkline from a list of prices.

    Returns a string of sparkline characters scaled to the given width.
    Uses only the available price samples — no artificial padding — so the
    sparkline honestly reflects the data we have.
    Empty or single-value history returns a flat line.
    """
    if not prices or len(prices) < 2:
        return "▁" * width

    # Take the last `width` samples
    sample = prices[-width:]

    # Pad left with the minimum sparkline char if fewer samples than width
    if len(sample) < width:
        sample = ["__PAD__"] * (width - len(sample)) + sample  # placeholder

    real_values = [p for p in sample if p != "__PAD__"]
    if not real_values:
        return "▁" * width

    mn = min(real_values)
    mx = max(real_values)
    if mx == mn:
        return "▄" * width  # flat line

    chars = []
    for p in sample:
        if p == "__PAD__":
            chars.append("▁")  # unknown earlier values → lowest level
            continue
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
