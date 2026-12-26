"""Textual App entry point."""

import logging
import os
import tempfile
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from textual.app import App, SystemCommand
from textual.binding import Binding, BindingsMap
from textual.widgets import Input, Select

from dashboard.i18n import (
    LANGUAGE_EN,
    LANGUAGE_PT_PT,
    configure_language,
    load_notifications_enabled,
    save_language,
    save_notifications_enabled,
    set_language,
    t,
)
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


def _with_uppercase_letters(bindings: list[Binding]) -> list[Binding]:
    """Add hidden uppercase aliases so letter shortcuts work with Caps Lock."""
    expanded: list[Binding] = []
    for binding in bindings:
        expanded.append(binding)
        if len(binding.key) == 1 and binding.key.isalpha():
            expanded.append(replace(binding, key=binding.key.upper(), show=False))
    return expanded


class DashboardApp(App):
    """Main dashboard application."""

    TITLE = "Crypto & Stocks Terminal"
    SUB_TITLE = "Live market dashboard"

    BINDINGS = _with_uppercase_letters([
        Binding("r", "refresh", "Refresh", show=True),
        Binding("c", "toggle_layout", "Layout", show=True),
        Binding("w", "reload_watchlist", "Watchlist", show=True),
        Binding("a", "open_watchlist_editor", "Editor", show=True),
        # History sits before Export/Filter so it stays visible in the 80-col footer.
        Binding("h", "toggle_alert_history", "History", show=True),
        Binding("/", "open_filter", "Filter", show=True),
        Binding("e", "export_snapshot", "Export", show=True),
        Binding("s", "cycle_sort", "Sort", show=True),
        Binding("q", "quit", "Quit", show=True),
        Binding("enter", "toggle_detail", "Detail", show=True),
        Binding("escape", "close_detail", "Close", show=True),
        Binding("t", "cycle_detail_period", "Period", show=False),
        Binding("up", "select_previous", "Prev", show=False, priority=True),
        Binding("down", "select_next", "Next", show=False, priority=True),
        Binding("k", "select_previous", "Prev", show=False, priority=True),
        Binding("j", "select_next", "Next", show=False, priority=True),
        Binding(
            "ctrl+p",
            "command_palette",
            "palette",
            show=False,
            priority=True,
        ),
    ])

    _BINDING_LABEL_KEYS = {
        "refresh": "footer_refresh",
        "toggle_layout": "footer_layout",
        "reload_watchlist": "footer_watchlist",
        "open_watchlist_editor": "footer_editor",
        "export_snapshot": "footer_export",
        "open_filter": "footer_filter",
        "cycle_sort": "footer_sort",
        "quit": "footer_quit",
        "toggle_detail": "footer_detail",
        "close_detail": "footer_close",
        "toggle_alert_history": "footer_history",
        "cycle_detail_period": "footer_period",
        "select_previous": "footer_prev",
        "select_next": "footer_next",
        "command_palette": "footer_palette",
    }

    def __init__(self) -> None:
        configure_language()
        super().__init__()
        self.title = t("app_title")
        self.sub_title = t("app_subtitle")
        self._apply_bindings()
        self._service = DashboardService(
            watchlist=load_watchlist(),
            notifications_enabled=load_notifications_enabled(),
        )

    def _apply_bindings(self) -> None:
        bindings = []
        for binding in [*App.BINDINGS, *self.BINDINGS]:
            key = self._BINDING_LABEL_KEYS.get(binding.action)
            if key is not None:
                binding = replace(binding, description=t(key))
            bindings.append(binding)
        self._bindings = BindingsMap(bindings)

    def get_system_commands(self, screen):
        """Localised command palette entries, including language selection."""
        if not self.ansi_color:
            yield SystemCommand(
                t("cmd_theme_title"),
                t("cmd_theme_help"),
                self.action_change_theme,
            )
        yield SystemCommand(
            t("cmd_add_asset_title"),
            t("cmd_add_asset_help"),
            self._open_add_asset_editor,
        )
        yield SystemCommand(
            t("cmd_edit_asset_title"),
            t("cmd_edit_asset_help"),
            self._open_edit_asset_editor,
        )
        yield SystemCommand(
            t("cmd_remove_asset_title"),
            t("cmd_remove_asset_help"),
            self._open_remove_asset_editor,
        )
        yield SystemCommand(
            t("cmd_lang_pt_title"),
            t("cmd_lang_pt_help"),
            self._select_portuguese,
        )
        yield SystemCommand(
            t("cmd_lang_en_title"),
            t("cmd_lang_en_help"),
            self._select_english,
        )
        notify_title = (
            "cmd_notify_disable_title"
            if self._service.notifications_enabled
            else "cmd_notify_enable_title"
        )
        notify_help = (
            "cmd_notify_disable_help"
            if self._service.notifications_enabled
            else "cmd_notify_enable_help"
        )
        yield SystemCommand(
            t(notify_title),
            t(notify_help),
            self.action_toggle_notifications,
        )
        yield SystemCommand(
            t("cmd_quit_title"),
            t("cmd_quit_help"),
            self.action_quit,
        )
        if screen.query("HelpPanel"):
            yield SystemCommand(
                t("cmd_hide_help_title"),
                t("cmd_hide_help_help"),
                self.action_hide_help_panel,
            )
        else:
            yield SystemCommand(
                t("cmd_show_help_title"),
                t("cmd_show_help_help"),
                self.action_show_help_panel,
            )
        if screen.maximized is not None:
            yield SystemCommand(
                t("cmd_minimize_title"),
                t("cmd_minimize_help"),
                screen.action_minimize,
            )
        elif screen.focused is not None and screen.focused.allow_maximize:
            yield SystemCommand(
                t("cmd_maximize_title"),
                t("cmd_maximize_help"),
                screen.action_maximize,
            )
        yield SystemCommand(
            t("cmd_screenshot_title"),
            t("cmd_screenshot_help"),
            self.deliver_screenshot,
        )

    async def _open_add_asset_editor(self) -> None:
        self.action_open_watchlist_editor("add")

    async def _open_edit_asset_editor(self) -> None:
        self.action_open_watchlist_editor("edit")

    async def _open_remove_asset_editor(self) -> None:
        self.action_open_watchlist_editor("remove")

    def action_open_watchlist_editor(self, action: str = "edit") -> None:
        """Open the watchlist editor modal from the command palette or 'a'."""
        screen = self.screen
        opener = getattr(screen, "open_watchlist_editor", None)
        if not callable(opener):
            return
        if isinstance(getattr(screen, "focused", None), (Input, Select)):
            return
        opener(action)

    def action_export_snapshot(self) -> None:
        """Export the current snapshot with 'e' unless an input owns focus."""
        screen = self.screen
        exporter = getattr(screen, "export_snapshot", None)
        if not callable(exporter):
            return
        if isinstance(getattr(screen, "focused", None), (Input, Select)):
            return
        exporter()

    async def _select_portuguese(self) -> None:
        await self.action_set_language(LANGUAGE_PT_PT)

    async def _select_english(self) -> None:
        await self.action_set_language(LANGUAGE_EN)

    async def action_set_language(self, language: str) -> None:
        """Switch language at runtime, save it and refresh the current screen."""
        saved_language = set_language(language)
        saved = save_language(saved_language)
        self.title = t("app_title")
        self.sub_title = t("app_subtitle")
        self._apply_bindings()
        screen = self.screen
        if screen is not None:
            refresher = getattr(screen, "refresh_language", None)
            if callable(refresher):
                await refresher()
            screen.refresh_bindings()
        self.notify(t("language_changed"), timeout=2)
        if not saved:
            self.notify(t("language_save_failed"), severity="warning", timeout=4)

    async def action_toggle_notifications(self) -> None:
        """Toggle alerts/market notifications at runtime and save the choice."""
        enabled = not self._service.notifications_enabled
        self._service.set_notifications_enabled(enabled)
        saved = save_notifications_enabled(enabled)
        self.notify(
            t("notifications_enabled" if enabled else "notifications_disabled"),
            timeout=2,
        )
        if not saved:
            self.notify(
                t("notifications_save_failed"), severity="warning", timeout=4
            )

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

    async def action_open_filter(self) -> None:
        """Open the table/card filter input via keybinding '/'."""
        screen = self.screen
        if screen is not None and hasattr(screen, "action_open_filter"):
            await screen.action_open_filter()

    async def action_cycle_sort(self) -> None:
        """Cycle table/card sort order via keybinding 's'."""
        screen = self.screen
        if screen is not None and hasattr(screen, "action_cycle_sort"):
            await screen.action_cycle_sort()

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
        """Open or close the detail view via Enter."""
        self._run_screen_action("action_toggle_detail")

    def action_close_detail(self) -> None:
        """Close the detail view via Escape."""
        self._run_screen_action("action_close_detail")

    async def action_toggle_alert_history(self) -> None:
        """Open or close the alert history view via 'h'."""
        screen = self.screen
        if screen is not None and hasattr(screen, "action_toggle_alert_history"):
            await screen.action_toggle_alert_history()

    def action_cycle_detail_period(self) -> None:
        """Cycle the detail chart period via 't'."""
        self._run_screen_action("action_cycle_detail_period")

    def action_quit(self) -> None:
        """Quit the application via keybinding 'q'."""
        self.exit()


def run() -> None:
    _configure_logging()
    app = DashboardApp()
    app.run()
