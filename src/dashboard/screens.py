"""Main dashboard screen layout."""

import asyncio
import logging
import time
from typing import Optional

from textual.app import ComposeResult
from textual.containers import Container
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Label, Static

from dashboard.service import DashboardService
from dashboard.widgets import (
    asset_symbol,
    change_style,
    format_change,
    format_price,
    format_percent_only,
    format_updated_at,
    render_sparkline,
    sparkline_style,
)

CRYPTO_IDS = ["bitcoin", "ethereum", "solana", "zcash"]
STOCK_SYMBOLS = [
    "AMD", "ANT", "NVDA", "TSLA", "META", "SPCX", "AAPL", "IBM", "GOOGL",
]

logger = logging.getLogger(__name__)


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

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Container(
            Label("CRYPTOCURRENCIES", id="crypto-title"),
            DataTable(id="crypto-table"),
            Label("STOCKS (NASDAQ)", id="stocks-title"),
            DataTable(id="stocks-table"),
            id="main-container",
        )
        yield Static(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        self._crypto_table = self.query_one("#crypto-table", DataTable)
        self._stocks_table = self.query_one("#stocks-table", DataTable)
        self._status = self.query_one("#status-bar", Static)

        self._crypto_table.add_columns("Symbol", "Price", "24h Change", "Sparkline", "Updated")
        self._stocks_table.add_columns("Symbol", "Price", "24h Change", "Sparkline", "Updated")

        self._populate_tables()
        self._update_status()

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
        """Background task that refreshes data and redraws tables every 60s."""
        while True:
            await asyncio.sleep(60.0)
            logger.info("Auto-refresh cycle starting")
            await self._service.refresh_all()
            self._populate_tables()
            self._update_status()
            self.refresh()

    def _populate_tables(self) -> None:
        if self._crypto_table is None or self._stocks_table is None:
            return

        quotes = self._service.all_quotes()

        # Crypto — green neon theme
        self._crypto_table.clear()
        for cid in CRYPTO_IDS:
            q = quotes.get(cid)
            row = self._quote_row(q, cid, is_crypto=True)
            self._crypto_table.add_row(*row, key=cid)

        # Stocks — blue neon theme
        self._stocks_table.clear()
        for symbol in STOCK_SYMBOLS:
            q = quotes.get(symbol)
            row = self._quote_row(q, symbol, is_crypto=False)
            self._stocks_table.add_row(*row, key=symbol)

    def _quote_row(
        self,
        quote,
        key: str,
        *,
        is_crypto: bool,
    ) -> tuple[str, str, str, str, str]:
        symbol_icon = asset_symbol(key)

        if quote is None:
            return (symbol_icon, "N/D", "—", "▁" * 20, "—")

        style_class = change_style(quote.change_percent_24h)
        change_text = f"[{style_class}]{format_percent_only(quote.change_percent_24h)}[/]"

        history = self._service.get_price_history(key, n=20)
        spark = render_sparkline(history, width=20)
        spark_style = sparkline_style(history)

        return (
            f"{symbol_icon} {key.upper() if is_crypto else key}",
            format_price(quote.price),
            change_text,
            f"[{spark_style}]{spark}[/]",
            format_updated_at(quote.updated_at),
        )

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

    async def action_refresh(self) -> None:
        """Trigger a manual refresh."""
        logger.info("Manual refresh triggered")
        await self._service.refresh_all()
        self._populate_tables()
        self._update_status()

    def action_quit(self) -> None:
        """Quit the application."""
        self.app.exit()
