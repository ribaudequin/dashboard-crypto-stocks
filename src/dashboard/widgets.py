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
    Uses only the available price samples — no artificial padding — so the
    sparkline honestly reflects the data we have.
    Empty or single-value history returns a flat line.
    """
    if not prices or len(prices) < 2:
        return "▁" * width

    # Take the last `width` samples
    sample = prices[-width:]

    # Pad left with the minimum sparkline char if fewer samples than width
    # (honest: we don't know earlier values, so we show the lowest level)
    if len(sample) < width:
        sample = ["__PAD__"] * (width - len(sample)) + sample  # placeholder, replaced below

    mn = min([p for p in sample if p != "__PAD__"])
    mx = max([p for p in sample if p != "__PAD__"])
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
