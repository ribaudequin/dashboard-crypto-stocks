"""Textual App entry point."""

import asyncio
import logging

from textual.app import App, ComposeResult
from textual.binding import Binding

from dashboard.screens import DashboardScreen
from dashboard.service import DashboardService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


class DashboardApp(App):
    """Main dashboard application."""

    TITLE = "Crypto & Stocks Terminal"
    SUB_TITLE = "Live market dashboard"

    BINDINGS = [
        Binding("r", "refresh", "Refresh", show=True),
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

    def action_quit(self) -> None:
        """Quit the application via keybinding 'q'."""
        self.exit()


def run() -> None:
    app = DashboardApp()
    app.run()
