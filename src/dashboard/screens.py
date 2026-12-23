"""Main dashboard screen layout."""

import asyncio
import logging
import time
from datetime import datetime
from typing import Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Static

from dashboard.config import COINGECKO_CRYPTO_IDS, REFRESH_INTERVAL_SECONDS, YAHOO_STOCK_SYMBOLS
from dashboard.service import DashboardService
from dashboard.widgets import AssetCard

CRYPTO_IDS = COINGECKO_CRYPTO_IDS
STOCK_SYMBOLS = YAHOO_STOCK_SYMBOLS

COLOR_ACCENT = "#22d3ee"
COLOR_STOCKS = "#38bdf8"
COLOR_MUTED = "#64748b"
COLOR_TEXT = "#e2e8f0"
COLOR_UP = "#00ffa3"
COLOR_WARN = "#ffd166"

logger = logging.getLogger(__name__)


def _section_title(label: str, accent: str, count: int) -> Text:
    title = Text()
    title.append("▰▰ ", style=accent)
    title.append(label, style=f"bold {accent}")
    title.append(f"   {count} assets", style=COLOR_MUTED)
    return title


def _card_rows(keys: list[str], *, is_crypto: bool) -> list[Horizontal]:
    """Group assets into rows of two cards (odd row gets an empty spacer)."""
    rows: list[Horizontal] = []
    for index in range(0, len(keys), 2):
        cards = [AssetCard(key, is_crypto=is_crypto) for key in keys[index:index + 2]]
        if len(cards) == 1:
            cards.append(Static(classes="card-spacer"))
        rows.append(Horizontal(*cards, classes="card-row"))
    return rows


class DashboardScreen(Screen):
    """Main dashboard screen with crypto and stocks card grids."""

    CSS_PATH = "styles.css"

    def __init__(self, service: DashboardService) -> None:
        super().__init__()
        self._service = service
        self._cards: dict[str, AssetCard] = {}
        self._clock: Optional[Static] = None
        self._status: Optional[Static] = None
        self._refresh_task: Optional[asyncio.Task] = None

    def compose(self) -> ComposeResult:
        yield Horizontal(
            Static(
                Text("◈ CRYPTO & STOCKS TERMINAL", style=f"bold {COLOR_ACCENT}"),
                id="app-title",
            ),
            Static(id="clock"),
            id="top-bar",
        )
        with ScrollableContainer(id="board"):
            yield Static(
                _section_title("CRYPTOCURRENCIES", COLOR_ACCENT, len(CRYPTO_IDS)),
                classes="section-title",
            )
            with Vertical(classes="card-section"):
                yield from _card_rows(CRYPTO_IDS, is_crypto=True)
            yield Static(
                _section_title("STOCKS · NASDAQ", COLOR_STOCKS, len(STOCK_SYMBOLS)),
                classes="section-title",
            )
            with Vertical(classes="card-section"):
                yield from _card_rows(STOCK_SYMBOLS, is_crypto=False)
        yield Static(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        self._cards = {card.key: card for card in self.query(AssetCard)}
        self._clock = self.query_one("#clock", Static)
        self._status = self.query_one("#status-bar", Static)

        self._populate_cards()
        self._update_clock()
        self._update_status()
        self.set_interval(1.0, self._tick)
        self._refresh_task = asyncio.create_task(self._auto_refresh_loop())

    async def on_unmount(self) -> None:
        """Stop auto-refresh when the screen is unmounted."""
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            try:
                await self._refresh_task
            except asyncio.CancelledError:
                pass
        await self._service.stop_auto_refresh()

    async def _auto_refresh_loop(self) -> None:
        """Background task that refreshes data and redraws cards every 60s."""
        while True:
            await asyncio.sleep(float(REFRESH_INTERVAL_SECONDS))
            logger.info("Auto-refresh cycle starting")
            await self._service.refresh_all()
            self._populate_cards()
            self._update_status()

    def _tick(self) -> None:
        self._update_clock()
        self._update_status()

    def _populate_cards(self) -> None:
        quotes = self._service.all_quotes()
        for key, card in self._cards.items():
            history = self._service.get_price_history(key, n=20)
            card.update_quote(quotes.get(key), history)

    def _update_clock(self) -> None:
        if self._clock is None:
            return
        clock = Text()
        if self._service.is_cycle_in_progress():
            clock.append("◌ SYNCING", style=f"bold {COLOR_WARN}")
        else:
            clock.append("● LIVE", style=f"bold {COLOR_UP}")
        clock.append("  ")
        clock.append(datetime.now().strftime("%H:%M:%S"), style=f"bold {COLOR_TEXT}")
        self._clock.update(clock)

    def _update_status(self) -> None:
        if self._status is None:
            return
        status = Text()
        if self._service.is_cycle_in_progress():
            status.append("⟳ refreshing market data…", style=COLOR_WARN)
        else:
            last = self._service.last_cycle_start()
            if last is None:
                status.append("idle — press ", style=COLOR_MUTED)
                status.append("r", style=f"bold {COLOR_ACCENT}")
                status.append(" to fetch data", style=COLOR_MUTED)
            else:
                elapsed = time.monotonic() - last
                remaining = max(0, int(REFRESH_INTERVAL_SECONDS - elapsed))
                status.append("⟳ next refresh in ", style=COLOR_MUTED)
                status.append(f"{remaining}s", style=f"bold {COLOR_TEXT}")
                status.append("   ·   last cycle ", style=COLOR_MUTED)
                status.append(f"{elapsed:.0f}s ago", style=f"bold {COLOR_TEXT}")
                status.append("   ·   ", style=COLOR_MUTED)
                status.append("r", style=f"bold {COLOR_ACCENT}")
                status.append(" refresh", style=COLOR_MUTED)
        self._status.update(status)

    async def action_refresh(self) -> None:
        """Trigger a manual refresh."""
        logger.info("Manual refresh triggered")
        self._update_status()
        await self._service.refresh_all()
        self._populate_cards()
        self._update_status()
        self._update_clock()

    def action_quit(self) -> None:
        """Quit the application."""
        self.app.exit()
