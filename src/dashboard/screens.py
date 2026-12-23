"""Main dashboard screen layout."""

from textual.app import ComposeResult
from textual.containers import Container, Vertical
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Label, Static

from dashboard.service import DashboardService
from dashboard.widgets import change_style, format_change, format_price, format_updated_at


class DashboardScreen(Screen):
    """Main dashboard screen with crypto and stocks panels."""

    CSS_PATH = "styles.css"

    def __init__(self, service: DashboardService) -> None:
        super().__init__()
        self._service = service
        self._crypto_table: Optional[DataTable] = None
        self._stocks_table: Optional[DataTable] = None
        self._status: Optional[Static] = None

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

    def on_mount(self) -> None:
        self._crypto_table = self.query_one("#crypto-table", DataTable)
        self._stocks_table = self.query_one("#stocks-table", DataTable)
        self._status = self.query_one("#status-bar", Static)

        self._crypto_table.add_columns("Symbol", "Price", "24h Change", "Updated")
        self._stocks_table.add_columns("Symbol", "Price", "24h Change", "Updated")

        self._populate_tables()
        self._update_status()

    def _populate_tables(self) -> None:
        if self._crypto_table is None or self._stocks_table is None:
            return

        quotes = self._service.all_quotes()

        # Crypto
        crypto_ids = ["bitcoin", "ethereum", "solana", "zcash"]
        self._crypto_table.clear()
        for cid in crypto_ids:
            q = quotes.get(cid)
            row = self._quote_row(q)
            self._crypto_table.add_row(*row)

        # Stocks
        stock_symbols = [
            "AMD", "ANT", "NVDA", "TSLA", "META", "SPCX", "AAPL", "IBM", "GOOGL",
        ]
        self._stocks_table.clear()
        for symbol in stock_symbols:
            q = quotes.get(symbol)
            row = self._quote_row(q)
            self._stocks_table.add_row(*row)

    def _quote_row(self, quote) -> tuple[str, str, str, str]:
        if quote is None:
            return ("—", "N/D", "—", "—")
        style_class = change_style(quote.change_24h)
        return (
            quote.symbol,
            format_price(quote.price),
            f"[{style_class}]{format_change(quote.change_24h, quote.change_percent_24h)}[/]",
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
                import time
                elapsed = time.monotonic() - last
                self._status.update(f"Last update {elapsed:.0f}s ago — press r to refresh")

    def action_refresh(self) -> None:
        """Trigger a manual refresh."""
        self._service.refresh_all()
        self._populate_tables()
        self._update_status()
