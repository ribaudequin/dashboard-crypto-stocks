# Crypto & Stocks Terminal Dashboard

A visually striking terminal (TUI) dashboard showing live prices for 4 cryptocurrencies and 9 stocks, built with Python + Textual.

## Features

- **Cryptocurrencies:** Bitcoin, Ethereum, Solana, Zcash (via CoinGecko, free, no API key)
- **Stocks:** AMD, ANT, NVDA, TSLA, META, SPCX, AAPL, IBM, GOOGL (via Yahoo Finance, free, no API key)
- **Neon trading-floor UI:** dark theme, brand-coloured assets, 8-bit pixel-art logos (half-block characters), sparkline mini-charts, live clock and refresh countdown
- **Three layouts, cycled with `c`:**
  - **Professional table (default):** no icons or logos — one dense line per asset filling the full terminal width (extra space shared by columns), with a coloured bar, coloured ticker/name, right-aligned values, price, 24h %, signal, RSI, EMA gap % (EMA 9 vs EMA 21), sparkline, source, updated time and status (columns adapt to terminal width)
  - **Compact cards:** 3 columns when wide enough (all 13 assets fit on one screen), short cards with accent bar
  - **Icon cards:** 2 columns, tall rounded cards with 8-bit pixel logos
- **Real sparkline history:** 7 days for crypto (one batched CoinGecko `/coins/markets` call with `sparkline=true`) and 5 days for stocks (Yahoo `range=5d&interval=15m`), loaded at startup and refreshed every 60 s
- **Technical signal:** each card shows ▲ COMPRA / ▼ VENDA / ■ MANTER from a composite score (RSI 14, EMA 9 vs 21, momentum, trend) on the price history — informational only, not financial advice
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
| `r` | Manual refresh |
| `c` | Cycle layout (professional table / compact / icon cards) |
| `q` or `Ctrl+C` | Quit |

The dashboard auto-refreshes every 60 seconds. Press `r` to force an immediate refresh.

Logs are written to `~/.local/state/dashboard-crypto-stocks/dashboard.log` (or `$XDG_STATE_HOME/dashboard-crypto-stocks/dashboard.log`), never to the terminal, so they do not draw over the interface.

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
│       ├── config.py       # Centralised configuration
│       ├── models.py       # Data models for quotes
│       ├── api/
│       │   ├── client.py   # Base async HTTP client (retry, circuit breaker)
│       │   ├── coingecko.py # CoinGecko client (batched single call)
│       │   └── yfinance.py # Yahoo Finance chart API client
│       ├── service.py      # Refresh orchestration, cache, error state
│       ├── analysis.py     # Technical signal (RSI, EMA, momentum, trend)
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

- **CoinGecko:** single batched call for all 4 cryptos per refresh cycle
- **Yahoo Finance:** symbols fetched sequentially with 2s delay between each
- **Refresh cycle:** 60 seconds; if a cycle takes longer than 60s, the next is skipped

## Testing

```bash
source .venv/bin/activate
pytest
```

## License

MIT
