"""Modal watchlist editor: add, edit and remove assets in watchlist.toml."""

import inspect
from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Select, Static

from dashboard.i18n import t
from dashboard.watchlist import (
    AssetSpec,
    Watchlist,
    WatchlistError,
    add_asset,
    default_watchlist_path,
    edit_asset,
    remove_asset,
    save_watchlist,
)

EDITOR_COLOR_ERROR = "#ff6b6b"
EDITOR_NEW_VALUE = "__new__"
EDITOR_KINDS = (
    ("crypto", "wl_kind_crypto"),
    ("stock", "wl_kind_stock"),
    ("psi20", "wl_kind_psi20"),
)


class WatchlistEditorScreen(ModalScreen[None]):
    """Small form to add, edit or remove assets and save watchlist.toml."""

    CSS_PATH = "styles.css"
    BINDINGS = [Binding("escape", "cancel", "Close", show=False)]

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

    def compose(self) -> ComposeResult:
        options = [(t("wl_editor_new"), EDITOR_NEW_VALUE)] + [
            (f"{spec.ticker} · {spec.name} ({spec.key})", spec.key)
            for spec in self._watchlist.all_specs()
        ]
        kind_options = [(t(label_key), value) for value, label_key in EDITOR_KINDS]
        with Vertical(id="editor-container"):
            yield Static(Text(t("wl_editor_title")), id="editor-title")
            yield Static(Text(t("wl_editor_note")), id="editor-note")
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
            yield Static("", id="editor-error")
            with Horizontal(id="editor-buttons"):
                yield Button(t("wl_editor_add"), id="editor-add", variant="primary")
                yield Button(t("wl_editor_update"), id="editor-update")
                yield Button(t("wl_editor_remove"), id="editor-remove", variant="error")
                yield Button(t("wl_editor_close"), id="editor-close")

    def on_mount(self) -> None:
        self._existing = self.query_one("#editor-existing", Select)
        self._kind = self.query_one("#editor-kind", Select)
        self._key = self.query_one("#editor-key", Input)
        self._ticker = self.query_one("#editor-ticker", Input)
        self._name = self.query_one("#editor-name", Input)
        self._error = self.query_one("#editor-error", Static)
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

    def _sync_kind(self) -> None:
        self._ticker.disabled = self._kind.value != "crypto"

    def _set_error(self, message: str) -> None:
        self._error.update(Text(message, style=EDITOR_COLOR_ERROR) if message else Text(""))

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

    def _existing_key(self) -> str | None:
        value = self._existing.value
        if value is None or value == EDITOR_NEW_VALUE:
            return None
        return str(value)

    async def _save_candidate(self, candidate: Watchlist) -> bool:
        had_file = self._path.exists()
        backup = (
            self._path.with_name(self._path.name + ".bak") if had_file else None
        )
        try:
            saved = save_watchlist(candidate, self._path)
        except WatchlistError as exc:
            self._set_error(str(exc))
            return False
        except OSError as exc:
            self._set_error(t("wl_save_error", error=exc))
            return False
        result = self._on_saved(saved, backup)
        if inspect.isawaitable(result):
            await result
        self.dismiss()
        return True

    async def submit_add(self) -> bool:
        """Validate and save a new asset from the form fields."""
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

    async def submit_remove(self) -> bool:
        """Remove the selected asset and its per-asset alert rules."""
        key = self._existing_key()
        if key is None:
            self._set_error(t("wl_editor_select_asset"))
            return False
        try:
            candidate = remove_asset(self._watchlist, key)
        except WatchlistError as exc:
            self._set_error(str(exc))
            return False
        return await self._save_candidate(candidate)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "editor-add":
            await self.submit_add()
        elif button_id == "editor-update":
            await self.submit_update()
        elif button_id == "editor-remove":
            await self.submit_remove()
        elif button_id == "editor-close":
            self.dismiss()

    def action_cancel(self) -> None:
        self.dismiss()
