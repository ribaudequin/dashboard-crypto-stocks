"""Main dashboard screen layout."""

import asyncio
import time
from typing import Optional

from textual.app import ComposeResult
from textual.containers import Container
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Label, Static

from dashboard.service import DashboardService
from dashboard.widgets import (
    change_style,
    format_change,
    format_price,
    format_updated_at,
    render_sparkline,
    sparkline_style,
)

CRYPTO_IDS = ["bitcoin", "ethereum", "solana", "zcash"]
STOCK_SYMBOLS = [
    "AMD", "ANT", "NVDA", "TSLA", "META", "SPCX", "AAPL", "IBM", "GOOGL",
]

# Minimal terminal width for the full 5-column layout
MIN_FULL_WIDTH = 100


class DashboardScreen(Screen):
    """Main dashboard screen with crypto and stocks panels."""

    CSS_PATH = "styles.css"

    def __init__(self, service: DashboardService) -> None:
        super().__init__()
        self._service = service
        self._crypto_table: Optional[DataTable] = None
        self._stocks_table: Optional[DataTable] = None
        self._status: Optional[Static] = None
        self._refresh_task: Optional[asyncio.Task] = None
        self._full_width = True  # start optimistic; corrected on first resize

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Container(
            Label("CRYPTOCURRENCIES", id="crypto-title"),
            DataTable(id="crypto-table"),
            Label("STOCKS (NASDAQ)", id="stocks-table"),
            DataTable(id="stocks-table"),
            id="main-container",
        )
        yield Static(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        self._crypto_table = self.query_one("#crypto-table", DataTable)
        self._stocks_table = self.query_one("#stocks-table", DataTable)
        self._status = self.query_one("#status-bar", Static)

        self._apply_columns()
        self._populate_tables()
        self._update_status()

        # Start auto-refresh loop (60 seconds)
        await self._service.start_auto_refresh(interval_seconds=60.0)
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

    def on_resize(self) -> None:
        """React to terminal resize: switch column layout if too narrow."""
        self._apply_columns()
        self._populate_tables()

    def _apply_columns(self) -> None:
        """Set table columns based on current terminal width."""
        width = self.size.width
        full = width >= MIN_FULL_WIDTH

        if full == self._full_width:
            return  # no change needed

        self._full_width = full

        if self._crypto_table is None or self._stocks_table is None:
            return

        if full:
            crypto_cols = ["Symbol", "Price", "24h Change", "Sparkline", "Updated"]
            stocks_cols = ["Symbol", "Price", "24h Change", "Sparkline", "Updated"]
        else:
            crypto_cols = ["Symbol", "Price", "24h Change"]
            stocks_cols = ["Symbol", "Price", "24h Change"]

        self._crypto_table.columns = crypto_cols
        self._stocks_table.columns = stocks_cols

    async def _auto_refresh_loop(self) -> None:
        """Background task that refreshes data and redraws tables every 60s."""
        while True:
            await asyncio.sleep(60.0)
            await self._service.refresh_all()
            self._populate_tables()
            self._update_status()
            self.refresh()

    def _populate_tables(self) -> None:
        if self._crypto_table is None or self._stocks_table is None:
            return

        quotes = self._service.all_quotes()
        full = self._full_width

        # Crypto — green neon theme
        self._crypto_table.clear()
        for cid in CRYPTO_IDS:
            q = quotes.get(cid)
            row = self._quote_row(q, cid, full=full)
            self._crypto_table.add_row(*row, key=cid)

        # Stocks — blue neon theme
        self._stocks_table.clear()
        for symbol in STOCK_SYMBOLS:
            q = quotes.get(symbol)
            row = self._quote_row(q, symbol, full=full)
            self._stocks_table.add_row(*row, key=symbol)

    def _quote_row(
        self,
        quote,
        key: str,
        *,
        full: bool,
    ) -> tuple[str, ...]:
        if quote is None:
            spark = "▁" * 20 if full else ""
            return ("—", "N/D", "—", *([spark] if full else []), "—")

        style_class = change_style(quote.change_24h)
        change_text = f"[{style_class}]{format_change(quote.change_24h, quote.change_percent_24h)}[/]"

        if full:
            history = self._service.get_price_history(key, n=20)
            spark = render_sparkline(history, width=20)
            spark_style = sparkline_style(history)
            return (
                quote.symbol,
                format_price(quote.price),
                change_text,
                f"[{spark_style}]{spark}[/]",
                format_updated_at(quote.updated_at),
            )
        else:
            return (quote.symbol, format_price(quote.price), change_text)

    def _update_status(self) -> None:
        if self._status is None:
            return
        if self._service.is_cycle_in_progress():
            self._status.update("Refreshing data...")
        else:
            last = self._service.last_cycle_start()
            if last is None:
                self._status.update("Idle — press r to refresh")
            else:
                elapsed = time.monotonic() - last
                self._status.update(f"Last update {elapsed:.0f}s ago — press r to refresh")

    def action_refresh(self) -> None:
        """Trigger a manual refresh."""
        self._service.refresh_all()
        self._populate_tables()
        self._update_status()
