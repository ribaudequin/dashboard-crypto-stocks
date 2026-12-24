"""Main dashboard screen layout."""

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Static

from dashboard.config import REFRESH_INTERVAL_SECONDS
from dashboard.service import DashboardService
from dashboard.watchlist import AssetSpec, Watchlist, default_watchlist, load_watchlist
from dashboard.widgets import (
    AssetCard,
    AssetRow,
    build_table_header,
    countdown_seconds,
    pro_column_widths,
    pro_columns_for_width,
)


COLOR_ACCENT = "#22d3ee"
COLOR_STOCKS = "#38bdf8"
COLOR_MUTED = "#94a3b8"
COLOR_TEXT = "#e2e8f0"
COLOR_UP = "#00ffa3"
COLOR_WARN = "#ffd166"

# Minimum terminal width needed for three compact cards per row
COMPACT_THREE_COLUMN_MIN_WIDTH = 104

# Layout modes, cycled with the 'c' key; the first one is the default
LAYOUT_PROFESSIONAL = "professional"
LAYOUT_COMPACT = "compact"
LAYOUT_ICONS = "comfortable"
LAYOUT_CYCLE = (LAYOUT_PROFESSIONAL, LAYOUT_COMPACT, LAYOUT_ICONS)
LAYOUT_NOTIFICATIONS = {
    LAYOUT_PROFESSIONAL: "Professional table layout",
    LAYOUT_COMPACT: "Compact layout — all cards on one screen",
    LAYOUT_ICONS: "Icon cards layout",
}

logger = logging.getLogger(__name__)


def _section_title(label: str, accent: str, count: int, *, plain: bool = False) -> Text:
    title = Text()
    if not plain:
        title.append("▰▰ ", style=accent)
    title.append(label, style=f"bold {accent}")
    title.append(f"   {count} assets", style=COLOR_MUTED)
    return title


class DashboardScreen(Screen):
    """Main dashboard screen for crypto and stocks.

    Three layouts are available, cycled with the 'c' key:
    - professional (default): single-line table without logos or icons; coloured
      asset bar and name, price, 24h change, signal, RSI, sparkline and metadata
    - compact: three columns when wide enough, short cards with accent bar
      (no full border), so all 13 assets fit on one screen
    - icons: two-column tall rounded cards with 8-bit pixel logos
    """

    CSS_PATH = "styles.css"

    def __init__(
        self,
        service: DashboardService,
        watchlist_path: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._watchlist_path = watchlist_path
        self._watchlist_error_shown = False
        self._cards: dict[str, object] = {}
        self._clock: Optional[Static] = None
        self._status: Optional[Static] = None
        self._refresh_task: Optional[asyncio.Task] = None
        self._layout = LAYOUT_PROFESSIONAL
        self._pro_columns: tuple[str, ...] = ()
        self._pro_widths: tuple[int, ...] = ()
        self._cols = 2
        self._rebuild_lock = asyncio.Lock()
        self._last_toast_cycle_id: Optional[int] = None

    def _watchlist(self) -> Watchlist:
        """Return the service watchlist, or built-in defaults for lightweight fakes."""
        watchlist = getattr(self._service, "watchlist", None)
        return watchlist if isinstance(watchlist, Watchlist) else default_watchlist()

    def compose(self) -> ComposeResult:
        watchlist = self._watchlist()
        yield Horizontal(
            Static(
                Text("CRYPTO & STOCKS TERMINAL", style=f"bold {COLOR_ACCENT}"),
                id="app-title",
            ),
            Static(id="clock"),
            id="top-bar",
        )
        with ScrollableContainer(id="board"):
            yield Static(
                _section_title("CRYPTOCURRENCIES", COLOR_ACCENT, len(watchlist.crypto), plain=True),
                classes="section-title",
                id="crypto-title",
            )
            yield Vertical(id="crypto-section")
            yield Static(
                _section_title("STOCKS · NASDAQ", COLOR_STOCKS, len(watchlist.stocks), plain=True),
                classes="section-title",
                id="stocks-title",
            )
            yield Vertical(id="stocks-section")
        yield Static(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        self._clock = self.query_one("#clock", Static)
        self._status = self.query_one("#status-bar", Static)

        self._update_mode_texts()
        await self._request_rebuild()
        self._update_clock()
        self._update_status()
        watchlist = self._watchlist()
        if watchlist.error and not self._watchlist_error_shown:
            self._watchlist_error_shown = True
            self.notify(f"Watchlist: {watchlist.error}", severity="error", timeout=5)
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

    async def on_resize(self, event) -> None:
        """Rebuild rows when the active layout's column set changes."""
        if not self._cards:
            return
        width = getattr(event, "size", self.size).width
        if self._layout == LAYOUT_PROFESSIONAL:
            columns = pro_columns_for_width(width)
            widths = pro_column_widths(columns, width - 4)
            if columns != self._pro_columns or widths != self._pro_widths:
                await self._request_rebuild()
        elif self._layout == LAYOUT_COMPACT and self._columns(width) != self._cols:
            await self._request_rebuild()

    async def _auto_refresh_loop(self) -> None:
        """Fetch on startup (loads history) and refresh cards every 60s."""
        while True:
            logger.info("Auto-refresh cycle starting")
            await self._service.refresh_all()
            self._populate_assets()
            self._update_status()
            self._update_clock()
            await asyncio.sleep(float(REFRESH_INTERVAL_SECONDS))

    def _tick(self) -> None:
        self._update_clock()
        self._update_status()

    def _columns(self, width: Optional[int] = None) -> int:
        """Number of compact card columns for the terminal width."""
        available = width if width is not None else self.size.width
        return 3 if available >= COMPACT_THREE_COLUMN_MIN_WIDTH else 2

    def _card_row(self, specs: list[AssetSpec], *, is_crypto: bool, compact: bool) -> Horizontal:
        cards: list = [
            AssetCard(spec.key, is_crypto=is_crypto, compact=compact, spec=spec)
            for spec in specs
        ]
        while len(cards) < self._cols:
            cards.append(
                Static(classes="card-spacer compact" if compact else "card-spacer")
            )
        classes = "card-row compact" if compact else "card-row"
        return Horizontal(*cards, classes=classes)

    async def _request_rebuild(self) -> None:
        """Serialise layout rebuilds triggered by toggles or resizes."""
        async with self._rebuild_lock:
            await self._rebuild_layout()

    async def _rebuild_layout(self) -> None:
        """Rebuild the table rows or card rows for the active layout."""
        compact = self._layout == LAYOUT_COMPACT
        if compact:
            self._cols = self._columns()
        elif self._layout == LAYOUT_ICONS:
            self._cols = 2
        if self._layout == LAYOUT_PROFESSIONAL:
            self._pro_columns = pro_columns_for_width(self.size.width)
            self._pro_widths = pro_column_widths(self._pro_columns, self.size.width - 4)

        watchlist = self._watchlist()
        sections = (
            ("crypto-section", watchlist.crypto, True),
            ("stocks-section", watchlist.stocks, False),
        )
        for section_id, specs, is_crypto in sections:
            section = self.query_one(f"#{section_id}", Vertical)
            await section.remove_children()
            if self._layout == LAYOUT_PROFESSIONAL:
                children: list = [
                    Static(
                        build_table_header(self._pro_columns, self._pro_widths),
                        classes="pro-header",
                    )
                ]
                children.extend(
                    AssetRow(
                        spec.key,
                        is_crypto=is_crypto,
                        columns=self._pro_columns,
                        widths=self._pro_widths,
                        spec=spec,
                    )
                    for spec in specs
                )
            else:
                children = [
                    self._card_row(specs[i:i + self._cols], is_crypto=is_crypto, compact=compact)
                    for i in range(0, len(specs), self._cols)
                ]
            await section.mount_all(children)

        cards: dict[str, object] = {}
        if self._layout == LAYOUT_PROFESSIONAL:
            for row in self.query(AssetRow):
                cards[row.key] = row
        else:
            for card in self.query(AssetCard):
                cards[card.key] = card
        self._cards = cards
        self._populate_assets()

    def _populate_assets(self) -> None:
        quotes = self._service.all_quotes()
        alerted = set(getattr(self._service, "alerted_assets", None) or ())
        for key, card in self._cards.items():
            history = self._service.get_price_history(key)
            card.update_quote(quotes.get(key), history)
            if hasattr(card, "set_class"):
                card.set_class(key in alerted, "alert")
        self._maybe_show_alert_toast()

    def _maybe_show_alert_toast(self) -> None:
        """Show one toast per evaluated cycle that produced alerts (render only)."""
        alerts = list(getattr(self._service, "last_cycle_alerts", None) or ())
        if not alerts:
            return
        cycle_id = int(getattr(self._service, "last_alert_cycle_id", 0) or 0)
        if (
            self._last_toast_cycle_id is not None
            and cycle_id <= self._last_toast_cycle_id
        ):
            return
        self._last_toast_cycle_id = cycle_id
        lines = [
            str(getattr(alert, "message", alert)) for alert in alerts[:5]
        ]
        self.notify(
            "\n".join(lines),
            title=f"{len(alerts)} alerta(s)",
            severity="warning",
            timeout=6,
        )

    def _update_mode_texts(self) -> None:
        """Titles reflect the active layout (no decorative icons in table mode)."""
        plain = self._layout == LAYOUT_PROFESSIONAL
        title = self.query_one("#app-title", Static)
        title.update(
            Text(
                "CRYPTO & STOCKS TERMINAL" if plain else "◈ CRYPTO & STOCKS TERMINAL",
                style=f"bold {COLOR_ACCENT}",
            )
        )
        watchlist = self._watchlist()
        crypto_title = self.query_one("#crypto-title", Static)
        crypto_title.update(
            _section_title("CRYPTOCURRENCIES", COLOR_ACCENT, len(watchlist.crypto), plain=plain)
        )
        stocks_title = self.query_one("#stocks-title", Static)
        stocks_title.update(
            _section_title("STOCKS · NASDAQ", COLOR_STOCKS, len(watchlist.stocks), plain=plain)
        )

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
            last = self._service.last_cycle_end()
            if last is None:
                status.append("idle — waiting for market data", style=COLOR_MUTED)
            else:
                elapsed = time.monotonic() - last
                remaining = countdown_seconds(elapsed, REFRESH_INTERVAL_SECONDS)
                status.append("⟳ next refresh in ", style=COLOR_MUTED)
                status.append(f"{remaining}s", style=f"bold {COLOR_TEXT}")
                status.append("   ·   last update ", style=COLOR_MUTED)
                status.append(f"{elapsed:.0f}s ago", style=f"bold {COLOR_TEXT}")
        self._status.update(status)

    async def action_refresh(self) -> None:
        """Trigger a manual refresh."""
        logger.info("Manual refresh triggered")
        self._update_status()
        await self._service.refresh_all()
        self._populate_assets()
        self._update_status()
        self._update_clock()

    async def action_reload_watchlist(self) -> None:
        """Reload watchlist.toml with 'w'; keep the previous list if invalid."""
        logger.info("Manual watchlist reload triggered")
        new_watchlist = load_watchlist(self._watchlist_path)
        if new_watchlist.error:
            logger.error("Watchlist reload rejected: %s", new_watchlist.error)
            self.notify(
                f"Watchlist: {new_watchlist.error}", severity="error", timeout=5
            )
            return
        await self._service.set_watchlist(new_watchlist)
        self._update_mode_texts()
        await self._request_rebuild()
        self._update_status()
        self.notify("Watchlist reloaded", timeout=2)

    async def action_toggle_layout(self) -> None:
        """Cycle professional table -> compact cards -> icon cards."""
        index = LAYOUT_CYCLE.index(self._layout)
        self._layout = LAYOUT_CYCLE[(index + 1) % len(LAYOUT_CYCLE)]
        self._update_mode_texts()
        await self._request_rebuild()
        self._update_status()
        self.notify(LAYOUT_NOTIFICATIONS[self._layout], timeout=2)

    def action_quit(self) -> None:
        """Quit the application."""
        self.app.exit()
