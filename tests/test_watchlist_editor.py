"""Tests for the TUI watchlist editor, TOML writer and save flow (plan Phase 8)."""

import os
from dataclasses import replace
from io import StringIO

import pytest
from rich.console import Console
from textual.app import App
from textual.binding import Binding
from textual.widgets import Button, Input, Select, Static

from dashboard import i18n
from dashboard import main as main_module
from dashboard.screens import DashboardScreen
from dashboard.watchlist import (
    AlertRules,
    AssetAlertRule,
    AssetSpec,
    LoadStatus,
    Watchlist,
    WatchlistError,
    add_asset,
    build_editor_preview,
    default_watchlist,
    edit_asset,
    load_status,
    load_watchlist,
    remove_asset,
    save_watchlist,
    serialize_watchlist,
)
from dashboard.watchlist_editor import WatchlistEditorScreen


def _write(tmp_path, content: str):
    path = tmp_path / "watchlist.toml"
    path.write_text(content, encoding="utf-8")
    return path


def _custom_watchlist() -> Watchlist:
    return Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
            AssetSpec("solana", "crypto", "SOL", "Solana"),
        ),
        stocks=(AssetSpec("AMD", "stock", "AMD", "AMD"),),
        alerts=AlertRules(
            cooldown_minutes=10,
            percent_change_abs=3.5,
            rsi_high=80.0,
            rsi_low=20.0,
            signal_change=False,
            ema_cross=True,
            first_cycle_baseline=False,
            baseline_max_age_hours=12.0,
            asset_rules=(
                AssetAlertRule("bitcoin", price_above=100000.0, price_below=90000.0),
                AssetAlertRule("AMD", price_above=300.0),
            ),
        ),
        source="file",
    )


def _plain(widget: Static) -> str:
    renderable = widget.renderable
    return renderable.plain if hasattr(renderable, "plain") else str(renderable)


class _EditorApp(App):
    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)


class _EditorService:
    def __init__(self, watchlist):
        self.watchlist = watchlist
        self.saved = []

    async def refresh_all(self):
        pass

    async def set_watchlist(self, watchlist):
        self.saved.append(watchlist)
        self.watchlist = watchlist

    def all_quotes(self):
        return {}

    def get_price_history(self, key, n=None):
        return []

    def is_cycle_in_progress(self):
        return False

    def last_cycle_end(self):
        return None


def test_serialize_and_save_roundtrip_preserves_assets_and_alerts(tmp_path):
    watchlist = _custom_watchlist()
    path = tmp_path / "nested" / "watchlist.toml"
    saved = save_watchlist(watchlist, path)

    assert path.exists()
    assert path.with_name("watchlist.toml.bak").exists() is False
    loaded = load_watchlist(path)
    assert loaded.error is None
    assert loaded.source == "file"
    assert [spec.key for spec in loaded.crypto] == ["bitcoin", "solana"]
    assert [spec.key for spec in loaded.stocks] == ["AMD"]
    assert loaded.alerts.cooldown_minutes == 10
    assert loaded.alerts.percent_change_abs == 3.5
    assert loaded.alerts.rsi_high == 80.0
    assert loaded.alerts.rsi_low == 20.0
    assert loaded.alerts.signal_change is False
    assert loaded.alerts.first_cycle_baseline is False
    assert loaded.alerts.baseline_max_age_hours == 12.0
    assert [
        (rule.asset, rule.price_above, rule.price_below)
        for rule in loaded.alerts.asset_rules
    ] == [("bitcoin", 100000.0, 90000.0), ("AMD", 300.0, None)]
    assert saved.alerts == loaded.alerts
    # no temp files left next to the target
    assert list(path.parent.iterdir()) == [path]


def test_serialize_quotes_strings_and_writes_numeric_and_bool_values(tmp_path):
    watchlist = Watchlist(
        crypto=(
            AssetSpec("bitcoin", "crypto", "BTC", 'Bit "quote" \\ slash Café'),
        ),
        stocks=(),
        alerts=AlertRules(
            cooldown_minutes=7,
            percent_change_abs=2.25,
            signal_change=False,
            ema_cross=True,
        ),
    )
    content = serialize_watchlist(watchlist)
    assert 'name = "Bit \\"quote\\" \\\\ slash Café"' in content
    assert "cooldown_minutes = 7" in content
    assert "percent_change_abs = 2.25" in content
    assert "signal_change = false" in content
    assert "ema_cross = true" in content

    path = tmp_path / "quoted.toml"
    save_watchlist(watchlist, path)
    loaded = load_watchlist(path)
    assert loaded.error is None
    assert loaded.crypto[0].name == 'Bit "quote" \\ slash Café'


def test_add_edit_remove_write_valid_toml_and_roundtrip(tmp_path):
    path = _write(
        tmp_path,
        """
# my comment
[[crypto]]
id = "bitcoin"
symbol = "BTC"
name = "Bitcoin"

[[stock]]
symbol = "AMD"
name = "AMD"

[[psi20]]
symbol = "EDP.LS"
name = "EDP"
""",
    )
    original = path.read_text(encoding="utf-8")
    watchlist = load_watchlist(path)

    added = add_asset(
        watchlist, "stock", "nvda", "NVDA", "NVIDIA Corporation"
    )
    added = add_asset(
        added, "psi20", "galp.ls", "", "Galp"
    )
    save_watchlist(added, path)
    loaded = load_watchlist(path)
    assert loaded.error is None
    assert [spec.key for spec in loaded.stocks] == ["AMD", "NVDA"]
    assert [spec.key for spec in loaded.psi20] == ["EDP.LS", "GALP.LS"]
    assert "NVIDIA Corporation" in path.read_text(encoding="utf-8")
    assert "# my comment" not in path.read_text(encoding="utf-8")
    backup = path.with_name("watchlist.toml.bak")
    assert backup.read_text(encoding="utf-8") == original

    edited = edit_asset(
        loaded, "AMD", "crypto", "amd", "AMDX", "AMD Crypto"
    )
    assert [(s.key, s.ticker, s.name) for s in edited.crypto] == [
        ("bitcoin", "BTC", "Bitcoin"),
        ("amd", "AMDX", "AMD Crypto"),
    ]
    save_watchlist(edited, path)
    loaded_edit = load_watchlist(path)
    assert loaded_edit.error is None
    assert [spec.key for spec in loaded_edit.stocks] == ["NVDA"]
    assert [spec.key for spec in loaded_edit.crypto] == ["bitcoin", "amd"]
    assert loaded_edit.crypto[1].ticker == "AMDX"
    assert loaded_edit.crypto[1].name == "AMD Crypto"

    removed = remove_asset(loaded_edit, "bitcoin")
    save_watchlist(removed, path)
    loaded_remove = load_watchlist(path)
    assert loaded_remove.error is None
    assert [spec.key for spec in loaded_remove.crypto] == ["amd"]


def test_remove_drops_only_its_alert_rule_and_keeps_global_settings(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    loaded = load_watchlist(path)
    updated = remove_asset(loaded, "bitcoin")
    save_watchlist(updated, path)
    reloaded = load_watchlist(path)
    assert reloaded.error is None
    assert reloaded.alerts.cooldown_minutes == 10
    assert reloaded.alerts.percent_change_abs == 3.5
    assert reloaded.alerts.rsi_high == 80.0
    assert reloaded.alerts.rsi_low == 20.0
    assert reloaded.alerts.signal_change is False
    assert reloaded.alerts.first_cycle_baseline is False
    assert reloaded.alerts.baseline_max_age_hours == 12.0
    assert [
        (rule.asset, rule.price_above, rule.price_below)
        for rule in reloaded.alerts.asset_rules
    ] == [("AMD", 300.0, None)]
    text = path.read_text(encoding="utf-8")
    assert 'asset = "bitcoin"' not in text
    assert "wl_unknown_alert_asset" not in text


def test_edit_renames_alert_rule_and_keeps_other_rules(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    loaded = load_watchlist(path)
    updated = edit_asset(loaded, "bitcoin", "crypto", "btc-new", "BTN", "New Bitcoin")
    save_watchlist(updated, path)
    reloaded = load_watchlist(path)
    assert reloaded.error is None
    assert [
        (rule.asset, rule.price_above, rule.price_below)
        for rule in reloaded.alerts.asset_rules
    ] == [("btc-new", 100000.0, 90000.0), ("AMD", 300.0, None)]


def test_invalid_editor_inputs_raise_watchlist_error():
    watchlist = _custom_watchlist()
    with pytest.raises(WatchlistError):
        add_asset(watchlist, "crypto", "BITCOIN")
    with pytest.raises(WatchlistError):
        add_asset(watchlist, "crypto", "bad id")
    with pytest.raises(WatchlistError):
        add_asset(watchlist, "crypto", "cardano", "TOO-LONG-TICKER")
    with pytest.raises(WatchlistError):
        add_asset(watchlist, "crypto", "cardano", "", "x" * 31)
    with pytest.raises(WatchlistError):
        add_asset(watchlist, "other", "cardano")
    with pytest.raises(WatchlistError):
        add_asset(watchlist, "crypto", "")
    with pytest.raises(WatchlistError):
        edit_asset(watchlist, "missing", "crypto", "cardano")
    with pytest.raises(WatchlistError):
        edit_asset(watchlist, "bitcoin", "crypto", "solana")
    with pytest.raises(WatchlistError):
        remove_asset(watchlist, "missing")


def test_cannot_remove_last_asset_or_save_empty_watchlist(tmp_path):
    single = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=AlertRules(),
        source="file",
    )
    path = tmp_path / "watchlist.toml"
    save_watchlist(single, path)
    original = path.read_text(encoding="utf-8")
    with pytest.raises(WatchlistError):
        remove_asset(single, "bitcoin")
    assert path.read_text(encoding="utf-8") == original
    with pytest.raises(WatchlistError):
        save_watchlist(
            Watchlist(crypto=(), stocks=(), alerts=AlertRules(), source="file"),
            path,
        )
    assert path.read_text(encoding="utf-8") == original


def test_save_rejects_invalid_candidate_and_leaves_file_and_backup_unchanged(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_text(encoding="utf-8")
    duplicate = Watchlist(
        crypto=(),
        stocks=(
            AssetSpec("AMD", "stock", "AMD", "AMD"),
            AssetSpec("amd", "stock", "AMD", "AMD"),
        ),
        alerts=AlertRules(),
        source="file",
    )
    with pytest.raises(WatchlistError):
        save_watchlist(duplicate, path)
    assert path.read_text(encoding="utf-8") == original
    assert not path.with_name("watchlist.toml.bak").exists()
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.asyncio
async def test_headless_modal_add_edit_remove_and_escape_pt_labels(tmp_path):
    path = tmp_path / "watchlist.toml"
    original_watchlist = _custom_watchlist()
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    async def open_modal(action="edit", selected_key=None):
        modal = WatchlistEditorScreen(
            original_watchlist,
            on_saved,
            path=path,
            action=action,
            selected_key=selected_key,
        )
        app = _EditorApp(modal)
        return modal, app

    modal, app = await open_modal("add")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        container = modal.query_one("#editor-container")
        assert container.size.height <= 22
        assert container.size.width <= 80
        assert "Editor da watchlist" in _plain(modal.query_one("#editor-title", Static))
        assert "Comentários" in _plain(modal.query_one("#editor-note", Static))
        button_ids = {button.id for button in modal.query(Button)}
        assert {"editor-add", "editor-update", "editor-remove", "editor-close"} <= button_ids

        modal.query_one("#editor-key", Input).value = "cardano"
        modal.query_one("#editor-name", Input).value = "Cardano"
        modal.query_one("#editor-ticker", Input).value = "ADA"
        assert await modal.submit_add() is True
        await pilot.pause()
        assert len(saved) == 1
        assert saved[0][1] is None
        assert path.exists()
        assert not modal.is_active

    # reopen edit on a saved file with comment, edit ticker/name and remove
    path.write_text(
        "# keep me? no\n" + path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    loaded = load_watchlist(path)
    assert loaded.error is None

    saved.clear()
    modal = WatchlistEditorScreen(
        loaded, on_saved, path=path, action="edit", selected_key="cardano"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert modal.query_one("#editor-key", Input).value == "cardano"
        modal.query_one("#editor-ticker", Input).value = "ADA2"
        modal.query_one("#editor-name", Input).value = "Cardano Two"
        assert await modal.submit_update() is True
        await pilot.pause()
        assert len(saved) == 1
        assert saved[0][1] == path.with_name("watchlist.toml.bak")
        assert "# keep me? no" not in path.read_text(encoding="utf-8")
        assert "# keep me? no" in saved[0][1].read_text(encoding="utf-8")

    loaded = load_watchlist(path)
    saved.clear()
    modal = WatchlistEditorScreen(
        loaded, on_saved, path=path, action="remove", selected_key="cardano"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        modal.request_remove()
        assert await modal.confirm_remove() is True
        await pilot.pause()
        assert len(saved) == 1
    final = load_watchlist(path)
    assert final.error is None
    assert "cardano" not in [spec.key for spec in final.all_specs()]

    # Escape cancels without changing the file
    original_text = path.read_text(encoding="utf-8")
    modal = WatchlistEditorScreen(
        final, on_saved, path=path, action="edit"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert not modal.is_active
    assert path.read_text(encoding="utf-8") == original_text


@pytest.mark.asyncio
async def test_headless_modal_invalid_input_shows_error_and_keeps_file(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_text(encoding="utf-8")
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    loaded = load_watchlist(path)
    modal = WatchlistEditorScreen(loaded, on_saved, path=path, action="add")
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        modal.query_one("#editor-key", Input).value = "bitcoin"
        assert await modal.submit_add() is False
        await pilot.pause()
        error = _plain(modal.query_one("#editor-error", Static))
        assert "bitcoin" in error
        assert saved == []
        assert path.read_text(encoding="utf-8") == original

        modal.query_one("#editor-key", Input).value = "cardano"
        modal.query_one("#editor-ticker", Input).value = "TOO-LONG-TICKER"
        assert await modal.submit_add() is False
        assert path.read_text(encoding="utf-8") == original

    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    blocked_path = blocker / "watchlist.toml"
    modal_oserror = WatchlistEditorScreen(
        _custom_watchlist(), on_saved, path=blocked_path, action="add"
    )
    app_oserror = _EditorApp(modal_oserror)
    async with app_oserror.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        modal_oserror.query_one("#editor-key", Input).value = "cardano"
        assert await modal_oserror.submit_add() is False
        error = _plain(modal_oserror.query_one("#editor-error", Static))
        assert "não foi possível guardar" in error
        assert not blocked_path.exists()
        assert saved == []

    # removing the last asset is rejected and leaves the file unchanged
    single = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        alerts=AlertRules(),
        source="file",
    )
    single_path = tmp_path / "single.toml"
    save_watchlist(single, single_path)
    original_single = single_path.read_text(encoding="utf-8")
    modal2 = WatchlistEditorScreen(single, on_saved, path=single_path, action="remove")
    app2 = _EditorApp(modal2)
    async with app2.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        modal2.request_remove()
        assert await modal2.confirm_remove() is False
        await pilot.pause()
        assert single_path.read_text(encoding="utf-8") == original_single
        assert _plain(modal2.query_one("#editor-error", Static))


@pytest.mark.asyncio
async def test_headless_modal_edit_stock_loads_kind_and_keeps_derived_ticker(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    loaded = load_watchlist(path)
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    modal = WatchlistEditorScreen(
        loaded, on_saved, path=path, action="edit", selected_key="AMD"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert modal.query_one("#editor-kind", Select).value == "stock"
        assert modal.query_one("#editor-ticker", Input).disabled is True
        assert modal.query_one("#editor-key", Input).value == "AMD"
        modal.query_one("#editor-name", Input).value = "AMD Inc"
        assert await modal.submit_update() is True
        await pilot.pause()
    assert len(saved) == 1
    reloaded = load_watchlist(path)
    assert reloaded.error is None
    assert [(spec.key, spec.ticker, spec.name) for spec in reloaded.stocks] == [
        ("AMD", "AMD", "AMD Inc")
    ]


@pytest.mark.asyncio
async def test_headless_edit_screen_refreshes_after_save_and_notifies(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    loaded = load_watchlist(path)
    service = _EditorService(loaded)
    screen = DashboardScreen(service=service, watchlist_path=path)
    notices = []
    screen.notify = lambda message, **kwargs: notices.append((message, kwargs))

    app = _EditorApp(screen)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert set(screen._cards) == {"bitcoin", "solana", "AMD"}
        screen.open_watchlist_editor("add")
        await pilot.pause()
        editor = app.screen
        assert isinstance(editor, WatchlistEditorScreen)
        editor.query_one("#editor-kind", Select).value = "psi20"
        await pilot.pause()
        editor.query_one("#editor-key", Input).value = "galp.ls"
        editor.query_one("#editor-name", Input).value = "Galp"
        assert await editor.submit_add() is True
        await pilot.pause()
        await pilot.pause()
        assert len(service.saved) == 1
        assert set(screen._cards) == {"bitcoin", "solana", "AMD", "GALP.LS"}
        assert any("Watchlist guardada" in msg for msg, _ in notices)
        assert any("Comentários" in msg for msg, _ in notices)
        assert path.with_name("watchlist.toml.bak").exists()
        assert load_watchlist(path).error is None


def test_editor_labels_and_command_palette_strings_pt_and_en():
    assert i18n.t("cmd_add_asset_title") == "Adicionar ativo"
    assert i18n.t("cmd_edit_asset_title") == "Editar ativo"
    assert i18n.t("cmd_remove_asset_title") == "Remover ativo"
    assert i18n.t("wl_editor_title") == "Editor da watchlist"
    assert "Comentários" in i18n.t("wl_editor_note")
    assert i18n.t("wl_last_asset").startswith("não é possível remover")
    assert i18n.t("wl_invalid_kind", kind="x") == "tipo de ativo inválido: x"

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert i18n.t("cmd_add_asset_title") == "Add asset"
        assert i18n.t("cmd_edit_asset_title") == "Edit asset"
        assert i18n.t("cmd_remove_asset_title") == "Remove asset"
        assert i18n.t("wl_editor_title") == "Watchlist editor"
        assert "comments" in i18n.t("wl_editor_note").lower()
        assert i18n.t("wl_last_asset").startswith("cannot remove")
        assert i18n.t("wl_invalid_kind", kind="x") == "invalid asset kind: x"
        assert "Comments are not kept" in i18n.t(
            "wl_editor_saved_new", path="p"
        )
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


@pytest.mark.asyncio
async def test_headless_modal_english_labels(tmp_path):
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        path = tmp_path / "watchlist.toml"
        modal = WatchlistEditorScreen(
            _custom_watchlist(), lambda w, b: None, path=path, action="add"
        )
        app = _EditorApp(modal)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert "Watchlist editor" in _plain(
                modal.query_one("#editor-title", Static)
            )
            assert "comments" in _plain(modal.query_one("#editor-note", Static)).lower()
            assert modal.query_one("#editor-kind", Select)._options
            assert modal.query_one("#editor-key", Input).placeholder == (
                "e.g. bitcoin or NVDA"
            )
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


def test_main_command_palette_has_watchlist_editor_commands():
    app = main_module.DashboardApp()
    screen = DashboardScreen(service=_EditorService(_custom_watchlist()))
    commands = {cmd.title: cmd for cmd in app.get_system_commands(screen)}
    assert "Adicionar ativo" in commands
    assert "Editar ativo" in commands
    assert "Remover ativo" in commands


def test_load_status_classifies_file_absence_validity_and_error(tmp_path):
    assert load_status(default_watchlist()) is LoadStatus.ABSENT
    valid_path = tmp_path / "valid.toml"
    save_watchlist(_custom_watchlist(), valid_path)
    assert load_status(load_watchlist(valid_path)) is LoadStatus.OK
    invalid_path = tmp_path / "invalid.toml"
    invalid_path.write_text("[[crypto]]\nid = \n", encoding="utf-8")
    assert load_status(load_watchlist(invalid_path)) is LoadStatus.INVALID
    assert load_status(replace(default_watchlist(), error="bad")) is LoadStatus.INVALID


def test_save_refuses_error_watchlist_roundtrip_mismatch_and_invalid_target(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_text(encoding="utf-8")
    backup = path.with_name("watchlist.toml.bak")

    with pytest.raises(WatchlistError):
        save_watchlist(replace(_custom_watchlist(), error="load failed"), path)
    assert path.read_text(encoding="utf-8") == original
    assert not backup.exists()

    mismatch = Watchlist(
        crypto=(),
        stocks=(AssetSpec("AMD", "stock", "CUSTOM", "AMD"),),
        alerts=AlertRules(),
        source="file",
    )
    with pytest.raises(WatchlistError):
        save_watchlist(mismatch, path)
    assert path.read_text(encoding="utf-8") == original
    assert not backup.exists()

    invalid_path = tmp_path / "broken.toml"
    invalid_path.write_text("not toml [[", encoding="utf-8")
    broken_text = invalid_path.read_text(encoding="utf-8")
    with pytest.raises(WatchlistError):
        save_watchlist(_custom_watchlist(), invalid_path)
    assert invalid_path.read_text(encoding="utf-8") == broken_text
    assert not invalid_path.with_name("broken.toml.bak").exists()


def test_first_save_noop_and_bak_only_after_real_change(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    backup = path.with_name("watchlist.toml.bak")
    assert not backup.exists()

    original_bytes = path.read_bytes()
    save_watchlist(load_watchlist(path), path)
    assert path.read_bytes() == original_bytes
    assert not backup.exists()

    changed = add_asset(load_watchlist(path), "crypto", "cardano", "ADA", "Cardano")
    save_watchlist(changed, path)
    assert backup.exists()
    assert backup.read_bytes() == original_bytes


def test_save_write_failure_leaves_old_file_and_removes_temp(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_bytes()

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("dashboard.watchlist.os.replace", fail_replace)
    changed = add_asset(load_watchlist(path), "crypto", "cardano", "ADA", "Cardano")
    with pytest.raises(OSError):
        save_watchlist(changed, path)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.asyncio
async def test_headless_read_only_on_invalid_file_and_reload_recovers(tmp_path):
    path = tmp_path / "watchlist.toml"
    path.write_text("# invalid\n[[crypto]]\nid = \n", encoding="utf-8")
    invalid = load_watchlist(path)
    assert invalid.error is not None
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    modal = WatchlistEditorScreen(invalid, on_saved, path=path, action="edit")
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        banner = _plain(modal.query_one("#editor-banner", Static))
        assert "Editor em modo de leitura" in banner
        assert "Recarregar" in banner
        assert "Editor em modo de leitura" in modal.query_one("#editor-banner").renderable.plain
        for widget_id in ("editor-add", "editor-update", "editor-remove"):
            assert modal.query_one(f"#{widget_id}", Button).disabled is True
        for selector in (
            "#editor-existing",
            "#editor-kind",
            "#editor-key",
            "#editor-ticker",
            "#editor-name",
        ):
            assert modal.query_one(selector).disabled is True
        assert await modal.submit_add() is False
        assert await modal.submit_update() is False
        modal.request_remove()
        assert await modal.confirm_remove() is False
        assert path.read_text(encoding="utf-8").startswith("# invalid")
        with pytest.raises(WatchlistError):
            save_watchlist(_custom_watchlist(), path)
        assert path.read_text(encoding="utf-8").startswith("# invalid")
        assert saved == []

        path.write_text(serialize_watchlist(_custom_watchlist()), encoding="utf-8")
        await pilot.press("f5")
        await pilot.pause()
        assert modal.query_one("#editor-banner", Static).display is False
        assert modal.query_one("#editor-add", Button).disabled is False
        assert modal.query_one("#editor-key", Input).value == "bitcoin"
        modal.query_one("#editor-name", Input).value = "Bitcoin Reloaded"
        assert await modal.submit_update() is True
        await pilot.pause()
    assert len(saved) == 1
    reloaded = load_watchlist(path)
    assert reloaded.error is None
    assert reloaded.crypto[0].name == "Bitcoin Reloaded"


@pytest.mark.asyncio
async def test_headless_read_only_banner_english_at_80_cols(tmp_path):
    path = tmp_path / "watchlist.toml"
    path.write_text("[[crypto]]\nid = \n", encoding="utf-8")
    invalid = load_watchlist(path)
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        modal = WatchlistEditorScreen(
            invalid, lambda w, b: None, path=path, action="edit"
        )
        app = _EditorApp(modal)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            banner = _plain(modal.query_one("#editor-banner", Static))
            assert "Editor in read-only mode" in banner
            assert "Reload (F5)" in banner
            container = modal.query_one("#editor-container")
            assert container.size.width <= 80
            assert container.size.height <= 22
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


@pytest.mark.asyncio
async def test_headless_unwritable_target_shows_error_and_keeps_file(tmp_path):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_bytes()
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    loaded = load_watchlist(path)
    modal = WatchlistEditorScreen(loaded, on_saved, path=path, action="add")
    app = _EditorApp(modal)
    tmp_path.chmod(0o500)
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            modal.query_one("#editor-key", Input).value = "cardano"
            assert await modal.submit_add() is False
            await pilot.pause()
            error = _plain(modal.query_one("#editor-error", Static))
            assert "não foi possível guardar" in error
            assert path.read_bytes() == original
            assert saved == []
    finally:
        tmp_path.chmod(0o755)


@pytest.mark.asyncio
async def test_headless_remove_requires_confirmation_and_escape_only_cancels_confirm(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_text(encoding="utf-8")
    loaded = load_watchlist(path)
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    modal = WatchlistEditorScreen(
        loaded, on_saved, path=path, action="remove", selected_key="AMD"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await pilot.click("#editor-remove")
        await pilot.pause()
        assert modal._pending_remove is not None
        assert modal.query_one("#editor-confirm").display is True
        assert "AMD" in _plain(modal.query_one("#editor-confirm-text", Static))
        assert path.read_text(encoding="utf-8") == original
        assert app.focused is modal.query_one("#confirm-cancel")

        await pilot.press("escape")
        await pilot.pause()
        assert modal._pending_remove is None
        assert modal.is_active
        assert path.read_text(encoding="utf-8") == original
        assert saved == []

        await pilot.click("#editor-remove")
        await pilot.pause()
        await pilot.click("#confirm-remove")
        await pilot.pause()
        await pilot.pause()
        assert len(saved) == 1
        final = load_watchlist(path)
        assert final.error is None
        assert "AMD" not in [spec.key for spec in final.all_specs()]


@pytest.mark.asyncio
async def test_headless_remove_cancel_button_keeps_file(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_text(encoding="utf-8")
    saved = []

    modal = WatchlistEditorScreen(
        load_watchlist(path),
        lambda w, b: saved.append((w, b)),
        path=path,
        action="remove",
        selected_key="bitcoin",
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert await modal.confirm_remove() is False
        assert modal.is_active
        await pilot.click("#editor-remove")
        await pilot.pause()
        await pilot.click("#confirm-cancel")
        await pilot.pause()
        assert modal._pending_remove is None
        assert modal.query_one("#editor-confirm").display is False
        assert modal.is_active
        assert path.read_text(encoding="utf-8") == original
        assert saved == []


def test_editor_preview_uses_defaults_counts_and_alert_rules():
    watchlist = _custom_watchlist()

    fallback = build_editor_preview(watchlist, "add", "crypto", "cardano", "", "")
    assert fallback.splitlines() == [
        "Novo: CRIPTO · CARDANO · CARDANO",
        "Ao guardar: 3 cripto · 1 ação · 0 PSI-20",
    ]
    explicit = build_editor_preview(
        watchlist, "add", "crypto", "cardano", "ADA", "Cardano"
    )
    assert explicit.splitlines()[0] == "Novo: CRIPTO · ADA · Cardano"

    moved = build_editor_preview(
        watchlist,
        "edit",
        "psi20",
        "galp.ls",
        "",
        "",
        selected_key="AMD",
    )
    assert moved.splitlines() == [
        "Editar: PSI-20 · GALP · Galp",
        "Ao guardar: 2 cripto · 0 ações · 1 PSI-20",
    ]

    removed = build_editor_preview(
        watchlist,
        "remove",
        "crypto",
        "bitcoin",
        "",
        "",
        selected_key="bitcoin",
    )
    assert removed.splitlines() == [
        "Remover: CRIPTO · BTC · Bitcoin",
        "Ao guardar: 1 cripto · 1 ação · 0 PSI-20 · 1 regra de alerta",
    ]
    no_rules = build_editor_preview(
        watchlist,
        "remove",
        "crypto",
        "solana",
        "",
        "",
        selected_key="solana",
    )
    assert no_rules.splitlines()[1].endswith(" · 0 regras de alerta")
    many_rules = replace(
        watchlist,
        alerts=replace(
            watchlist.alerts,
            asset_rules=watchlist.alerts.asset_rules
            + (AssetAlertRule("bitcoin", price_above=120000.0),),
        ),
    )
    two_rules = build_editor_preview(
        many_rules,
        "remove",
        "crypto",
        "bitcoin",
        "",
        "",
        selected_key="bitcoin",
    )
    assert two_rules.splitlines()[1].endswith(" · 2 regras de alerta")

    assert build_editor_preview(watchlist, "add", "crypto", "bitcoin") == ""
    assert (
        build_editor_preview(
            watchlist, "edit", "crypto", "bitcoin", "", "", selected_key="missing"
        )
        == ""
    )
    single = Watchlist(
        crypto=(AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),),
        stocks=(),
        psi20=(),
        source="file",
    )
    assert (
        build_editor_preview(
            single, "remove", "crypto", "bitcoin", "", "", selected_key="bitcoin"
        )
        == ""
    )
    invalid = replace(watchlist, error="invalid")
    assert build_editor_preview(invalid, "add", "crypto", "cardano") == ""

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        english_add = build_editor_preview(
            watchlist, "add", "crypto", "cardano", "ADA", "Cardano"
        )
        assert english_add.splitlines() == [
            "New: CRYPTO · ADA · Cardano",
            "After saving: 3 crypto · 1 stock · 0 PSI-20",
        ]
        english_edit = build_editor_preview(
            watchlist,
            "edit",
            "stock",
            "galp.ls",
            "",
            "",
            selected_key="AMD",
        )
        assert english_edit.splitlines() == [
            "Edit: STOCKS · GALP · Galp",
            "After saving: 2 crypto · 1 stock · 0 PSI-20",
        ]
        english_remove = build_editor_preview(
            watchlist,
            "remove",
            "crypto",
            "bitcoin",
            "",
            "",
            selected_key="bitcoin",
        )
        assert english_remove.splitlines() == [
            "Remove: CRYPTO · BTC · Bitcoin",
            "After saving: 1 crypto · 1 stock · 0 PSI-20 · 1 alert rule",
        ]
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


@pytest.mark.asyncio
async def test_headless_editor_preview_updates_hides_and_never_writes(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    original = path.read_text(encoding="utf-8")
    saved = []

    async def on_saved(watchlist, backup):
        saved.append((watchlist, backup))

    modal = WatchlistEditorScreen(
        load_watchlist(path), on_saved, path=path, action="add"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = modal.query_one("#editor-preview", Static)
        assert preview.display is False
        modal.query_one("#editor-key", Input).value = "cardano"
        await pilot.pause()
        assert preview.display is True
        assert _plain(preview) == (
            "Novo: CRIPTO · CARDANO · CARDANO\n"
            "Ao guardar: 3 cripto · 1 ação · 0 PSI-20"
        )
        modal.query_one("#editor-ticker", Input).value = "ADA"
        modal.query_one("#editor-name", Input).value = "Cardano"
        await pilot.pause()
        assert "Novo: CRIPTO · ADA · Cardano" in _plain(preview)
        container = modal.query_one("#editor-container")
        assert container.size.width <= 80
        assert container.size.height <= 22
        assert preview.size.height <= 2
        assert preview.size.width <= 70
        assert all(
            len(line) <= preview.size.width
            for line in _plain(preview).splitlines()
        )
        assert path.read_text(encoding="utf-8") == original

        modal.query_one("#editor-existing", Select).value = "AMD"
        await pilot.pause()
        assert "Editar: AÇÕES · AMD · AMD" in _plain(preview)
        modal.query_one("#editor-kind", Select).value = "psi20"
        await pilot.pause()
        assert "Editar: PSI-20 · AMD · AMD" in _plain(preview)
        assert "2 cripto · 0 ações · 1 PSI-20" in _plain(preview)
        assert path.read_text(encoding="utf-8") == original

        modal.query_one("#editor-key", Input).value = "bitcoin"
        await pilot.pause()
        assert preview.display is False
        assert path.read_text(encoding="utf-8") == original
        assert saved == []

    modal = WatchlistEditorScreen(
        load_watchlist(path), on_saved, path=path, action="remove", selected_key="bitcoin"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = modal.query_one("#editor-preview", Static)
        assert preview.display is True
        assert "Remover: CRIPTO · BTC · Bitcoin" in _plain(preview)
        assert (
            "Ao guardar: 1 cripto · 1 ação · 0 PSI-20 · 1 regra de alerta"
            in _plain(preview)
        )
        assert preview.size.height <= 2
        modal.request_remove()
        await pilot.pause()
        assert preview.display is True
        assert path.read_text(encoding="utf-8") == original
        assert saved == []

    bad_path = tmp_path / "invalid.toml"
    bad_path.write_text("[[crypto]]\nid = \n", encoding="utf-8")
    bad_modal = WatchlistEditorScreen(
        load_watchlist(bad_path), on_saved, path=bad_path, action="edit"
    )
    app = _EditorApp(bad_modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = bad_modal.query_one("#editor-preview", Static)
        assert preview.display is False
        assert _plain(preview) == ""
        assert bad_path.read_text(encoding="utf-8") == "[[crypto]]\nid = \n"
        assert saved == []

    reload_modal = WatchlistEditorScreen(
        load_watchlist(path), on_saved, path=path, action="edit", selected_key="bitcoin"
    )
    app = _EditorApp(reload_modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = reload_modal.query_one("#editor-preview", Static)
        assert preview.display is True
        path.write_text("[[crypto]]\nid = \n", encoding="utf-8")
        await pilot.press("f5")
        await pilot.pause()
        assert preview.display is False
        assert _plain(preview) == ""
        path.write_text(original, encoding="utf-8")
        await pilot.press("f5")
        await pilot.pause()
        assert preview.display is True
        assert "Editar: CRIPTO · BTC · Bitcoin" in _plain(preview)
        assert path.read_text(encoding="utf-8") == original
        assert saved == []


@pytest.mark.asyncio
async def test_editor_preview_fits_80_cols_with_max_length_fields(tmp_path):
    long_name = "Empresa Portuguesa Muito Longa"
    assert len(long_name) == 30
    watchlist = Watchlist(
        crypto=(
            AssetSpec("abcdefghij", "crypto", "ABCDEFGHIJ", long_name),
            AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin"),
        ),
        stocks=(AssetSpec("AMD", "stock", "AMD", "AMD"),),
        alerts=AlertRules(
            asset_rules=tuple(
                AssetAlertRule("abcdefghij", price_above=100000.0 + index)
                for index in range(12)
            )
        ),
        source="file",
    )
    preview_text = build_editor_preview(
        watchlist, "remove", "crypto", "abcdefghij", "", "", selected_key="abcdefghij"
    )
    assert preview_text.splitlines() == [
        "Remover: CRIPTO · ABCDEFGHIJ · Empresa Portuguesa Muito Longa",
        "Ao guardar: 1 cripto · 1 ação · 0 PSI-20 · 12 regras de alerta",
    ]
    assert all(len(line) <= 70 for line in preview_text.splitlines())

    modal = WatchlistEditorScreen(
        watchlist,
        lambda w, b: None,
        path=tmp_path / "watchlist.toml",
        action="remove",
        selected_key="abcdefghij",
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = modal.query_one("#editor-preview", Static)
        assert preview.display is True
        assert preview.size.width <= 70
        assert preview.size.height <= 2
        assert all(
            len(line) <= preview.size.width
            for line in _plain(preview).splitlines()
        )
        assert "12 regras de alerta" in _plain(preview)
        assert modal.query_one("#editor-container").size.height <= 22
        assert not (tmp_path / "watchlist.toml").exists()


@pytest.mark.asyncio
async def test_headless_editor_preview_80x24_large_counts_not_clipped(tmp_path):
    crypto = tuple(
        AssetSpec(f"crypto{i}", "crypto", f"C{i}", f"Crypto {i}")
        for i in range(120)
    )
    stocks = tuple(
        AssetSpec(f"STK{i}", "stock", f"STK{i}", f"Stock {i}")
        for i in range(80)
    )
    psi20 = tuple(
        AssetSpec(f"PSI{i}.LS", "stock", f"PSI{i}", f"PSI {i}")
        for i in range(40)
    )
    watchlist = Watchlist(
        crypto=crypto,
        stocks=stocks,
        psi20=psi20,
        alerts=AlertRules(
            asset_rules=(AssetAlertRule("crypto0", price_above=100.0),)
        ),
        source="file",
    )

    def rendered_lines(preview: Static) -> list[str]:
        buffer = StringIO()
        console = Console(
            file=buffer,
            width=preview.size.width,
            force_terminal=False,
            color_system=None,
        )
        console.print(preview.renderable)
        return buffer.getvalue().splitlines()

    path = tmp_path / "watchlist.toml"
    modal = WatchlistEditorScreen(
        watchlist, lambda w, b: None, path=path, action="add"
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = modal.query_one("#editor-preview", Static)
        modal.query_one("#editor-key", Input).value = "newcoin"
        await pilot.pause()
        add_lines = _plain(preview).splitlines()
        assert add_lines == [
            "Novo: CRIPTO · NEWCOIN · NEWCOIN",
            "Ao guardar: 121 cripto · 80 ações · 40 PSI-20",
        ]
        assert rendered_lines(preview) == add_lines
        assert len(add_lines) <= preview.size.height <= 2
        assert preview.size.width <= 70
        assert all(len(line) <= preview.size.width for line in add_lines)
        assert not path.exists()

    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        en_remove = build_editor_preview(
            watchlist, "remove", "crypto", "crypto0", "", "", selected_key="crypto0"
        )
        en_lines = en_remove.splitlines()
        assert en_lines == [
            "Remove: CRYPTO · C0 · Crypto 0",
            "After saving: 119 crypto · 80 stocks · 40 PSI-20 · 1 alert rule",
        ]
        assert all(len(line) <= 70 for line in en_lines)
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)

    modal = WatchlistEditorScreen(
        watchlist,
        lambda w, b: None,
        path=path,
        action="remove",
        selected_key="crypto0",
    )
    app = _EditorApp(modal)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        preview = modal.query_one("#editor-preview", Static)
        remove_lines = _plain(preview).splitlines()
        assert remove_lines == [
            "Remover: CRIPTO · C0 · Crypto 0",
            "Ao guardar: 119 cripto · 80 ações · 40 PSI-20 · 1 regra de alerta",
        ]
        assert rendered_lines(preview) == remove_lines
        assert len(remove_lines) <= preview.size.height <= 2
        assert preview.size.width <= 70
        assert all(len(line) <= preview.size.width for line in remove_lines)
        assert modal.query_one("#editor-container").size.height <= 22
        assert not path.exists()


def test_editor_shortcut_and_binding_registry():
    app_keys = [binding.key for binding in main_module.DashboardApp.BINDINGS]
    assert len(app_keys) == len(set(app_keys))
    editor_bindings = WatchlistEditorScreen.BINDINGS
    editor_keys = [binding.key for binding in editor_bindings]
    assert len(editor_keys) == len(set(editor_keys))
    assert all(not binding.priority for binding in editor_bindings)
    shortcut = next(
        binding for binding in main_module.DashboardApp.BINDINGS if binding.key == "a"
    )
    assert shortcut.action == "open_watchlist_editor"
    assert shortcut.show is True
    assert i18n.t("footer_editor") == "Editor"
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert i18n.t("footer_editor") == "Editor"
        assert i18n.t("wl_editor_read_only_title") == "Editor in read-only mode"
        assert i18n.t("wl_confirm_remove_cancel") == "Cancel"
        assert "Reload (F5)" in i18n.t("wl_editor_reload")
        assert "invalid watchlist.toml" in i18n.t(
            "wl_invalid_file_refused", error="bad"
        )
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


class _ShortcutApp(App):
    BINDINGS = [Binding("a", "open_watchlist_editor", "Editor")]

    def __init__(self, screen):
        super().__init__()
        self._screen = screen

    def on_mount(self):
        self.push_screen(self._screen)

    def action_open_watchlist_editor(self):
        self.screen.open_watchlist_editor("edit")


@pytest.mark.asyncio
async def test_headless_editor_key_opens_modal_and_filter_input_blocks_it(tmp_path):
    path = tmp_path / "watchlist.toml"
    save_watchlist(_custom_watchlist(), path)
    service = _EditorService(load_watchlist(path))
    screen = DashboardScreen(service=service, watchlist_path=path)
    screen.notify = lambda *args, **kwargs: None
    app = _ShortcutApp(screen)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        await screen.action_open_filter()
        await pilot.pause()
        filter_input = screen.query_one("#filter-input", Input)
        assert app.focused is filter_input
        await pilot.press("a")
        await pilot.pause()
        assert app.screen is screen
        assert filter_input.value == "a"
        assert not isinstance(app.screen, WatchlistEditorScreen)
        filter_input.value = ""
        filter_input.blur()
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        assert isinstance(app.screen, WatchlistEditorScreen)
        assert app.screen._read_only is False
