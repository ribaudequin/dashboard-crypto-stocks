"""Reusable widgets for the dashboard UI."""

from datetime import datetime
from typing import Optional

from dashboard.models import Quote
from dashboard.config import NEON_GREEN, NEON_PINK, NEON_YELLOW

# Sparkline characters from lowest to highest
_SPARKLINE_CHARS = "▁▂▃▄▅▆▇█"


def format_price(price: Optional[float]) -> str:
    if price is None:
        return "N/D"
    return f"${price:,.2f}"


def format_change(change: Optional[float], percent: Optional[float]) -> str:
    if change is None or percent is None:
        return "—"
    sign = "+" if change >= 0 else ""
    return f"{sign}{change:,.2f} ({sign}{percent:.2f}%)"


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


def render_sparkline(prices: list[float], width: int = 20) -> str:
    """Render a unicode sparkline from a list of prices.

    Returns a string of sparkline characters scaled to the given width.
    Empty or single-value history returns a flat line.
    """
    if not prices or len(prices) < 2:
        return "▁" * width

    # Take the last `width` samples
    sample = prices[-width:]
    if len(sample) < width:
        # Pad left with the first value if we have fewer samples than width
        sample = [sample[0]] * (width - len(sample)) + sample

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
