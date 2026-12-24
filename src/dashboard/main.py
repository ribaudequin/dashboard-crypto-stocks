"""Textual App entry point."""

import logging
import os
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from textual.app import App
from textual.binding import Binding

from dashboard.screens import DashboardScreen
from dashboard.service import DashboardService
from dashboard.watchlist import load_watchlist

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3


def _file_handler(path: Path) -> logging.Handler:
    return RotatingFileHandler(
        path,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )


def _configure_logging() -> Optional[Path]:
    """Send logs to a rotating file so they never draw over the interface.

    Tries the state directory first, then the temp directory, and finally
    falls back to discarding logs (NullHandler) so the app always starts.
    Returns the log file path in use, or None when logging to file is disabled.
    """
    state_home = os.environ.get("XDG_STATE_HOME")
    base_dir = Path(state_home) if state_home else Path.home() / ".local" / "state"
    candidates = (
        base_dir / "dashboard-crypto-stocks" / "dashboard.log",
        Path(tempfile.gettempdir()) / "dashboard-crypto-stocks.log",
    )

    handler: logging.Handler = logging.NullHandler()
    log_path: Optional[Path] = None
    for candidate in candidates:
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            handler = _file_handler(candidate)
            log_path = candidate
            break
        except OSError:
            continue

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
        Binding("w", "reload_watchlist", "Watchlist", show=True),
        Binding("q", "quit", "Quit", show=True),
        Binding("enter", "toggle_detail", "Detail", show=True),
        Binding("escape", "close_detail", "Close", show=True),
        Binding("up", "select_previous", "Prev", show=False, priority=True),
        Binding("down", "select_next", "Next", show=False, priority=True),
        Binding("k", "select_previous", "Prev", show=False, priority=True),
        Binding("j", "select_next", "Next", show=False, priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._service = DashboardService(watchlist=load_watchlist())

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
        """Cycle table/compact/icon layouts via keybinding 'c'."""
        screen = self.screen
        if screen is not None and hasattr(screen, "action_toggle_layout"):
            await screen.action_toggle_layout()

    async def action_reload_watchlist(self) -> None:
        """Reload watchlist.toml via keybinding 'w'."""
        screen = self.screen
        if screen is not None and hasattr(screen, "action_reload_watchlist"):
            await screen.action_reload_watchlist()

    def _run_screen_action(self, action: str) -> None:
        screen = self.screen
        handler = getattr(screen, action, None) if screen is not None else None
        if callable(handler):
            handler()

    def action_select_next(self) -> None:
        """Move asset selection down via 'down' or 'j'."""
        self._run_screen_action("action_select_next")

    def action_select_previous(self) -> None:
        """Move asset selection up via 'up' or 'k'."""
        self._run_screen_action("action_select_previous")

    def action_toggle_detail(self) -> None:
        """Open or close the detail panel via Enter."""
        self._run_screen_action("action_toggle_detail")

    def action_close_detail(self) -> None:
        """Close the detail panel via Escape."""
        self._run_screen_action("action_close_detail")

    def action_quit(self) -> None:
        """Quit the application via keybinding 'q'."""
        self.exit()


def run() -> None:
    _configure_logging()
    app = DashboardApp()
    app.run()
