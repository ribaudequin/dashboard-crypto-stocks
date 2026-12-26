"""Tests for logging configuration and application shortcuts."""

import logging
from logging.handlers import RotatingFileHandler

import pytest

from dashboard import main as main_module
from dashboard import screens as screens_module
from dashboard import service as service_module


@pytest.fixture(autouse=True)
def _restore_logging():
    root = logging.getLogger()
    old_handlers = list(root.handlers)
    old_level = root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
        if handler not in old_handlers:
            handler.close()
    for handler in old_handlers:
        root.addHandler(handler)
    root.setLevel(old_level)


def _file_handlers():
    return [h for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler)]


def test_configure_logging_uses_rotating_file(tmp_path, monkeypatch):
    """Primary state directory gets a rotating log file."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    path = main_module._configure_logging()

    assert path == tmp_path / "dashboard-crypto-stocks" / "dashboard.log"
    handlers = _file_handlers()
    assert len(handlers) == 1
    assert handlers[0].maxBytes == main_module.LOG_MAX_BYTES
    assert handlers[0].backupCount == main_module.LOG_BACKUP_COUNT


def test_configure_logging_falls_back_to_temp_when_state_dir_unwritable(tmp_path, monkeypatch):
    """Unwritable state directory falls back to a rotating file in temp dir."""
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir()
    monkeypatch.setattr(main_module.tempfile, "gettempdir", lambda: str(temp_dir))

    path = main_module._configure_logging()

    assert path == temp_dir / "dashboard-crypto-stocks.log"
    assert len(_file_handlers()) == 1


def test_configure_logging_uses_null_handler_when_no_file_writable(tmp_path, monkeypatch):
    """When neither directory is writable the app still starts with NullHandler."""
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    temp_blocker = tmp_path / "temp_file"
    temp_blocker.write_text("x")
    monkeypatch.setattr(main_module.tempfile, "gettempdir", lambda: str(temp_blocker))

    path = main_module._configure_logging()

    assert path is None
    handlers = logging.getLogger().handlers
    assert any(isinstance(h, logging.NullHandler) for h in handlers)
    assert not _file_handlers()


def test_app_binds_w_to_watchlist_reload():
    """The 'w' key reloads the watchlist and is shown in the footer."""
    assert any(
        binding.key == "w"
        and binding.action == "reload_watchlist"
        and binding.show
        for binding in main_module.DashboardApp.BINDINGS
    )


def test_detail_and_selection_bindings():
    """Enter/Esc are shown in the footer; arrows and j/k stay hidden and win focus."""
    bindings = {binding.key: binding for binding in main_module.DashboardApp.BINDINGS}
    assert bindings["enter"].action == "toggle_detail"
    assert bindings["enter"].show is True
    assert bindings["escape"].action == "close_detail"
    assert bindings["escape"].show is True
    for key, action in (
        ("up", "select_previous"),
        ("down", "select_next"),
        ("k", "select_previous"),
        ("j", "select_next"),
    ):
        binding = bindings[key]
        assert binding.action == action
        assert binding.show is False
        assert binding.priority is True

    assert bindings["h"].action == "toggle_alert_history"
    assert bindings["h"].show is True

    shown = [binding.key for binding in main_module.DashboardApp.BINDINGS if binding.show]
    assert set(shown) == {
        "r",
        "c",
        "w",
        "a",
        "e",
        "/",
        "s",
        "q",
        "h",
        "enter",
        "escape",
    }


def test_letter_shortcuts_have_hidden_uppercase_aliases():
    bindings = main_module.DashboardApp.BINDINGS
    by_key = {binding.key: binding for binding in bindings}
    lowercase_letters = [
        binding
        for binding in bindings
        if len(binding.key) == 1
        and binding.key.isalpha()
        and binding.key.islower()
    ]
    assert {binding.key for binding in lowercase_letters} == set("rcwahesqtjk")
    for lower in lowercase_letters:
        upper = by_key[lower.key.upper()]
        assert upper.action == lower.action
        assert upper.show is False
        assert upper.priority == lower.priority


@pytest.mark.asyncio
async def test_uppercase_letter_shortcuts_drive_the_dashboard(monkeypatch):
    async def empty_fetch(*args, **kwargs):
        return {}, {}

    monkeypatch.setattr(screens_module, "_startup_refresh_delay", lambda: 0.0)
    monkeypatch.setattr(service_module, "open_default_store", lambda: None)
    monkeypatch.setattr(service_module, "fetch_crypto_quotes", empty_fetch)
    monkeypatch.setattr(service_module, "fetch_stock_quotes", empty_fetch)

    app = main_module.DashboardApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        screen = app.screen
        initial_layout = screen._layout
        await pilot.press("C")
        await pilot.pause()
        assert screen._layout != initial_layout
        await pilot.press("S")
        await pilot.pause()
        assert screen._sort == "percent"
        await pilot.press("H")
        await pilot.pause()
        assert screen._history_open is True
        await pilot.press("escape")
        await pilot.pause()
        assert screen._history_open is False
