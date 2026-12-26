"""Main dashboard screen layout."""

import asyncio
import inspect
import logging
import math
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.widgets import Footer, Input, Select, Static

from dashboard.analysis import technical_signal
from dashboard.alert_history import (
    build_alert_history_lines,
    join_alert_history_lines,
)
from dashboard.config import (
    ALERT_HISTORY_LIMIT,
    DETAIL_DEFAULT_PERIOD,
    DETAIL_PERIODS,
    INITIAL_REFRESH_DELAY_MAX_SECONDS,
    REFRESH_INTERVAL_SECONDS,
    REFRESH_JITTER_SECONDS,
    default_watchlist_path,
)
from dashboard.detail import build_detail_screen
from dashboard.i18n import t
from dashboard.logos import asset_accent
from dashboard.markets import (
    REASON_HOLIDAY,
    MarketStatus,
    holiday_name_key,
    market_for_symbol,
    market_status,
)
from dashboard.service import DashboardService
from dashboard.snapshot import build_snapshot_rows, export_service_snapshot
from dashboard.watchlist import AssetSpec, Watchlist, default_watchlist, load_watchlist
from dashboard.watchlist_editor import WatchlistEditorScreen
from dashboard.widgets import (
    AssetCard,
    AssetRow,
    build_quote_health_text,
    build_summary_bar,
    build_table_header,
    countdown_seconds,
    pro_column_widths,
    pro_columns_for_width,
    summarize_market,
    summarize_quote_health,
)


COLOR_ACCENT = "#22d3ee"
COLOR_STOCKS = "#38bdf8"
COLOR_PSI20 = "#f59e0b"
COLOR_MUTED = "#94a3b8"
COLOR_TEXT = "#e2e8f0"
COLOR_UP = "#00ffa3"
COLOR_WARN = "#ffd166"

# Minimum terminal width needed for three compact cards per row
COMPACT_THREE_COLUMN_MIN_WIDTH = 104

# Layout modes, cycled with the 'c' key; the first one is the default
LAYOUT_PROFESSIONAL = "professional"
LAYOUT_COMPACT = "compact"
LAYOUT_ICONS = "comfortable"
LAYOUT_CYCLE = (LAYOUT_PROFESSIONAL, LAYOUT_COMPACT, LAYOUT_ICONS)
LAYOUT_NOTIFICATION_KEYS = {
    LAYOUT_PROFESSIONAL: "layout_professional",
    LAYOUT_COMPACT: "layout_compact",
    LAYOUT_ICONS: "layout_icons",
}

# Sort modes cycled with the 's' key; watchlist order is the default.
SORT_WATCHLIST = "watchlist"
SORT_PERCENT = "percent"
SORT_SIGNAL = "signal"
SORT_TICKER = "ticker"
SORT_CYCLE = (SORT_WATCHLIST, SORT_PERCENT, SORT_SIGNAL, SORT_TICKER)
SORT_LABEL_KEYS = {
    SORT_WATCHLIST: "sort_watchlist",
    SORT_PERCENT: "sort_percent",
    SORT_SIGNAL: "sort_signal",
    SORT_TICKER: "sort_ticker",
}

logger = logging.getLogger(__name__)


def _market_status_summary(status: MarketStatus) -> str:
    """Localized one-line market state: open/closed, time and reason."""
    if status.is_open:
        text = t("market_open")
        if status.close_time is not None:
            text += " · " + t(
                "market_closes_at", time=status.close_time.strftime("%H:%M")
            )
        if status.early_close:
            text += t("market_early_close_suffix")
        return text
    if status.reason == REASON_HOLIDAY and status.holiday_id:
        name = t(holiday_name_key(status.market, status.holiday_id))
        return t("market_closed") + " · " + t("market_holiday", name=name)
    text = t("market_closed")
    if status.next_change is not None:
        text += " · " + t(
            "market_opens_at", time=status.open_time.strftime("%H:%M")
        )
    return text


def _section_title(
    label: str,
    accent: str,
    count: int,
    *,
    plain: bool = False,
    market: Optional[MarketStatus] = None,
) -> Text:
    title = Text()
    if not plain:
        title.append("▰▰ ", style=accent)
    title.append(label, style=f"bold {accent}")
    title.append("   " + t("assets_count", count=count), style=COLOR_MUTED)
    if market is not None:
        color = COLOR_UP if market.is_open else COLOR_WARN
        title.append("   ·   " + _market_status_summary(market), style=color)
    return title


def _section_market_status(specs: Sequence[AssetSpec]) -> Optional[MarketStatus]:
    """Market status for a section; None when it mixes more than one market."""
    if not specs:
        return None
    markets = {market_for_symbol(spec.key) for spec in specs}
    if len(markets) != 1:
        return None
    return market_status(markets.pop(), datetime.now(timezone.utc))


def _back_text() -> Text:
    back = Text()
    back.append(t("back_bar"), style=f"bold {COLOR_ACCENT}")
    back.append("   ·   " + t("detail_hint"), style=COLOR_MUTED)
    return back


def _history_back_text() -> Text:
    back = Text()
    back.append(t("back_bar"), style=f"bold {COLOR_ACCENT}")
    back.append("   ·   " + t("history_hint"), style=COLOR_MUTED)
    return back


def _startup_refresh_delay() -> float:
    """Random 0–30 s delay before the first refresh to desynchronise instances."""
    return random.uniform(0.0, INITIAL_REFRESH_DELAY_MAX_SECONDS)


def _cycle_refresh_delay() -> float:
    """Base refresh interval with a small random jitter per cycle."""
    return REFRESH_INTERVAL_SECONDS + random.uniform(
        -REFRESH_JITTER_SECONDS, REFRESH_JITTER_SECONDS
    )


class DashboardScreen(Screen):
    """Main dashboard screen for crypto and stocks.

    Three layouts are available, cycled with the 'c' key:
    - professional (default): single-line table without logos or icons; coloured
      asset bar and name, price, 24h change, signal, RSI, sparkline and metadata
    - compact: three columns when wide enough, short cards with accent bar
      (no full border), scrolling when the list is taller than the terminal
    - icons: two-column tall rounded cards with 8-bit pixel logos
    """

    CSS_PATH = "styles.css"

    def __init__(
        self,
        service: DashboardService,
        watchlist_path: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._watchlist_path = watchlist_path
        self._watchlist_error_shown = False
        self._cards: dict[str, object] = {}
        self._clock: Optional[Static] = None
        self._status: Optional[Static] = None
        self._summary_bar: Optional[Static] = None
        self._refresh_task: Optional[asyncio.Task] = None
        self._next_refresh_delay = float(REFRESH_INTERVAL_SECONDS)
        self._layout = LAYOUT_PROFESSIONAL
        self._pro_columns: tuple[str, ...] = ()
        self._pro_widths: tuple[int, ...] = ()
        self._cols = 2
        self._rebuild_lock = asyncio.Lock()
        self._last_toast_cycle_id: Optional[int] = None
        self._detail_body: Optional[Static] = None
        self._detail_open = False
        self._detail_period = DETAIL_DEFAULT_PERIOD
        self._history_body: Optional[Static] = None
        self._history_open = False
        self._history_scroll = 0
        self._history_alerts: list = []
        self._history_available = True
        self._history_lines: list[Text] = []
        self._last_market_sig: Optional[tuple] = None
        self._filter = ""
        self._sort = SORT_WATCHLIST
        self._filter_input: Optional[Input] = None
        self.selected_key: Optional[str] = None

    def _watchlist(self) -> Watchlist:
        """Return the service watchlist, or built-in defaults for lightweight fakes."""
        watchlist = getattr(self._service, "watchlist", None)
        return watchlist if isinstance(watchlist, Watchlist) else default_watchlist()

    def compose(self) -> ComposeResult:
        watchlist = self._watchlist()
        yield Horizontal(
            Static(
                Text(t("app_title_upper"), style=f"bold {COLOR_ACCENT}"),
                id="app-title",
            ),
            Static(id="clock"),
            id="top-bar",
        )
        yield Static(id="summary-bar")
        yield Input(
            id="filter-input",
            placeholder=t("filter_placeholder"),
        )
        with ScrollableContainer(id="board"):
            yield Static(
                _section_title(
                    t("section_crypto"), COLOR_ACCENT, len(watchlist.crypto), plain=True
                ),
                classes="section-title",
                id="crypto-title",
            )
            yield Vertical(id="crypto-section")
            yield Static(
                _section_title(
                    t("section_stocks"),
                    COLOR_STOCKS,
                    len(watchlist.stocks),
                    plain=True,
                    market=_section_market_status(watchlist.stocks),
                ),
                classes="section-title",
                id="stocks-title",
            )
            yield Vertical(id="stocks-section")
            yield Static(
                _section_title(
                    t("section_psi20"),
                    COLOR_PSI20,
                    len(watchlist.psi20),
                    plain=True,
                    market=_section_market_status(watchlist.psi20),
                ),
                classes="section-title",
                id="psi20-title",
            )
            yield Vertical(id="psi20-section")
            yield Static(id="empty-state")
        with Vertical(id="asset-detail"):
            yield Static(_back_text(), id="detail-back")
            yield Static(id="detail-body")
        with Vertical(id="alert-history"):
            yield Static(_history_back_text(), id="history-back")
            yield Static(id="history-body")
        yield Static(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        self._clock = self.query_one("#clock", Static)
        self._status = self.query_one("#status-bar", Static)
        self._summary_bar = self.query_one("#summary-bar", Static)
        self._detail_body = self.query_one("#detail-body", Static)
        self._history_body = self.query_one("#history-body", Static)
        self._filter_input = self.query_one("#filter-input", Input)
        self._filter_input.display = False
        self._filter_input.can_focus = False
        self._filter_input.blur()
        if self._detail_open:
            self.set_class(True, "detail-open")
        if self._history_open:
            self.set_class(True, "history-open")

        self._update_mode_texts()
        await self._request_rebuild()
        self._update_clock()
        self._update_status()
        watchlist = self._watchlist()
        if watchlist.error and not self._watchlist_error_shown:
            self._watchlist_error_shown = True
            self.notify(
                t("watchlist_prefix", error=watchlist.error),
                severity="error",
                timeout=5,
            )
        self.set_interval(1.0, self._tick)
        self._refresh_task = asyncio.create_task(self._auto_refresh_loop())

    async def on_unmount(self) -> None:
        """Stop auto-refresh when the screen is unmounted."""
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            try:
                await self._refresh_task
            except asyncio.CancelledError:
                pass

    async def on_resize(self, event) -> None:
        """Rebuild rows when the active layout's column set changes."""
        width = getattr(event, "size", self.size).width
        self._update_summary(width)
        if self._cards:
            if self._layout == LAYOUT_PROFESSIONAL:
                columns = pro_columns_for_width(width)
                widths = pro_column_widths(columns, width - 4)
                if columns != self._pro_columns or widths != self._pro_widths:
                    await self._request_rebuild()
            elif self._layout == LAYOUT_COMPACT and self._columns(width) != self._cols:
                await self._request_rebuild()
        self._update_detail_view(width)
        self._update_history_view(width)

    async def _auto_refresh_loop(self) -> None:
        """Delay startup, then fetch on startup and refresh with per-cycle jitter."""
        await asyncio.sleep(_startup_refresh_delay())
        while True:
            logger.info("Auto-refresh cycle starting")
            await self._service.refresh_all()
            self._populate_assets()
            self._update_mode_texts()
            self._next_refresh_delay = _cycle_refresh_delay()
            self._update_status()
            self._update_clock()
            await asyncio.sleep(self._next_refresh_delay)

    def _tick(self) -> None:
        self._update_clock()
        self._update_status()
        self._update_market_status_if_changed()

    def _market_signature(self) -> tuple:
        watchlist = self._watchlist()
        return (
            _section_market_status(watchlist.stocks),
            _section_market_status(watchlist.psi20),
        )

    def _update_market_status_if_changed(self) -> None:
        """Refresh section titles when a market opens or closes between cycles."""
        signature = self._market_signature()
        if signature == self._last_market_sig:
            return
        self._last_market_sig = signature
        self._update_mode_texts()

    def _columns(self, width: Optional[int] = None) -> int:
        """Number of compact card columns for the terminal width."""
        available = width if width is not None else self.size.width
        return 3 if available >= COMPACT_THREE_COLUMN_MIN_WIDTH else 2

    def _card_row(self, specs: list[AssetSpec], *, is_crypto: bool, compact: bool) -> Horizontal:
        cards: list = [
            AssetCard(spec.key, is_crypto=is_crypto, compact=compact, spec=spec)
            for spec in specs
        ]
        while len(cards) < self._cols:
            cards.append(
                Static(classes="card-spacer compact" if compact else "card-spacer")
            )
        classes = "card-row compact" if compact else "card-row"
        return Horizontal(*cards, classes=classes)

    async def _request_rebuild(self) -> None:
        """Serialise layout rebuilds triggered by toggles or resizes."""
        async with self._rebuild_lock:
            await self._rebuild_layout()
        self.call_after_refresh(self._scroll_selected_into_view)

    async def _rebuild_layout(self) -> None:
        """Rebuild the table rows or card rows for the active layout."""
        compact = self._layout == LAYOUT_COMPACT
        if compact:
            self._cols = self._columns()
        elif self._layout == LAYOUT_ICONS:
            self._cols = 2
        if self._layout == LAYOUT_PROFESSIONAL:
            self._pro_columns = pro_columns_for_width(self.size.width)
            self._pro_widths = pro_column_widths(self._pro_columns, self.size.width - 4)

        watchlist = self._watchlist()
        sections = [
            ("crypto-title", "crypto-section", self._visible_specs(watchlist.crypto), True),
            ("stocks-title", "stocks-section", self._visible_specs(watchlist.stocks), False),
            ("psi20-title", "psi20-section", self._visible_specs(watchlist.psi20), False),
        ]
        has_any = False
        for title_id, section_id, specs, is_crypto in sections:
            title = self.query_one(f"#{title_id}", Static)
            section = self.query_one(f"#{section_id}", Vertical)
            show = bool(specs)
            has_any = has_any or show
            title.display = show
            section.display = show
            await section.remove_children()
            if not show:
                continue
            if self._layout == LAYOUT_PROFESSIONAL:
                children: list = [
                    Static(
                        build_table_header(self._pro_columns, self._pro_widths),
                        classes="pro-header",
                    )
                ]
                children.extend(
                    AssetRow(
                        spec.key,
                        is_crypto=is_crypto,
                        columns=self._pro_columns,
                        widths=self._pro_widths,
                        spec=spec,
                    )
                    for spec in specs
                )

            else:
                children = [
                    self._card_row(specs[i:i + self._cols], is_crypto=is_crypto, compact=compact)
                    for i in range(0, len(specs), self._cols)
                ]
            await section.mount_all(children)

        empty = self.query_one("#empty-state", Static)
        empty.display = not has_any
        if not has_any:
            message = (
                t("filter_empty", query=self._filter)
                if self._filter
                else t("empty_watchlist")
            )
            empty.update(Text(message, style=COLOR_MUTED))

        cards: dict[str, object] = {}
        if self._layout == LAYOUT_PROFESSIONAL:
            for row in self.query(AssetRow):
                cards[row.key] = row
        else:
            for card in self.query(AssetCard):
                cards[card.key] = card
        self._cards = cards
        self._ensure_selection()
        self._populate_assets()
        self._update_mode_texts()

    def _populate_assets(self) -> None:
        quotes = self._service.all_quotes()
        alerted = set(getattr(self._service, "alerted_assets", None) or ())
        recent = set(getattr(self._service, "recent_alert_assets", None) or ())
        history_getter = getattr(self._service, "get_price_history", None)

        def history_for(key: str) -> Sequence[float]:
            return history_getter(key) if callable(history_getter) else []

        rows = build_snapshot_rows(
            self._watchlist(), quotes, history_for, keys=self._cards.keys()
        )
        by_key = {row.asset: row for row in rows}
        for key, card in self._cards.items():
            row = by_key.get(key)
            if row is None:
                card.update_quote(quotes.get(key), history_for(key))
            else:
                card.update_quote(row.quote, list(row.history))
            if hasattr(card, "set_class"):
                card.set_class(key in alerted, "alert")
                card.set_class(
                    key not in alerted and key in recent, "alert-recent"
                )
        self._apply_selection()
        self._maybe_show_alert_toast()
        self._update_summary()
        self._update_detail_view()

    def _update_summary(self, width: Optional[int] = None) -> None:
        """Refresh the whole-watchlist 24h summary bar for the given width."""
        if self._summary_bar is None:
            return
        watchlist = self._watchlist()
        getter = getattr(self._service, "all_quotes", None)
        quotes = (getter() or {}) if callable(getter) else {}
        summary = summarize_market(watchlist.all_specs(), quotes)
        available = width if width is not None else self.size.width
        self._summary_bar.update(
            build_summary_bar(summary, max(1, int(available or 80) - 2))
        )

    def export_snapshot(self) -> bool:
        """Export the current snapshot to CSV and JSON under the state dir."""
        try:
            paths = export_service_snapshot(self._service, self._watchlist())
        except OSError as exc:
            logger.error("Snapshot export failed: %s", exc)
            self.notify(
                t("export_failed", error=exc), severity="error", timeout=5
            )
            return False
        self.notify(
            t("export_saved", csv_path=paths.csv, json_path=paths.json), timeout=4
        )
        return True

    def _visible_specs(self, specs: Sequence[AssetSpec]) -> list[AssetSpec]:
        """Filter by ticker or name and apply the active sort mode."""
        result = list(specs)
        query = self._filter.strip().casefold()
        if query:
            result = [
                spec
                for spec in result
                if query in (spec.ticker or "").casefold()
                or query in (spec.name or "").casefold()
            ]
        if self._sort == SORT_WATCHLIST or not result:
            return result
        quotes = {}
        if self._sort == SORT_PERCENT:
            getter = getattr(self._service, "all_quotes", None)
            quotes = (getter() or {}) if callable(getter) else {}
        return sorted(result, key=lambda spec: self._sort_key(spec, quotes))
        return result

    def _sort_key(self, spec: AssetSpec, quotes: dict) -> tuple:
        if self._sort == SORT_PERCENT:
            quote = quotes.get(spec.key)
            value = getattr(quote, "change_percent_24h", None) if quote is not None else None
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(float(value))
            ):
                return (0, -float(value))
            return (1, 0.0)
        if self._sort == SORT_SIGNAL:
            getter = getattr(self._service, "get_price_history", None)
            history = getter(spec.key) if callable(getter) else []
            signal = technical_signal(history) if history else None
            if signal is None:
                return (1, 0)
            return (0, -signal.score)
        ticker = (spec.ticker or "").strip().casefold()
        if not ticker:
            return (1, "")
        return (0, ticker)

    def _visible_keys(self) -> list[str]:
        watchlist = self._watchlist()
        keys: list[str] = []
        for specs in (watchlist.crypto, watchlist.stocks, watchlist.psi20):
            keys.extend(spec.key for spec in self._visible_specs(specs))
        return keys

    def _ensure_selection(self) -> None:
        keys = self._visible_keys()
        if not keys:
            self.selected_key = None
        elif self.selected_key not in keys:
            self.selected_key = keys[0]

    def _scroll_selected_into_view(self) -> None:
        card = self._cards.get(self.selected_key) if self.selected_key else None
        if card is not None and hasattr(card, "scroll_visible"):
            card.scroll_visible(animate=False)

    def _apply_selection(self, *, scroll: bool = False) -> None:
        for key, card in self._cards.items():
            selected = key == self.selected_key
            if hasattr(card, "set_class"):
                card.set_class(selected, "selected")
            if isinstance(card, AssetCard) and not card.compact:
                accent = COLOR_ACCENT if selected else asset_accent(card.key)
                card.styles.border = ("round", accent)
                card.styles.border_title_color = accent
        if scroll:
            self._scroll_selected_into_view()

    def _move_selection(self, delta: int) -> None:
        keys = self._visible_keys()
        if not keys:
            return
        self._ensure_selection()
        if self.selected_key is None:
            return
        index = keys.index(self.selected_key)
        new_key = keys[max(0, min(len(keys) - 1, index + delta))]
        if new_key == self.selected_key:
            return
        self.selected_key = new_key
        self._apply_selection(scroll=not self._detail_open)
        self._update_detail_view()

    def _update_detail_view(self, width: Optional[int] = None) -> None:
        if not self._detail_open or self._detail_body is None:
            return
        if not self.selected_key:
            self._detail_body.update(Text("—", style=COLOR_MUTED))
            return
        getter = getattr(self._service, "get_detail_data", None)
        if not callable(getter):
            self._detail_body.update(
                Text(t("no_detail_data"), style=COLOR_MUTED)
            )
            return
        data = getter(self.selected_key, self._detail_period)
        view_width = width if width is not None else self.size.width
        body_width = max(1, int(view_width) - 2)
        body_height = max(1, int(self.size.height) - 1)
        self._detail_body.update(build_detail_screen(data, body_width, body_height))

    def _history_available_now(self) -> bool:
        """Whether the service can read stored alert history right now."""
        value = getattr(self._service, "history_available", None)
        if isinstance(value, bool):
            return value
        if callable(value):
            try:
                return bool(value())
            except Exception:  # noqa: BLE001 - UI must not break
                return False
        return getattr(self._service, "history_store", None) is not None

    async def _refresh_history(self) -> None:
        """Read up to ALERT_HISTORY_LIMIT alerts from the service."""
        self._history_scroll = 0
        self._history_alerts = []
        getter = getattr(self._service, "recent_alerts", None)
        if not self._history_available_now() or not callable(getter):
            self._history_available = False
            return
        try:
            result = getter(limit=ALERT_HISTORY_LIMIT)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:  # noqa: BLE001 - read-only view must not break
            logger.warning("Alert history read failed: %s", exc)
            self._history_available = False
            return
        self._history_alerts = list(result or [])[:ALERT_HISTORY_LIMIT]
        self._history_available = self._history_available_now()

    def _update_history_back_text(self) -> None:
        try:
            back = self.query_one("#history-back", Static)
        except NoMatches:  # unmounted lightweight tests
            return
        back.update(_history_back_text())

    def _update_history_view(self, width: Optional[int] = None) -> None:
        if not self._history_open or self._history_body is None:
            return
        view_width = width if width is not None else self.size.width
        body_width = max(1, int(view_width) - 2)
        body_height = max(1, int(self.size.height) - 1)
        self._history_lines = build_alert_history_lines(
            self._history_alerts,
            self._watchlist(),
            body_width,
            available=self._history_available,
        )
        self._render_history()

    def _render_history(self) -> None:
        """Render the cached history lines at the current scroll offset."""
        if self._history_body is None:
            return
        body_height = max(1, int(self.size.height) - 1)
        max_scroll = max(0, len(self._history_lines) - body_height)
        self._history_scroll = max(0, min(self._history_scroll, max_scroll))
        self._history_body.update(
            join_alert_history_lines(
                self._history_lines, body_height, self._history_scroll
            )
        )

    def _scroll_history(self, delta: int) -> None:
        if not self._history_open:
            return
        body_height = max(1, int(self.size.height) - 1)
        max_scroll = max(0, len(self._history_lines) - body_height)
        new_scroll = max(0, min(self._history_scroll + delta, max_scroll))
        if new_scroll != self._history_scroll:
            self._history_scroll = new_scroll
            self._render_history()

    def _set_history_open(self, open_: bool) -> None:
        self._history_open = open_
        self.set_class(open_, "history-open")
        if open_ and self._filter_input is not None:
            self._filter_input.can_focus = False
            self._filter_input.display = False
            self._filter_input.blur()
        if open_:
            self._history_scroll = 0
            self._update_history_view()
        else:
            self.call_after_refresh(self._scroll_selected_into_view)

    def _set_detail_open(self, open_: bool) -> None:
        self._detail_open = open_
        self.set_class(open_, "detail-open")
        if open_ and self._filter_input is not None:
            self._filter_input.can_focus = False
            self._filter_input.display = False
            self._filter_input.blur()
        if open_:
            self._update_detail_view()
        else:
            self.call_after_refresh(self._scroll_selected_into_view)

    def on_click(self, event) -> None:
        """Open an asset on a single click; the back bar closes the detail view."""
        widget = getattr(event, "widget", None)
        while widget is not None:
            if getattr(widget, "id", None) == "history-back":
                if self._history_open:
                    self._set_history_open(False)
                event.stop()
                return
            if getattr(widget, "id", None) == "detail-back":
                if self._detail_open:
                    self._set_detail_open(False)
                event.stop()
                return
            key = getattr(widget, "key", None)
            if (
                not self._detail_open
                and not self._history_open
                and key in self._cards
            ):
                self.selected_key = key
                self._apply_selection(scroll=False)
                self._set_detail_open(True)
                event.stop()
                return
            widget = getattr(widget, "parent", None)

    def _maybe_show_alert_toast(self) -> None:
        """Show one toast per evaluated cycle that produced alerts (render only)."""
        if not getattr(self._service, "notifications_enabled", True):
            return
        alerts = list(getattr(self._service, "last_cycle_alerts", None) or ())
        if not alerts:
            return
        cycle_id = int(getattr(self._service, "last_alert_cycle_id", 0) or 0)
        if (
            self._last_toast_cycle_id is not None
            and cycle_id <= self._last_toast_cycle_id
        ):
            return
        self._last_toast_cycle_id = cycle_id
        lines = [
            str(getattr(alert, "message", alert)) for alert in alerts[:5]
        ]
        self.notify(
            "\n".join(lines),
            title=t("alerts_toast_title", count=len(alerts)),
            severity="warning",
            timeout=6,
        )

    def _update_mode_texts(self) -> None:
        """Titles reflect the active layout (no decorative icons in table mode)."""
        try:
            title = self.query_one("#app-title", Static)
        except NoMatches:  # unmounted lightweight tests
            return
        plain = self._layout == LAYOUT_PROFESSIONAL
        app_title = t("app_title_upper")
        title.update(
            Text(
                app_title if plain else f"◈ {app_title}",
                style=f"bold {COLOR_ACCENT}",
            )
        )
        watchlist = self._watchlist()
        crypto_specs = self._visible_specs(watchlist.crypto)
        stocks_specs = self._visible_specs(watchlist.stocks)
        psi20_specs = self._visible_specs(watchlist.psi20)
        crypto_title = self.query_one("#crypto-title", Static)
        crypto_title.update(
            _section_title(
                t("section_crypto"), COLOR_ACCENT, len(crypto_specs), plain=plain
            )
        )
        stocks_title = self.query_one("#stocks-title", Static)
        stocks_title.update(
            _section_title(
                t("section_stocks"),
                COLOR_STOCKS,
                len(stocks_specs),
                plain=plain,
                market=_section_market_status(stocks_specs) if stocks_specs else None,
            )
        )
        psi20_title = self.query_one("#psi20-title", Static)
        psi20_title.update(
            _section_title(
                t("section_psi20"),
                COLOR_PSI20,
                len(psi20_specs),
                plain=plain,
                market=_section_market_status(psi20_specs) if psi20_specs else None,
            )
        )

    def _update_back_text(self) -> None:
        try:
            back = self.query_one("#detail-back", Static)
        except NoMatches:  # unmounted lightweight tests
            return
        back.update(_back_text())

    async def refresh_language(self) -> None:
        """Re-render all visible labels after a runtime language change."""
        if self._filter_input is not None:
            self._filter_input.placeholder = t("filter_placeholder")
        self._update_mode_texts()
        self._update_back_text()
        self._update_history_back_text()
        self._update_history_view()
        await self._request_rebuild()
        self._update_clock()
        self._update_status()
        if self._detail_open:
            self._update_detail_view()

    def _update_clock(self) -> None:
        if self._clock is None:
            return
        clock = Text()
        if self._service.is_cycle_in_progress():
            clock.append("◌ " + t("clock_syncing"), style=f"bold {COLOR_WARN}")
        else:
            clock.append("● " + t("clock_live"), style=f"bold {COLOR_UP}")
        clock.append("  ")
        clock.append(datetime.now().strftime("%H:%M:%S"), style=f"bold {COLOR_TEXT}")
        self._clock.update(clock)

    def _update_status(self) -> None:
        if self._status is None:
            return
        base = Text()
        if self._service.is_cycle_in_progress():
            base.append(t("status_refreshing"), style=COLOR_WARN)
        else:
            last = self._service.last_cycle_end()
            if last is None:
                base.append(t("status_idle"), style=COLOR_MUTED)
            else:
                elapsed = time.monotonic() - last
                remaining = countdown_seconds(elapsed, self._next_refresh_delay)
                base.append(t("status_next_refresh"), style=COLOR_MUTED)
                base.append(f"{remaining}s", style=f"bold {COLOR_TEXT}")
                base.append(t("status_last_update"), style=COLOR_MUTED)
                base.append(
                    f"{elapsed:.0f}s" + t("status_ago_suffix"),
                    style=f"bold {COLOR_TEXT}",
                )
        quotes_getter = getattr(self._service, "all_quotes", None)
        quotes = (quotes_getter() or {}) if callable(quotes_getter) else {}
        health = build_quote_health_text(summarize_quote_health(quotes))

        def compose(include_health: bool) -> Text:
            text = Text()
            text.append_text(base)
            if include_health and health is not None:
                text.append("   ·   ", style=COLOR_MUTED)
                text.append_text(health)
            if self._sort != SORT_WATCHLIST:
                sort_label = t(SORT_LABEL_KEYS[self._sort])
                text.append(
                    "   ·   " + t("status_sort", sort=sort_label),
                    style=COLOR_MUTED,
                )
            if self._filter:
                text.append(
                    "   ·   " + t("status_filter", query=self._filter),
                    style=COLOR_WARN,
                )
            return text

        status = compose(False)
        if health is not None:
            full = compose(True)
            available = int(self.size.width or 80) - 2
            if full.cell_len <= available:
                status = full
        self._status.update(status)

    def _watchlist_file_path(self) -> Path:
        if self._watchlist_path is not None:
            return self._watchlist_path
        return default_watchlist_path()

    def open_watchlist_editor(self, action: str = "edit") -> None:
        """Open the watchlist editor modal for add, edit or remove."""
        path = self._watchlist_file_path()
        self.app.push_screen(
            WatchlistEditorScreen(
                self._watchlist(),
                self._handle_watchlist_saved,
                path=path,
                action=action,
                selected_key=self.selected_key,
            )
        )

    async def _handle_watchlist_saved(
        self, watchlist: Watchlist, backup: Optional[Path]
    ) -> None:
        setter = getattr(self._service, "set_watchlist", None)
        if callable(setter):
            await setter(watchlist)
        await self._request_rebuild()
        self._update_status()
        path = self._watchlist_file_path()
        if backup is not None:
            message = t("wl_editor_saved", path=path, backup=backup)
        else:
            message = t("wl_editor_saved_new", path=path)
        self.notify(message, timeout=6)

    async def action_refresh(self) -> None:
        """Trigger a manual refresh."""
        logger.info("Manual refresh triggered")
        self._update_status()
        await self._service.refresh_all()
        self._populate_assets()
        self._update_mode_texts()
        self._update_status()
        self._update_clock()

    async def action_reload_watchlist(self) -> None:
        """Reload watchlist.toml with 'w'; keep the previous list if invalid."""
        logger.info("Manual watchlist reload triggered")
        new_watchlist = load_watchlist(self._watchlist_path)
        if new_watchlist.error:
            logger.error("Watchlist reload rejected: %s", new_watchlist.error)
            self.notify(
                t("watchlist_prefix", error=new_watchlist.error),
                severity="error",
                timeout=5,
            )
            return
        await self._service.set_watchlist(new_watchlist)
        self._update_mode_texts()
        await self._request_rebuild()
        self._update_status()
        self.notify(t("watchlist_reloaded"), timeout=2)

    async def action_open_filter(self) -> None:
        """Show and focus the filter input with '/'."""
        if self._detail_open or self._history_open:
            return
        if self._filter_input is None:
            try:
                self._filter_input = self.query_one("#filter-input", Input)
            except NoMatches:
                return
        self._filter_input.can_focus = True
        self._filter_input.display = True
        self._filter_input.focus()

    async def on_input_changed(self, event: Input.Changed) -> None:
        """Apply the filter live as the user types."""
        if getattr(event.input, "id", None) != "filter-input":
            return
        if event.value == self._filter:
            return
        self._filter = event.value
        await self._request_rebuild()
        self._update_status()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Accept the filter and close the input; the filter stays active."""
        if getattr(event.input, "id", None) != "filter-input":
            return
        event.stop()
        event.input.can_focus = False
        event.input.display = False
        event.input.blur()
        self._update_status()

    def _clear_filter(self) -> None:
        """Clear the active filter, hide the input and rebuild the board."""
        self._filter = ""
        if self._filter_input is not None:
            self._filter_input.value = ""
            self._filter_input.can_focus = False
            self._filter_input.display = False
            self._filter_input.blur()
        self._update_status()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._request_rebuild())

    async def action_cycle_sort(self) -> None:
        """Cycle the asset sort: watchlist, 24h %, signal score, ticker."""
        index = SORT_CYCLE.index(self._sort)
        self._sort = SORT_CYCLE[(index + 1) % len(SORT_CYCLE)]
        await self._request_rebuild()
        self._update_status()

    async def action_toggle_layout(self) -> None:
        """Cycle professional table -> compact cards -> icon cards."""
        index = LAYOUT_CYCLE.index(self._layout)
        self._layout = LAYOUT_CYCLE[(index + 1) % len(LAYOUT_CYCLE)]
        self._update_mode_texts()
        await self._request_rebuild()
        self._update_status()
        self.notify(t(LAYOUT_NOTIFICATION_KEYS[self._layout]), timeout=2)

    def action_select_next(self) -> None:
        """Move selection down, or scroll the open alert history."""
        if self._history_open:
            self._scroll_history(1)
            return
        self._move_selection(1)

    def action_select_previous(self) -> None:
        """Move selection up, or scroll the open alert history."""
        if self._history_open:
            self._scroll_history(-1)
            return
        self._move_selection(-1)

    def action_toggle_detail(self) -> None:
        """Open or close the full-screen asset detail view."""
        if self._history_open:
            return
        self._set_detail_open(not self._detail_open)

    async def action_toggle_alert_history(self) -> None:
        """Open the read-only alert history, or close it when already open."""
        if self._detail_open:
            return
        if self._filter_input is not None and (
            self._filter_input.display or self._filter_input.has_focus
        ):
            return
        if isinstance(self.focused, (Input, Select)):
            return
        app = getattr(self, "app", None)
        if app is not None and getattr(app, "screen", None) is not self:
            return
        if self._history_open:
            self._set_history_open(False)
            return
        await self._refresh_history()
        self._set_history_open(True)

    def action_close_detail(self) -> None:
        """Close history/detail if open, otherwise clear the active filter."""
        if self._history_open:
            self._set_history_open(False)
            return
        if self._detail_open:
            self._set_detail_open(False)
            return
        input_open = self._filter_input is not None and bool(self._filter_input.display)
        if self._filter or input_open:
            self._clear_filter()

    def action_cycle_detail_period(self) -> None:
        """Cycle the detail chart period: 60 -> 120 -> 240 bars."""
        index = DETAIL_PERIODS.index(self._detail_period)
        self._detail_period = DETAIL_PERIODS[(index + 1) % len(DETAIL_PERIODS)]
        self._update_detail_view()

    def action_quit(self) -> None:
        """Quit the application."""
        self.app.exit()
