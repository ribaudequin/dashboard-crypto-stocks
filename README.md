# Crypto & Stocks Terminal Dashboard

A visually striking terminal (TUI) dashboard showing live prices for a configurable watchlist of cryptocurrencies and stocks, built with Python + Textual. Built-in defaults are 4 cryptocurrencies and 9 stocks.

## Features

- **Configurable watchlist:** edit a TOML file to choose assets, order, display tickers and names; missing file uses built-in defaults (Bitcoin, Ethereum, Solana, Zcash; AMD, ANT, NVDA, TSLA, META, SPCX, AAPL, IBM, GOOGL)
- **Cryptocurrencies:** via CoinGecko, free, no API key
- **Stocks:** via Yahoo Finance, free, no API key
- **Neon trading-floor UI:** dark theme, brand-coloured assets, 8-bit pixel-art logos (half-block characters), sparkline mini-charts, live clock and refresh countdown
- **Three layouts, cycled with `c`:**
  - **Professional table (default):** no icons or logos — one dense line per asset filling the full terminal width (extra space shared by columns), with a coloured bar, coloured ticker/name, right-aligned values, price, 24h %, signal, RSI, EMA gap % (EMA 9 vs EMA 21), sparkline, source, updated time and status (columns adapt to terminal width); at 136+ columns it also shows MACD histogram % and volume
  - **Compact cards:** 3 columns when wide enough (all 13 assets fit on one screen), short cards with accent bar
  - **Icon cards:** 2 columns, tall rounded cards with 8-bit pixel logos
- **Real sparkline history:** 7 days for crypto (one batched CoinGecko `/coins/markets` call with `sparkline=true`) and 5 days for stocks (Yahoo `range=5d&interval=15m`), loaded at startup and refreshed every 60 s
- **Technical signal:** each card shows ▲ COMPRA / ▼ VENDA / ■ MANTER from a composite score (RSI 14, EMA 9 vs 21, momentum, trend) on the price history — informational only, not financial advice
- **Asset detail panel:** select an asset with Up/Down or j/k and press Enter to open a fixed 10-line panel with price, signal score and reasons, RSI/EMA/MACD/Bollinger/ATR, source-aware volume and range, a 60-bar sparkline with min/max and a "not financial advice" note; Esc closes it
- **Alerts:** evaluated once per refresh cycle (price thresholds, 24h % change, RSI high/low, signal change, EMA 9/21 cross) with edge-triggering and per-rule cooldown persisted in SQLite; alerted rows/cards are highlighted and one summary desktop notification is sent via `notify-send` when available
- **Auto-refresh:** on startup and every 60 seconds, respecting free API rate limits (sequential, batched calls)
- **Graceful degradation:** last known value kept when an API fails; per-asset error state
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
| `Up` / `k`, `Down` / `j` | Move the selected asset (watchlist order, crypto then stocks) in any layout |
| `Enter` | Open or close the asset detail panel |
| `Esc` | Close the asset detail panel |
| `r` | Manual refresh |
| `c` | Cycle layout (professional table / compact / icon cards) |
| `w` | Reload watchlist from TOML |
| `q` or `Ctrl+C` | Quit |

The dashboard auto-refreshes every 60 seconds. Press `r` to force an immediate refresh.

Logs are written to `~/.local/state/dashboard-crypto-stocks/dashboard.log` (or `$XDG_STATE_HOME/dashboard-crypto-stocks/dashboard.log`), never to the terminal, so they do not draw over the interface.

## Watchlist configuration

The watchlist lives at `$XDG_CONFIG_HOME/dashboard-crypto-stocks/watchlist.toml` (default `~/.config/dashboard-crypto-stocks/watchlist.toml`). The file is never created automatically: if it is missing, the built-in 4 crypto + 9 stock list is used. Press `w` to reload after editing; an invalid file keeps the previous watchlist and shows a notice.

```toml
[[crypto]]
id = "bitcoin"          # required CoinGecko id (normalised lowercase)
symbol = "BTC"          # optional display ticker, max 10 chars
name = "Bitcoin"        # optional display name, max 30 chars

[[stock]]
symbol = "AMD"          # required Yahoo Finance symbol (normalised uppercase)
name = "AMD"            # optional display name, max 30 chars

[alerts]
cooldown_minutes = 15
percent_change_abs = 5.0
rsi_high = 70
rsi_low = 30
signal_change = true
ema_cross = true
first_cycle_baseline = true
baseline_max_age_hours = 24

[[alerts.asset]]
asset = "bitcoin"       # must match a watchlist key (case-insensitive)
price_above = 100000
price_below = 90000
```

Rules: asset keys are unique case-insensitively across crypto and stocks; one section may be empty, but both empty is invalid; unknown alert asset references and invalid ticker/name/alert values invalidate the file. Omit `[alerts]` to use the defaults above.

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
- Cooldown is per `(asset, rule)` (`cooldown_minutes`), persisted in SQLite (`alerts` / `alert_state` tables, schema v2), and survives restarts. If the database cannot be opened, the same state is kept in memory for the session.
- One summary notification per alerting cycle is sent with `notify-send` (title `Dashboard: N alerta(s)`, body up to 5 lines). If `notify-send` is missing or fails, the dashboard continues normally.
- In the UI, alerted rows/cards get an amber highlight, cleared on the next cycle without alerts, and a toast is shown once per alerting cycle.

## Asset detail panel

The selected asset starts on the first watchlist entry and is marked in every layout. Move it with `Up`/`Down` or `k`/`j`; the board scrolls to keep it visible. Press `Enter` to open the fixed 10-line panel between the board and the status bar, and `Enter` again or `Esc` to close it. The panel updates on selection, refresh cycle, layout change and resize (80×24 and 120×40 fit).

Panel contents:

- header with ticker/name, source, status and updated time;
- price and 24h % change (absolute change when available);
- signal word, score and the four contributions (RSI, EMA, momentum, trend);
- RSI(14), EMA(9), EMA(21) and EMA GAP %;
- MACD line, signal, histogram and normalised histogram %;
- Bollinger mid/upper/lower bands;
- `ATR%` (or `ATR% (proxy)` when true OHLC is incomplete);
- source-aware volume and range: `Vol. 24h`/`Máx/Mín 24h` for crypto, `Vol. dia`/`Máx/Mín dia` for stocks;
- long sparkline from up to 60 canonical bars (40–60 columns) with `min`/`max`;
- muted note `not financial advice`.

Missing or insufficient-history values show `—`.

## Project Structure

```
dashboard-crypto-stocks/
├── pyproject.toml      # Project config, dependencies, entry point
├── requirements.txt    # Pinned dependencies
├── README.md           # This file
├── src/
│   └── dashboard/
│       ├── __main__.py     # Entry point
│       ├── main.py         # Textual App bootstrap
│       ├── config.py       # Centralised configuration and default metadata
│       ├── watchlist.py    # TOML watchlist loading, validation, display metadata
│       ├── models.py       # Data models for quotes
│       ├── api/
│       │   ├── client.py   # Base async HTTP client (retry, circuit breaker)
│       │   ├── coingecko.py # CoinGecko client (batched single call)
│       │   └── yfinance.py # Yahoo Finance chart API client
│       ├── service.py      # Refresh orchestration, cache, alerts cycle, SQLite history
│       ├── alerts.py       # Post-cycle alert rules, cooldown and state
│       ├── notifications.py # One notify-send desktop summary per alerting cycle
│       ├── storage.py      # SQLite history store (prices, bars, snapshots, alerts)
│       ├── series.py       # Canonical price series and bar resampling
│       ├── analysis.py     # Technical signal and indicators (RSI, EMA, MACD, Bollinger, ATR)
│       ├── logos.py        # 8-bit pixel-art logos + brand accent colours
│       ├── widgets.py      # Reusable widgets (table rows, asset cards, price format, sparklines)
│       ├── screens.py      # Main dashboard screen layout
│       └── styles.css      # Neon theme CSS
└── tests/
    ├── __init__.py
    ├── test_service.py     # Service layer tests
    └── test_widgets.py     # Widget tests (sparkline, formatting)
```

## Rate Limits

- **CoinGecko:** single batched call for all configured cryptos per refresh cycle
- **Yahoo Finance:** configured symbols fetched sequentially with a delay between each (none after the last)
- **Refresh cycle:** 60 seconds; if a cycle takes longer than 60s, the next is skipped

## Testing

```bash
source .venv/bin/activate
pytest
```

## License

MIT
