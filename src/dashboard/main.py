"""Textual App entry point."""

import asyncio

from textual.app import App, ComposeResult

from dashboard.screens import DashboardScreen
from dashboard.service import DashboardService


class DashboardApp(App):
    """Main dashboard application."""

    def __init__(self) -> None:
        super().__init__()
        self._service = DashboardService()

    async def on_mount(self) -> None:
        await self._service.start()
        await self.push_screen(DashboardScreen(self._service))

    async def on_unmount(self) -> None:
        await self._service.stop()


def run() -> None:
    app = DashboardApp()
    app.run()
