"""Textual App entry point."""

import logging
import os
import tempfile
from pathlib import Path

from textual.app import App
from textual.binding import Binding

from dashboard.screens import DashboardScreen
from dashboard.service import DashboardService

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def _configure_logging() -> Path:
    """Send logs to a file so they never draw over the Textual interface."""
    state_home = os.environ.get("XDG_STATE_HOME")
    base_dir = Path(state_home) if state_home else Path.home() / ".local" / "state"
    log_dir = base_dir / "dashboard-crypto-stocks"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "dashboard.log"
        handler = logging.FileHandler(log_path, encoding="utf-8")
    except OSError:
        log_path = Path(tempfile.gettempdir()) / "dashboard-crypto-stocks.log"
        handler = logging.FileHandler(log_path, encoding="utf-8")

    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=[handler], force=True)
    # httpx logs every request at INFO; keep the log file focused on our own events.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return log_path


class DashboardApp(App):
    """Main dashboard application."""

    TITLE = "Crypto & Stocks Terminal"
    SUB_TITLE = "Live market dashboard"

    BINDINGS = [
        Binding("r", "refresh", "Refresh", show=True),
        Binding("c", "toggle_layout", "Layout", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._service = DashboardService()

    async def on_mount(self) -> None:
        await self._service.start()
        await self.push_screen(DashboardScreen(self._service))

    async def on_unmount(self) -> None:
        await self._service.stop()

    async def action_refresh(self) -> None:
        """Trigger a manual refresh via keybinding 'r'."""
        screen = self.screen
        if screen is not None:
            await screen.action_refresh()

    async def action_toggle_layout(self) -> None:
        """Toggle compact/comfortable layout via keybinding 'c'."""
        screen = self.screen
        if screen is not None and hasattr(screen, "action_toggle_layout"):
            await screen.action_toggle_layout()

    def action_quit(self) -> None:
        """Quit the application via keybinding 'q'."""
        self.exit()


def run() -> None:
    _configure_logging()
    app = DashboardApp()
    app.run()
