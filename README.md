# Crypto & Stocks Terminal Dashboard

A visually striking terminal (TUI) dashboard showing live prices for a configurable watchlist of cryptocurrencies and stocks, built with Python + Textual. Built-in defaults are 4 cryptocurrencies, 10 US stocks and 5 Portuguese PSI-20 stocks (CTT, Galp, Pharol, REN, EDP). The interface is available in European Portuguese and English.

## Features

- **Configurable watchlist:** edit a TOML file to choose assets, order, display tickers and names; missing file uses built-in defaults (Bitcoin, Ethereum, Solana, Zcash; AMD, ANT, NVDA, TSLA, META, SPCX, AAPL, IBM, GOOGL, SNDK; CTT, Galp, Pharol, REN, EDP)
- **PSI-20 section:** the five Lisbon-listed stocks (CTT, Galp, Pharol, REN, EDP) appear in their own PSI-20 section below the US stocks, with 8-bit pixel-art logos and Yahoo Finance symbols `CTT.LS`, `GALP.LS`, `PHR.LS`, `RENE.LS`, `EDP.LS`; prices for `.LS` symbols are shown in euros (`€`) in tables, cards, detail view and alerts
- **Cryptocurrencies:** via CoinGecko, free, no API key required; an optional free CoinGecko Demo API key is read from `COINGECKO_API_KEY`
- **Stocks:** via Yahoo Finance, free, no API key
- **Neon trading-floor UI:** dark theme, brand-coloured assets, 8-bit pixel-art logos (half-block characters), sparkline mini-charts, live clock and refresh countdown
- **Market summary bar:** one line under the top bar shows the whole watchlist at a glance: assets up, down and flat (▲/▼/■), the average 24h change, the best and the worst asset of the day with their 24h change (when the best and the worst are the same asset, because only one asset has a valid change or all changes are equal, only the best is shown). It counts every watchlist asset with a numeric 24h change (live, cached or stale quotes), ignores the active filter/sort, refreshes with each cycle and hides in the detail view. On narrow terminals it leaves out the best/worst parts when they do not fit, keeping the counts and average; only a very narrow terminal truncates the line with an ellipsis
- **Three layouts, cycled with `c`:**
  - **Professional table (default):** no icons or logos — one dense line per asset filling the full terminal width (extra space shared by columns), with a coloured bar, coloured ticker/name, right-aligned values, price, 24h %, signal, RSI, EMA gap % (EMA 9 vs EMA 21), sparkline, source, updated time and status (columns adapt to terminal width); extreme RSI values carry a `!` text marker and colour: `!72.4` overbought (amber `>= 70`), `!28.1` oversold (cyan `<= 30`), neutral values stay plain (a full 100.0 shows `!100` to fit the column); at 136+ columns it also shows MACD histogram % and volume
  - **Compact cards:** 3 columns when wide enough, short cards with accent bar (scrolls when the list is taller than the terminal)
  - **Icon cards:** 2 columns, tall rounded cards with 8-bit pixel logos; each card shows ticker/name, price, 24h change, signal and sparkline, plus RSI and EMA gap (9 vs 21) beside the sparkline when the card width allows (at 80 columns the sparkline shortens to keep RSI visible; the gap joins from about 120 columns, where the sparkline shortens a little more); compact cards add RSI only when the text block has spare width
- **Real sparkline history:** 7 days for crypto (one batched CoinGecko `/coins/markets` call with `sparkline=true`) and 5 days for stocks (Yahoo `range=5d&interval=15m`), seeded on first refresh and refreshed hourly while quotes refresh about every 60 s
- **Technical signal:** each card shows ▲ COMPRA / ▼ VENDA / ■ MANTER from a composite score (RSI 14, EMA 9 vs 21, momentum, trend) on the price history — informational only, not financial advice
- **Full-screen asset detail view:** select an asset with Up/Down or j/k and press Enter, or click it once with the mouse, to replace the dashboard with a full-screen view: pixel logo, header with price/24h/signal/status and an explicit period line (`Período 60 barras` / `Period 60 bars`, or `80/240 barras` when fewer bars are stored), a large Braille line/area chart from stored canonical closes (60, 120 or 240 bars, cycled with `t`) with price labels, baseline and time labels, and a full report with signal reasons, RSI (value coloured by zone plus the zone name), EMA/MACD/Bollinger/ATR, source-aware volume and range, session data, data quality and a "not financial advice" note; Esc or a click on the back bar returns to the dashboard
- **Offline signal backtest CLI:** measures the composite signal on stored canonical bars with hit rate/Wilson 95% CI, forward returns, max adverse excursion, 70/30 threshold sweep and text/CSV/JSON output; no network by default
- **Alerts:** evaluated once per refresh cycle (price thresholds; 24h % change and RSI high/low with separate defaults for crypto — 10% and RSI 80/20 with a 120-minute cooldown — and stocks — 5% and RSI 70/30 with a 30-minute cooldown; optional signal change and EMA 9/21 cross are off by default) with edge-triggering and per-rule cooldown persisted in SQLite; alerted rows/cards are highlighted. Notifications (desktop summary via `notify-send` and the in-app alert toast) are disabled by default and can be enabled or disabled in the `Ctrl+P` command palette (`Ativar notificações` / `Desativar notificações`; English `Enable notifications` / `Disable notifications`); the choice is saved in `settings.toml`. A fresh alert uses the strong highlight for the alert cycle, then a softer highlight for the next two cycles (3 cycles in total, about 3 minutes at the 60 s cycle), then clears; this fade state is kept in memory only and resets on restart
- **Alert history view:** press `h` to open a read-only full-screen list of the last 50 stored alerts, newest first, with local time (`HH:MM:SS`, or `DD/MM HH:MM` for older days), the watchlist ticker/name (removed assets fall back to the uppercased key) and the stored message text; messages stay in the language they were stored in. Scroll with Up/Down or j/k; `Esc`, `h` or the back bar closes it. When persistence is disabled it shows a localized unavailable note instead of crashing; the view never writes to the database or fires alerts
- **Auto-refresh:** waits a random 0–30 s before the first fetch (avoids synchronized starts when two instances share a connection), then refreshes about every 60 s with ±5 s per-cycle jitter, respecting free API rate limits (sequential, batched calls)
- **Cached startup quotes:** the last valid quote per asset is saved in SQLite and shown at startup marked `cache`/`cached`, then replaced by the first live fetch; cached rows older than 7 days are deleted on load, and rows for assets removed from the watchlist are deleted on reload
- **Market sessions:** stock calls pause outside Lisbon (`.LS`) and US regular weekday sessions, on market holidays and after early closes (US early closes apply only on weekdays that are not already full holidays; PSI-20 also pauses on Portuguese national holidays beyond the Euronext calendar as a deliberate choice); section titles show live state (`ABERTO · fecha às 16:30`, `FECHADO · abre às 08:00`, `FECHADO · feriado: Natal`, `ABERTO · fecha às 13:05 (fecho antecipado)`) and update on the 1 s tick when a market opens or closes, while crypto keeps refreshing
- **Data health in the status bar:** the status bar reports quote freshness for the whole watchlist as `dados: 16 direto · 1 cache · 1 falha` (English `data: 16 live · 1 cached · 1 failed`): live quotes in green, cached in amber, failed counts (stale with a last price or offline without one) in red; zero parts are omitted and the segment is hidden before the first quote. On narrow terminals the health part is dropped first so the countdown, sort and filter stay visible
- **Graceful degradation:** last known value kept when an API fails; stale quotes show a short failure reason (timeout, rate limit, auth, network, invalid data) instead of raw error text. The table uses a compact status like `!12m timeout` (`!12m tempo` in PT-PT) with the failure marker, age and reason; the detail view shows the full `antigo · falha há 12 min · tempo esgotado`
- **European Portuguese and English:** follows the system locale (`pt*` → PT-PT, otherwise English) or a saved manual choice made with `Ctrl+P`; TUI labels, notifications and backtest text follow the selected language
- **Non-blocking:** network I/O runs outside the Textual event loop — UI never freezes
- **Logs in a file:** written to `~/.local/state/dashboard-crypto-stocks/dashboard.log`, never drawn over the UI

## Requirements

- Python 3.10+
- pip

## Installation

```bash
# Clone the repository
git clone https://github.com/ribaudequin/dashboard-crypto-stocks.git
cd dashboard-crypto-stocks

# Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -e .
```

## Usage

```bash
# Run the dashboard
dashboard-crypto-stocks

# Or via python -m
python -m dashboard
```

### Controls

| Key | Action |
|-----|--------|
| `Up` / `k`, `Down` / `j` | Move the selected asset through the visible rows/cards (watchlist order by default, or the active filter/sort) in any layout, switch asset while the detail view is open, or scroll the alert history view |
| `Enter` | Open or close the full-screen asset detail view |
| `h` | Open or close the read-only alert history view (ignored while the filter input, a modal or the detail view is active) |
| `Esc` | Close the alert history or detail view, or clear the active table/card filter |
| `/` | Open the filter input (matches ticker or name, case-insensitive) |
| `s` | Cycle sort order: watchlist, 24h % change, signal score, ticker |
| `t` | In the detail view, cycle chart history: 60 / 120 / 240 stored bars |
| Mouse click on an asset | Select it and open the full-screen detail view in one click |
| Mouse click on the back bar (`← Voltar` / `← Back`) | Close the detail view or alert history view |
| `r` | Manual refresh |
| `c` | Cycle layout (professional table / compact / icon cards) |
| `w` | Reload watchlist from TOML |
| `a` | Open the watchlist editor (edit/add/remove assets) |
| `e` | Export the current snapshot to CSV and JSON |
| `Ctrl+P` | Open the command palette, including the watchlist editor (add/edit/remove asset), language selector and notifications toggle |
| `q` or `Ctrl+C` | Quit |

Letter shortcuts work with either case, so Caps Lock or Shift does not disable them.

The professional table and both card layouts support an in-session filter and sort without changing `watchlist.toml`. Press `/` to open the filter input and type a ticker or name (case-insensitive); matching rows update live, sections without matches are hidden, and a query with no matches shows an empty-result message. Press `Enter` to close the input and keep the filter, or `Esc` to clear it (with the detail view closed). The filter stays active across layout changes, terminal resizes and refreshes. Press `s` to cycle the sort order: watchlist order (default), 24h % change (highest first), signal score (highest first) and ticker (A–Z); assets without a quote, change or signal sort last. Sorting keeps the selection on the same asset, and the detail view follows it; navigation keys move through the visible, sorted items. When a filter or non-default sort is active the status bar shows it (`filtro: …` / `ordem: …`; English `filter: …` / `sort: …`).

The market summary bar under the top bar always covers the whole watchlist, even while a filter or sort is active. It shows `▲ 3 em alta · ▼ 1 em baixa · ■ 0 estáveis · Média 24h +0.42% · Melhor NVDA +3.21% · Pior PHR -4.10%` (English: `▲ 3 up · ▼ 1 down · ■ 0 flat · 24h avg +0.42% · Best NVDA +3.21% · Worst PHR -4.10%`). Assets without a numeric 24h change are ignored; ties keep watchlist order. With one valid asset, or when every valid change is equal, the bar shows only `Melhor`/`Best` and omits the worst part.

The dashboard waits a random 0–30 seconds before its first automatic fetch, then auto-refreshes about every 60 seconds (60 s ± 5 s jitter). Before the first quote arrives (no cache yet), the table price/percent/signal cells and the card price and change lines show a muted `…` placeholder with no column width change; error quotes keep the normal `N/D`/`—`/offline presentation. Press `r` to force an immediate refresh. Quotes cached in SQLite from the previous run are shown immediately with a `cache`/`cached` status and the current watchlist ticker/name (the detail header shows the quote's original update date/time); cached rows expire after 7 days and are deleted on load, and reloading the watchlist deletes cached rows for removed assets while keeping their history bars. Each cached quote is replaced by the first live fetch once its market is open, and shows `antigo`/`stale` if that refresh fails. Prices that stay below 0.10 after rounding to four decimals show four decimal places (for example `€0.0964` for Pharol); values that round to 0.10 at that precision show two decimals (`€0.10`).

Stock polling follows regular weekday sessions plus holidays and early closes: PSI-20 `.LS` symbols 08:00–16:30 `Europe/Lisbon`; other stocks 09:30–16:00 `America/New_York`. US markets are closed on New Year's Day, MLK Day, Washington's Birthday, Good Friday, Memorial Day, Juneteenth, Independence Day, Labor Day, Thanksgiving and Christmas (with weekend observance rules) and close early at 13:00 ET on the day after Thanksgiving, July 3 and Christmas Eve only when those dates are weekdays that are not already full holidays. Euronext Lisbon is closed on New Year's Day, Good Friday, Easter Monday, Labour Day and Christmas Day; PSI-20 polling also pauses on all Portuguese national holidays beyond the Euronext calendar (Freedom Day 25 Apr, Corpus Christi, Portugal Day 10 Jun, Assumption 15 Aug, Republic Day 5 Oct, All Saints' Day 1 Nov, Restoration of Independence 1 Dec and Immaculate Conception 8 Dec) as a deliberate conservative choice, and closes at 13:05 local time on Christmas Eve and New Year's Eve. Outside those hours a closed market pauses Yahoo calls and its section title shows the market state in exchange local time: open sections show `ABERTO · fecha às HH:MM` (with `(fecho antecipado)` on early close days), closed sections show `FECHADO · abre às HH:MM`, and full-day holidays show `FECHADO · feriado: <name>` (English: `OPEN · closes at HH:MM`, `CLOSED · opens at HH:MM`, `CLOSED · holiday: <name>`). Titles refresh on the 1 s clock tick when a market opens or closes, without waiting for a refresh cycle; a section that mixes markets shows no status. If a closed market has no quote yet, it is fetched once to show its last close. Crypto always refreshes.

CoinGecko works without a key. To use a free CoinGecko Demo API key, set `COINGECKO_API_KEY` in the environment; it is sent as the `x-cg-demo-api-key` header for quotes, history and backtest backfill.

### Language

The app detects the system locale on startup: locales starting with `pt` use European Portuguese; every other locale uses English. To change the language manually, press `Ctrl+P` and choose **Português (Portugal)** or **English**. The manual choice is saved to `$XDG_CONFIG_HOME/dashboard-crypto-stocks/settings.toml` (default `~/.config/dashboard-crypto-stocks/settings.toml`):

```toml
language = "pt-PT"  # or "en"
notifications_enabled = false  # default; toggle in Ctrl+P
```

A saved language takes priority over the system locale; delete the file to return to automatic language detection and default notifications off. The TUI, alerts, desktop notifications and backtest text use the selected language. CSV/JSON field names and CLI flag names stay in English for compatibility; this README stays in English. Saving the language keeps the notifications choice, and toggling notifications keeps the language.

Logs are written to `~/.local/state/dashboard-crypto-stocks/dashboard.log` (or `$XDG_STATE_HOME/dashboard-crypto-stocks/dashboard.log`), never to the terminal, so they do not draw over the interface.

## Watchlist configuration

The watchlist lives at `$XDG_CONFIG_HOME/dashboard-crypto-stocks/watchlist.toml` (default `~/.config/dashboard-crypto-stocks/watchlist.toml`). The file is never created automatically at startup: if it is missing, the built-in 4 crypto + 10 US stocks + 5 PSI-20 stocks list is used. Press `w` to reload after editing; an invalid file keeps the previous watchlist and shows a notice.

### Watchlist editor in the TUI

Press `a` or open the command palette (`Ctrl+P`) and choose `Add asset`, `Edit asset` or `Remove asset` (Portuguese: `Adicionar ativo`, `Editar ativo`, `Remover ativo`) to edit the watchlist without leaving the dashboard. The modal uses the same validation rules as `watchlist.toml`: crypto/stock/PSI-20 kind selection, unique keys case-insensitively across sections, key/ticker format and name/ticker limits; invalid input shows an error in the modal and leaves the file unchanged. Editing can rename or move an asset; its per-asset alert rule follows the new key. Removing an asset asks for confirmation first (Cancel is focused by default; `Esc` cancels only the confirmation and keeps the editor open), then also removes its `[[alerts.asset]]` rule, while global `[alerts]` settings and rules for other assets are kept. Removing the last asset is rejected and the file stays unchanged.

While you edit the form, a read-only preview line (`#editor-preview`, up to two wrapped lines) shows the target asset with the same defaults and ticker/name fallbacks as saving, plus the asset counts after saving (`Ao guardar: …` / `After saving: …`). In remove mode it shows the selected asset and how many per-asset alert rules will be dropped. The preview updates as you type or change the selected asset/kind, never writes to disk, and is hidden in read-only mode and for invalid or incomplete fields.

If `watchlist.toml` exists but is invalid, the editor opens in read-only mode: Add/Save/Remove and the fields are disabled, and the modal shows the parser error. Fix the file externally (or press `w` on the dashboard) and press `Recarregar (F5)` / `Reload (F5)` to re-read it; the editor becomes editable again only when the file is valid. Saving over an invalid file is refused at the save layer as well, and the file stays unchanged.

On save, the watchlist is validated and written atomically: the serialized TOML is parsed back with the watchlist parser and compared to the candidate model before writing; a parse error or mismatch aborts with an error and leaves the file unchanged. The new TOML is written to a temporary file in the same directory and replaces `watchlist.toml` with `os.replace`. Before replacing an existing file after a real change, its previous contents are copied to `watchlist.toml.bak` next to it; a byte-identical no-op save skips the replace and does not touch `.bak`. A first save from the built-in defaults creates the file (and its directory if needed) without a `.bak` copy. Saving rewrites the file from the configuration model, so comments and manual layout are not kept; the editor and save notice say this. After a successful save the service reloads the watchlist in place and the dashboard refreshes, keeping the active filter and sort.

```toml
[[crypto]]
id = "bitcoin"          # required CoinGecko id (normalised lowercase)
symbol = "BTC"          # optional display ticker, max 10 chars
name = "Bitcoin"        # optional display name, max 30 chars

[[stock]]
symbol = "AMD"          # required Yahoo Finance symbol (normalised uppercase)
name = "AMD"            # optional display name, max 30 chars

[[psi20]]
symbol = "EDP.LS"       # optional PSI-20 section: Yahoo .LS symbol (same rules as [[stock]])
name = "EDP"            # optional display name, max 30 chars

[alerts]
first_cycle_baseline = true
baseline_max_age_hours = 24
market_open = false
market_close = false
early_close = false

[alerts.crypto]
cooldown_minutes = 120
percent_change_abs = 10.0
rsi_high = 80
rsi_low = 20
signal_change = false
ema_cross = false

[alerts.stock]
cooldown_minutes = 30
percent_change_abs = 5.0
rsi_high = 70
rsi_low = 30
signal_change = false
ema_cross = false

[[alerts.asset]]
asset = "bitcoin"       # must match a watchlist key (case-insensitive)
price_above = 100000
price_below = 90000
```

Rules: asset keys are unique case-insensitively across `crypto`, `stock` and `psi20`; one or more sections may be empty, but all empty is invalid; unknown alert asset references and invalid ticker/name/alert values invalidate the file. Omit `[alerts]` to use the defaults above: crypto uses 120 min cooldown, 10% change and RSI 80/20; stocks (including PSI-20) use 30 min cooldown, 5% change and RSI 70/30; signal change and EMA cross are off for both. Threshold keys written directly in `[alerts]` (`cooldown_minutes`, `percent_change_abs`, `rsi_high`, `rsi_low`, `signal_change`, `ema_cross`) are shared overrides applied to both kinds, so existing `[alerts]` files keep their meaning; `[alerts.crypto]` and `[alerts.stock]` override individual keys for that kind, and omitted keys use that kind's default. `first_cycle_baseline`, `baseline_max_age_hours` and the three market flags are global; market flags default to `false` and are omitted when saving unless enabled. Saving writes the resolved per-kind tables and keeps only non-default shared threshold overrides in `[alerts]`.

## Snapshot export

Press `e` on the dashboard to export the current watchlist snapshot without API calls. Two files are written atomically (temporary file in the same folder, then replace) and overwritten on each export: `snapshot.csv` and `snapshot.json` under `$XDG_STATE_HOME/dashboard-crypto-stocks/exports/` (default `~/.local/state/dashboard-crypto-stocks/exports/`; a relative `XDG_STATE_HOME` is ignored). Assets without a quote are included with `status=unavailable` and empty numeric fields; live, cached, stale and offline rows keep the same status values used by the dashboard. If a write fails, a notice is shown and the previous file is kept.

Both formats use the same stable English fields in this order: `asset`, `ticker`, `name`, `market`, `price`, `currency`, `change_percent_24h`, `signal` (`buy`/`sell`/`hold`), `score`, `rsi`, `ema_gap_pct`, `macd_histogram_pct`, `volume`, `day_low`, `day_high`, `source`, `updated_at` (UTC ISO 8601), `status`, `cached`. `schema_version` (currently `1`) is the first CSV column and a top-level JSON key. JSON is the lossless, re-importable format. CSV is for spreadsheets only: fields are quoted per RFC 4180 when needed, formula neutralisation applies only to text cells (a leading `'` is added for values starting with `=`, `+`, `-`, `@`, tab, CR, LF or full-width `＝＋－＠`), and numeric cells such as negative percentages stay numeric. Field names stay in English regardless of the UI language.

## Alerts and notifications

Alerts run inside the service after each successful refresh cycle (never from the UI):

| Rule | Trigger |
|------|---------|
| `price_above` / `price_below` (per asset in `[[alerts.asset]]`) | price enters the threshold (fires again after it leaves and re-enters) |
| `percent_change_abs` | `|24h % change| >= threshold` |
| `rsi_high` / `rsi_low` | RSI(14) moves above `rsi_high` / below `rsi_low` |
| `signal_change` | composite signal differs from the previous stored snapshot |
| `ema_cross` | EMA 9 crosses above/below EMA 21 (zero/missing gap keeps the last sign) |

- The first cycle with no previous snapshot, or with one older than `baseline_max_age_hours`, is a baseline cycle: state is saved but no alerts fire. A restart within 24 h resumes from the stored snapshot. Set `first_cycle_baseline = false` to evaluate the very first cycle.
- Cooldown is per `(asset, rule)` (`cooldown_minutes`), persisted in SQLite (`alerts` / `alert_state` tables, schema v3), and survives restarts. If the database cannot be opened, the same state is kept in memory for the session.
- Notifications are disabled by default (`notifications_enabled = false` in `settings.toml`; absent means disabled). Toggle them with `Ativar notificações` / `Desativar notificações` (`Enable notifications` / `Disable notifications`) in the `Ctrl+P` command palette. When enabled, one summary desktop notification per alerting cycle is sent with `notify-send` (title `Dashboard: N alert(s)` in English or `Painel: N alerta(s)` in Portuguese, body up to 5 lines) and one in-app toast is shown per alerting cycle. If `notify-send` is missing or fails, the dashboard continues normally. When disabled, alerts still run, are stored in history and highlight rows/cards, but desktop notifications, market alerts and the in-app toast are not shown.
- Market alerts are opt-in with `market_open`, `market_close` and `early_close` (all default `false`). They cover each market present in the watchlist (`us` for `[[stock]]` and non-`.LS` symbols, `lisbon` for `[[psi20]]` / `.LS`), use exchange-local dates with DST, holidays and early closes, and fire only when the previous observed state is from the same exchange-local date. Opening after a weekend or holiday, or starting the app after days closed, does not fire a false open or close. Early-close days fire `early_close` once instead of `market_close` when enabled; if only `market_close` is enabled, it fires once at the early close.
- Market alert state is stored in the SQLite `meta` table under `market_alert:<market>` (JSON with date, open flag, reason, event attempts and sent flag) and kept in memory if the database is unavailable. State dated more than 7 days ago is pruned. Each transition sends its own notification (title `Market: 1 alert(s)` / `Mercado: 1 alerta(s)`), separate from asset alerts and their cooldown. A failed notification is retried once on the next cycle of the same date, then marked failed. No market alert fires for time while the app was closed.
- In the UI, alerted rows/cards get an amber highlight, cleared on the next cycle without alerts, and a toast is shown once per alerting cycle.
- Press `h` on the dashboard (not while the filter input, a modal or the detail view is active) to open the full-screen alert history: newest first, up to 50 rows from the existing SQLite `alerts` table, local time (`HH:MM:SS` today, `DD/MM HH:MM` older), current watchlist ticker/name (or the uppercased key for removed assets) and the stored message unchanged (messages can mix PT-PT and English if the language changed after they fired). `Esc`, `h` or the back bar closes it; Up/Down or j/k scrolls. An empty table shows `Sem alertas registados` / `No alerts recorded`; when persistence is disabled the view shows a localized unavailable note. Opening the view only reads the database.

## Asset detail view

The selected asset starts on the first watchlist entry and is marked in every layout. Move it with `Up`/`Down` or `k`/`j` through the visible rows or cards (after filtering or sorting), or click an asset row/card once to select it and open the detail view immediately. Press `Enter` on the dashboard to open it too. The detail view takes the whole terminal and hides the top bar, board, status bar and footer; use `Esc`, `Enter` or a click on `← Voltar [Esc]` to return. While open, `Up`/`Down` or `k`/`j` switch the asset; `t` cycles the chart history (60 / 120 / 240 stored bars, loaded from SQLite and merged with live bars; the default is 60); `r` refreshes data. It updates on selection, refresh cycle, filter/sort changes and resize, and works at 80×24 (chart stacked above a compact report) and 120×40 (chart and report side by side).

View contents:

- header with 8-bit pixel logo, ticker/name/kind, price, 24h % and absolute change, signal word/score, source, status, updated time, bar count, OHLC/close-only mode and synthetic-timestamp warning; when a refresh fails with a last-known price, status reads `antigo · falha há 12 min · tempo esgotado` (English `stale · failed 12 min ago · timeout`) in the detail view, or `!12m tempo` (English `!12m timeout`) in the compact table column, using the age since the last successful update and a short reason (`timeout`, `rate_limit`, `auth`, `network`, `parse`); raw exception text is never shown;
- Braille line/area chart from up to 240 canonical closes (60/120/240 selected with `t`; shows `count/period` when fewer bars are stored): 2×4 dots per terminal cell (about 2× width and 4× height resolution), smooth interpolated line with 2-dot thickness, translucent-style filled area under the line, green/red/flat colours by direction and dotted price grid; price labels on the left at five levels, `└─` baseline, first/middle/last UTC timestamps, and a title with bar count, close-only/OHLC mode, interval and synthetic-timestamp marker;
- report: signal score and four contributions (RSI, EMA, momentum, trend); price, 24h change, source-aware range/volume (`Vol. 24h`/`Máx/Mín 24h` for crypto, `Vol. dia`/`Máx/Mín dia` for stocks) and 60-bar min/max; RSI(14) with zone, EMA(9), EMA(21), GAP, MACD/signal/histogram, Bollinger mid/upper/lower, `ATR%` or `ATR% (proxy)`; source, status/update time, bar count/mode and synthetic/real timestamps;
- muted disclaimer (English `not financial advice` / Portuguese `não é aconselhamento financeiro`).

Missing or insufficient-history values show `—`. History is currently limited to the 60 canonical bars held by the service; loading more history from SQLite for the detail chart is a later step.

## Backtest CLI (offline)

`python -m dashboard.backtest` (also `dashboard-backtest`) evaluates the same composite signal used by the app over canonical SQLite `bars`, including archived assets. The default mode is fully offline and deterministic: it makes no network requests and reads the history database opened read-only.

```bash
python -m dashboard.backtest \
  [--db PATH] [--asset KEY ...] [--since YYYY-MM-DD] [--until YYYY-MM-DD] \
  [--step-hours N] [--horizon-hours H | --horizons-hours H1,H2,...] \
  [--format text|csv|json] \
  [--score-thresholds 1,2,3] [--flat-atr-multiple 0.25] [--backfill]
```

Defaults and options:

- `--db`: SQLite history database (default `$XDG_STATE_HOME/dashboard-crypto-stocks/history.db` or `~/.local/state/...`).
- `--asset KEY ...`: filter by asset key, case-insensitive and normalised to watchlist/DB convention; repeatable.
- `--since` / `--until`: inclusive UTC calendar dates; the first test bar is at least 24 h after the effective range start (`max(first bar, --since)`), and bars/exits after `--until` are not used.
- `--step-hours` (default 24) and `--horizon-hours` (default 24): wall-clock UTC spacing and forward horizon. `--horizons-hours` accepts 1 to 5 comma-separated horizons (positive, finite, up to 8760 h each, ascending and unique); `--horizon-hours` and `--horizons-hours` cannot be combined. If step is shorter than any configured horizon, an overlap warning is printed and the outputs include an overlapping-sample note.
- `--format`: `text` (default, aligned tables), `csv` or `json`.
- `--score-thresholds` (default `1,2,3`): comma-separated positive thresholds for the score sweep.
- `--flat-atr-multiple` (default `0.25`): flat band = multiple × ATR(14)% at the test bar when ATR is available, otherwise fixed 0.25%; never below 0.10%.
- `--backfill`: opt-in one-time history fetch (see below); never used by the default offline run.

Method:

- Each signal uses only the last 21 bars ending at the test bar and calls the same `technical_signal()` threshold/score code as the dashboard; future bars never enter indicators or trend comparisons. Test points are the first bar at least 24 h after the range start, then stepped by `--step-hours`.
- Entry is the close of the test bar; exit is the close of the first bar with `ts >= test_ts + horizon_hours * 3600` (wall-clock, works across 1 h and 15 min bars). End-of-series points without an exit bar are dropped, never clamped to the last close: with bars indexed from 0, signal warm-up and a horizon of `h` bars, a point is evaluable only when `i >= warm-up` and `i + h <= len(bars) - 1`. Points with non-finite/zero entry or exit are skipped. Forward return % = `(exit / entry - 1) * 100`. Each configured horizon is evaluated independently.
- Hit rules: `COMPRA` = return > 0, `VENDA` = return < 0, `MANTER` = `|return| <= flat band`. Direction against ±band defines up/down/flat.
- Metrics per row: count `n`, `hit_rate` (fraction 0–1), Wilson 95% CI (`ci_low`, `ci_high`), average/median/best/worst forward return %, and `max_adverse_excursion_pct` (minimum close between entry and exit relative to entry; the row reports the worst/most negative value across its points).
- Base rows cover each asset × `COMPRA`/`VENDA`/`MANTER`/`ALL`, plus global `asset=ALL` rows. The threshold sweep applies each threshold to the same score (`score >= t` buy, `score <= -t` sell, else hold) and splits each asset's points chronologically (first 70% `in_sample`, last 30% `out_of_sample`). Sweep rows are reported per asset, threshold, split and signal (`COMPRA`/`VENDA`/`MANTER`/`ALL`), so every asset keeps its own in-sample and out-of-sample results; a split with no points reports `n=0`.
- The fixed documented metric fields stay in this order: `asset, signal, n, hit_rate, ci_low, ci_high, avg_return_pct, median_return_pct, best_return_pct, worst_return_pct, max_adverse_excursion_pct`. CSV columns contain exactly those 11 fields first, followed by the context columns `threshold`, `split`, `horizon_hours` and `schema_version`; JSON rows contain the same fixed fields plus `threshold`, `split` and `horizon_hours`. `schema_version` is currently `2`: it is a column with the same value on every CSV row and a top-level JSON key. The JSON top level adds metadata (`schema_version`, `step_hours`, `horizon_hours` (first horizon for compatibility), `horizons_hours` (full list), `flat_atr_multiple`, `score_thresholds`, `since`, `until`, `overlap_warning`, `overlap_note`, `warning`). Base rows have `threshold` empty/null and `split=all`; sweep rows have an integer `threshold` and `split=in_sample` or `out_of_sample`. Text tables include a Horizon column, and output ends with the warning in the selected language (English: `past performance is not predictive`).
- Insufficient history or missing exit bars produce `n=0` rows (or an empty result when the database has no bars); a missing database path returns exit code 1. Overlapping samples reduce independence, so treat small samples and the CI ranges with care.

### Optional backfill (`--backfill`)

`--backfill` fetches history once before the backtest and stores canonical bars: CoinGecko `/coins/{id}/market_chart/range` for crypto (resampled to 1 h) and Yahoo `chart?range=1y|5y` for stocks (resampled to 15 min buckets; `1y/1h` or `5y/1d`). It is subject to the free API limits (CoinGecko range is limited, Yahoo range is relative to the current time) and only fetches watchlist assets selected by `--asset` (or all watchlist assets); archived DB assets are not fetched. Backfill progress is written to stderr so CSV/JSON stdout remains parseable. Without `--backfill`, no network calls are made.

## Project Structure

```
dashboard-crypto-stocks/
├── pyproject.toml      # Project config, dependencies, entry point
├── requirements.txt    # Pinned dependencies
├── README.md           # This file
├── DESIGN.md           # Visual system: palette, layout anatomy, spacing rules
├── src/
│   └── dashboard/
│       ├── __main__.py     # Entry point
│       ├── main.py         # Textual App bootstrap
│       ├── config.py       # Centralised configuration and default metadata
│       ├── i18n.py         # PT-PT/English translations and saved language choice
│       ├── markets.py      # Lisbon and US market session helpers
│       ├── watchlist.py    # TOML watchlist loading, validation, writer and display metadata
│       ├── watchlist_editor.py # Modal watchlist editor (add, edit, remove assets)
│       ├── models.py       # Data models for quotes
│       ├── api/
│       │   ├── client.py   # Base async HTTP client (retry, circuit breaker)
│       │   ├── coingecko.py # CoinGecko client (batched single call)
│       │   └── yfinance.py # Yahoo Finance chart API client
│       ├── service.py      # Refresh orchestration, cache, alerts cycle, SQLite history
│       ├── alerts.py       # Post-cycle alert rules, cooldown and state
│       ├── notifications.py # One notify-send desktop summary per alerting cycle
│       ├── storage.py      # SQLite history store (prices, bars, snapshots, alerts, latest quotes)
│       ├── series.py       # Canonical price series and bar resampling
│       ├── analysis.py     # Technical signal and indicators (RSI, EMA, MACD, Bollinger, ATR)
│       ├── backtest.py     # Offline signal backtest CLI (canonical bars, sweep, metrics)
│       ├── logos.py        # 8-bit pixel-art logos + brand accent colours
│       ├── widgets.py      # Reusable widgets (table rows, asset cards, price format, sparklines)
│       ├── detail.py       # Full-screen asset detail view (pixel chart + report)
│       ├── alert_history.py # Full-screen read-only alert history view
│       ├── snapshot.py     # Shared snapshot rows and CSV/JSON export
│       ├── screens.py      # Main dashboard and detail screen layout
│       └── styles.css      # Neon theme CSS
└── tests/
    ├── __init__.py
    ├── conftest.py         # Deterministic PT-PT locale/config and open test market sessions
    ├── test_backtest.py    # Offline backtest algorithm, metrics and CLI tests
    ├── test_detail.py      # Full-screen asset detail view tests
    ├── test_i18n.py        # Language detection, PT-PT/EN output and Ctrl+P tests
    ├── test_python310_compat.py # Python 3.10 API guard and tomli fallback tests
    ├── test_watchlist_editor.py # Watchlist editor, TOML writer and save flow tests
    ├── test_markets.py     # Lisbon/US market session tests
    ├── test_service.py     # Service layer tests
    ├── test_snapshot.py    # Snapshot rows and CSV/JSON export tests
    └── test_widgets.py     # Widget tests (sparkline, formatting)
```

## Rate Limits

- **CoinGecko:** single batched call for all configured cryptos per refresh cycle; optional Demo key via `COINGECKO_API_KEY` for higher limits; sparkline history only when the hourly seed is due
- **Yahoo Finance:** configured symbols fetched sequentially with a delay between each (none after the last); calls pause for markets outside their regular weekday sessions
- **Refresh cycle:** first fetch after a random 0–30 s startup delay; subsequent cycles wait 60 s ± 5 s after the previous cycle ends; manual `r` refresh is immediate (a refresh trigger is skipped while another cycle is running)

## Testing

```bash
source .venv/bin/activate
pytest
```

CI (`.github/workflows/ci.yml`) runs `python -m compileall -q src` and the full test suite on Python 3.10 and 3.12 for every push and pull request. `tests/test_design.py` keeps `DESIGN.md` in sync with the colour constants, `styles.css` and the table width thresholds. A permanent test (`tests/test_python310_compat.py`) parses the sources with `ast` and fails on 3.11+/3.12+ APIs (`datetime.UTC`, `asyncio.timeout`, `TaskGroup`, `StrEnum`, `typing.Self`, `ExceptionGroup`, `itertools.batched`, `sqlite3.Connection.autocommit`), and exercises the conditional `tomli` fallback, so 3.10 parity is also checked locally.

## License

MIT
