"""Modal watchlist editor: add, edit and remove assets in watchlist.toml."""

import inspect
from pathlib import Path
from typing import Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Select, Static

from dashboard.i18n import t
from dashboard.watchlist import (
    AssetSpec,
    LoadStatus,
    Watchlist,
    WatchlistError,
    add_asset,
    build_editor_preview,
    default_watchlist_path,
    edit_asset,
    load_status,
    load_watchlist,
    remove_asset,
    save_watchlist,
)

EDITOR_COLOR_ERROR = "#ff6b6b"
EDITOR_COLOR_WARN = "#ffd166"
EDITOR_NEW_VALUE = "__new__"
EDITOR_KINDS = (
    ("crypto", "wl_kind_crypto"),
    ("stock", "wl_kind_stock"),
    ("psi20", "wl_kind_psi20"),
)
EDITOR_CONTROLS = (
    "#editor-existing",
    "#editor-kind",
    "#editor-key",
    "#editor-ticker",
    "#editor-name",
)


class WatchlistEditorScreen(ModalScreen[None]):
    """Small form to add, edit or remove assets and save watchlist.toml."""

    CSS_PATH = "styles.css"
    BINDINGS = [
        Binding("escape", "cancel", "Close", show=False),
        Binding("f5", "reload", "Reload", show=False),
    ]

    def __init__(
        self,
        watchlist: Watchlist,
        on_saved,
        *,
        path: Path | None = None,
        action: str = "edit",
        selected_key: str | None = None,
    ) -> None:
        super().__init__()
        self._watchlist = watchlist
        self._path = Path(path) if path is not None else default_watchlist_path()
        self._on_saved = on_saved
        self._action = action
        self._selected_key = selected_key
        self._loading = False
        self._read_only = False
        self._pending_remove: Optional[AssetSpec] = None

    def _asset_options(self) -> list[tuple[str, str]]:
        return [(t("wl_editor_new"), EDITOR_NEW_VALUE)] + [
            (f"{spec.ticker} · {spec.name} ({spec.key})", spec.key)
            for spec in self._watchlist.all_specs()
        ]

    def compose(self) -> ComposeResult:
        options = self._asset_options()
        kind_options = [(t(label_key), value) for value, label_key in EDITOR_KINDS]
        with Vertical(id="editor-container"):
            yield Static(Text(t("wl_editor_title")), id="editor-title")
            yield Static(Text(t("wl_editor_note")), id="editor-note")
            yield Static("", id="editor-banner")
            with Horizontal(classes="editor-row"):
                yield Static(Text(t("wl_editor_existing")), classes="editor-label")
                yield Select(options, value=options[0][1], id="editor-existing")
            with Horizontal(classes="editor-row"):
                yield Static(Text(t("wl_editor_kind")), classes="editor-label")
                yield Select(kind_options, value="crypto", id="editor-kind")
            with Horizontal(classes="editor-row"):
                yield Static(Text(t("wl_editor_key")), classes="editor-label")
                yield Input(
                    placeholder=t("wl_editor_key_placeholder"),
                    id="editor-key",
                )
            with Horizontal(classes="editor-row"):
                yield Static(Text(t("wl_editor_ticker")), classes="editor-label")
                yield Input(
                    placeholder=t("wl_editor_ticker_auto"),
                    id="editor-ticker",
                )
            with Horizontal(classes="editor-row"):
                yield Static(Text(t("wl_editor_name")), classes="editor-label")
                yield Input(
                    placeholder=t("wl_editor_name_placeholder"),
                    id="editor-name",
                )
            yield Static("", id="editor-preview")
            yield Static("", id="editor-error")
            with Vertical(id="editor-confirm"):
                yield Static("", id="editor-confirm-text")
                with Horizontal(id="editor-confirm-buttons"):
                    yield Button(
                        t("wl_confirm_remove_yes"),
                        id="confirm-remove",
                        variant="error",
                    )
                    yield Button(
                        t("wl_confirm_remove_cancel"), id="confirm-cancel"
                    )
            with Horizontal(id="editor-buttons"):
                yield Button(t("wl_editor_add"), id="editor-add", variant="primary")
                yield Button(t("wl_editor_update"), id="editor-update")
                yield Button(t("wl_editor_remove"), id="editor-remove", variant="error")
                yield Button(t("wl_editor_reload"), id="editor-reload")
                yield Button(t("wl_editor_close"), id="editor-close")

    def on_mount(self) -> None:
        self._existing = self.query_one("#editor-existing", Select)
        self._kind = self.query_one("#editor-kind", Select)
        self._key = self.query_one("#editor-key", Input)
        self._ticker = self.query_one("#editor-ticker", Input)
        self._name = self.query_one("#editor-name", Input)
        self._preview = self.query_one("#editor-preview", Static)
        self._error = self.query_one("#editor-error", Static)
        self._banner = self.query_one("#editor-banner", Static)
        self._confirm = self.query_one("#editor-confirm", Vertical)
        self._confirm_text = self.query_one("#editor-confirm-text", Static)

        if load_status(self._watchlist) is LoadStatus.INVALID:
            self._reset_new()
            self._apply_read_only(True)
            self.query_one("#editor-reload", Button).focus()
            return
        specs = self._watchlist.all_specs()
        if self._action == "add" or not specs:
            self._existing.value = EDITOR_NEW_VALUE
            self._reset_new()
            self._key.focus()
            return
        keys = [spec.key for spec in specs]
        initial = (
            self._selected_key
            if self._selected_key in keys
            else keys[0]
        )
        self._existing.value = initial
        self._load_asset(initial)
        if self._action == "remove":
            self.query_one("#editor-remove", Button).focus()
        else:
            self._key.focus()

    def _apply_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        for selector in EDITOR_CONTROLS:
            self.query_one(selector).disabled = read_only
        for button_id in ("editor-add", "editor-update", "editor-remove"):
            self.query_one(f"#{button_id}", Button).disabled = read_only
        if read_only:
            banner = Text()
            banner.append(t("wl_editor_read_only_title"), style=f"bold {EDITOR_COLOR_WARN}")
            banner.append("\n" + t("wl_editor_read_only"), style=EDITOR_COLOR_WARN)
            error = self._watchlist.error or ""
            if error:
                banner.append("\n" + error, style=EDITOR_COLOR_ERROR)
            self._banner.update(banner)
            self._banner.display = True
            self._set_error("")
        else:
            self._banner.update(Text(""))
            self._banner.display = False
            self._sync_kind()
        self._update_preview()

    def _load_asset(self, key: str) -> None:
        lowered = key.lower()
        sections = (
            ("crypto", self._watchlist.crypto),
            ("stock", self._watchlist.stocks),
            ("psi20", self._watchlist.psi20),
        )
        for kind, specs in sections:
            for spec in specs:
                if spec.key.lower() == lowered:
                    self._loading = True
                    try:
                        self._kind.value = kind
                        self._key.value = spec.key
                        self._ticker.value = spec.ticker
                        self._name.value = spec.name
                    finally:
                        self._loading = False
                    self._sync_kind()
                    self._set_error("")
                    self._update_preview()
                    return

    def _reset_new(self) -> None:
        self._loading = True
        try:
            self._kind.value = "crypto"
            self._key.value = ""
            self._ticker.value = ""
            self._name.value = ""
        finally:
            self._loading = False
        self._sync_kind()
        self._set_error("")
        self._update_preview()

    def _sync_kind(self) -> None:
        self._ticker.disabled = self._read_only or self._kind.value != "crypto"

    def _update_preview(self) -> None:
        if self._read_only or load_status(self._watchlist) is LoadStatus.INVALID:
            self._preview.update(Text(""))
            self._preview.display = False
            return
        existing_key = self._existing_key()
        if self._action == "remove":
            action = "remove"
        elif existing_key is None:
            action = "add"
        else:
            action = "edit"
        text = build_editor_preview(
            self._watchlist,
            action,
            str(self._kind.value or "crypto"),
            self._key.value,
            self._ticker.value,
            self._name.value,
            selected_key=existing_key,
        )
        self._preview.update(Text(text) if text else Text(""))
        self._preview.display = bool(text)

    def _set_error(self, message: str) -> None:
        self._error.update(Text(message, style=EDITOR_COLOR_ERROR) if message else Text(""))

    def action_reload(self) -> None:
        """Re-read watchlist.toml and leave or enter read-only mode."""
        fresh = load_watchlist(self._path)
        self._watchlist = fresh
        self._pending_remove = None
        self._confirm.display = False
        if load_status(fresh) is LoadStatus.INVALID:
            self._apply_read_only(True)
            self.query_one("#editor-reload", Button).focus()
            return
        self._apply_read_only(False)
        self._set_error("")
        specs = fresh.all_specs()
        keys = [spec.key for spec in specs]
        chosen: Optional[str] = None
        self._loading = True
        try:
            self._existing.set_options(self._asset_options())
            if self._action == "add" or not keys:
                self._existing.value = EDITOR_NEW_VALUE
            else:
                chosen = (
                    self._selected_key
                    if self._selected_key in keys
                    else keys[0]
                )
                self._existing.value = chosen
        finally:
            self._loading = False
        if chosen is None:
            self._reset_new()
        else:
            self._load_asset(chosen)
        if self._action == "remove" and chosen is not None:
            self.query_one("#editor-remove", Button).focus()
        else:
            self._key.focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        if self._loading:
            return
        if event.select.id == "editor-existing":
            value = event.value
            if value == EDITOR_NEW_VALUE or value is None:
                self._reset_new()
            else:
                self._load_asset(str(value))
        elif event.select.id == "editor-kind":
            self._sync_kind()
            self._set_error("")
            self._update_preview()

    def on_input_changed(self, event: Input.Changed) -> None:
        if self._loading:
            return
        if event.input.id in ("editor-key", "editor-ticker", "editor-name"):
            self._update_preview()

    def _existing_key(self) -> str | None:
        value = self._existing.value
        if value is None or value == EDITOR_NEW_VALUE:
            return None
        return str(value)

    def _find_spec(self, key: str) -> Optional[AssetSpec]:
        lowered = key.lower()
        for spec in self._watchlist.all_specs():
            if spec.key.lower() == lowered:
                return spec
        return None

    def request_remove(self) -> None:
        """Show the removal confirmation for the selected asset."""
        if self._read_only:
            return
        key = self._existing_key()
        if key is None:
            self._set_error(t("wl_editor_select_asset"))
            return
        spec = self._find_spec(key)
        if spec is None:
            self._set_error(t("wl_asset_missing", key=key))
            return
        self._pending_remove = spec
        self._set_error("")
        self._confirm_text.update(
            Text(
                t("wl_confirm_remove_body", ticker=spec.ticker, name=spec.name, key=spec.key),
                style=EDITOR_COLOR_WARN,
            )
        )
        self._confirm.display = True
        self.query_one("#confirm-cancel", Button).focus()

    def cancel_remove(self) -> None:
        """Hide the removal confirmation and keep the editor open."""
        self._pending_remove = None
        self._confirm.display = False
        try:
            self.query_one("#editor-remove", Button).focus()
        except NoMatches:  # pragma: no cover - widget unmounted during teardown
            pass

    async def _save_candidate(self, candidate: Watchlist) -> bool:
        before = self._path.read_bytes() if self._path.exists() else None
        try:
            saved = save_watchlist(candidate, self._path)
        except WatchlistError as exc:
            self._set_error(str(exc))
            return False
        except OSError as exc:
            self._set_error(t("wl_save_error", error=exc))
            return False
        after = self._path.read_bytes() if self._path.exists() else b""
        backup = (
            self._path.with_name(self._path.name + ".bak")
            if before is not None and after != before
            else None
        )
        result = self._on_saved(saved, backup)
        if inspect.isawaitable(result):
            await result
        self.dismiss()
        return True

    async def submit_add(self) -> bool:
        """Validate and save a new asset from the form fields."""
        if self._read_only:
            return False
        try:
            candidate = add_asset(
                self._watchlist,
                str(self._kind.value or "crypto"),
                self._key.value,
                self._ticker.value,
                self._name.value,
            )
        except WatchlistError as exc:
            self._set_error(str(exc))
            return False
        return await self._save_candidate(candidate)

    async def submit_update(self) -> bool:
        """Validate and save edits to the selected asset."""
        if self._read_only:
            return False
        key = self._existing_key()
        if key is None:
            self._set_error(t("wl_editor_select_asset"))
            return False
        try:
            candidate = edit_asset(
                self._watchlist,
                key,
                str(self._kind.value or "crypto"),
                self._key.value,
                self._ticker.value,
                self._name.value,
            )
        except WatchlistError as exc:
            self._set_error(str(exc))
            return False
        return await self._save_candidate(candidate)

    async def _remove_by_key(self, key: str) -> bool:
        if self._read_only:
            return False
        try:
            candidate = remove_asset(self._watchlist, key)
        except WatchlistError as exc:
            self._set_error(str(exc))
            return False
        return await self._save_candidate(candidate)

    async def confirm_remove(self) -> bool:
        """Remove the asset only after request_remove() asked for confirmation."""
        spec = self._pending_remove
        if spec is None or self._read_only:
            return False
        saved = await self._remove_by_key(spec.key)
        if not saved:
            self.cancel_remove()
        return saved

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "editor-add":
            await self.submit_add()
        elif button_id == "editor-update":
            await self.submit_update()
        elif button_id == "editor-remove":
            self.request_remove()
        elif button_id == "editor-reload":
            self.action_reload()
        elif button_id == "editor-close":
            self.dismiss()
        elif button_id == "confirm-remove":
            await self.confirm_remove()
        elif button_id == "confirm-cancel":
            self.cancel_remove()

    def action_cancel(self) -> None:
        if self._pending_remove is not None:
            self.cancel_remove()
            return
        self.dismiss()
