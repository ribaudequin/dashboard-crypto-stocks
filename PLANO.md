# PLAN — Crypto & Stocks Terminal Dashboard

## Goal
A terminal (CLI) dashboard showing live prices for 4 cryptocurrencies (Bitcoin, Ethereum, Solana, Zcash) and 9 stocks (AMD, ANT, NVDA, TSLA, META, SPCX, AAPL, IBM, GOOGL), using free APIs (CoinGecko + Yahoo Finance) with rate-limit-respecting refresh, and a visually striking "Hollywood" terminal UI (neon colours, panels, tables, sparklines).

## Decisions
- **[Stack]** — Python 3 + Textual (TUI framework with CSS-like styling). Chosen over Rich because it offers animations, modular layouts and a more immersive "application" feel in the terminal.
- **[Data sources]** — CoinGecko (crypto, no API key, ~10–30 req/min) + `yfinance` (stocks, unofficial Yahoo Finance, no key). Both free and key-free for now.
- **[Non-blocking data layer]** — All network I/O must run outside the Textual asyncio event loop: `httpx` async for CoinGecko, and `yfinance` executed via `run_in_executor`. No synchronous blocking call may freeze the UI.
- **[Rate limits]** — Refresh every 60 seconds. CoinGecko crypto quotes fetched in **a single batched call** (`/simple/price?ids=bitcoin,ethereum,solana,zcash`) to save rate limit. Yahoo Finance stock quotes fetched sequentially with a small delay between each. If a full refresh cycle takes longer than 60 seconds, the next cycle is skipped (no overlapping updates).
- **[Failure handling]** — Every API call has a short timeout (5–10 s), retry with exponential backoff, and a circuit breaker. On failure, the dashboard keeps showing the **last known value** (in-memory cache) instead of "N/D" or blank panels. Per-asset error state is tracked so the UI can show "offline" vs "stale" vs "live".
- **[ANT / SPCX]** — Included in the stock list as requested. Both are public (ANT IPO 2026-11-18, SPCX IPO 2026-06-12); Yahoo Finance should return quotes. If a symbol is invalid or missing, the dashboard shows a differentiated per-asset error, not a generic "N/D".
- **[Versioning]** — SemVer `MAJOR.MINOR.PATCH` (replaces the non-standard `A.B.C.D`).
- **[Persistence]** — None (read-only live dashboard). In-memory cache of last known values only; no database, no local storage.
- **[Testing]** — Mock-based unit tests for both API clients (success, 429, timeout, invalid JSON) before any UI integration. No live-network dependency in tests.
- **[Packaging]** — `pyproject.toml` with pinned versions (`textual==x.y.z`, `yfinance==x.y.z`, `httpx==x.y.z`), `console_scripts` entry point, reproducible `pip install .`.

## Structure
```
project/
├── AGENTS.md
├── MEMORY.md
├── PLANO.md
├── TODO.md
├── SUMMARY.md
├── pyproject.toml
├── requirements.txt
├── README.md
├── src/
│   ├── __init__.py
│   ├── __main__.py          # Entry point for `python -m dashboard`
│   ├── main.py              # Textual App bootstrap
│   ├── config.py            # Centralised config (intervals, timeouts, URLs, currency)
│   ├── models.py            # Data models for crypto and stock quotes
│   ├── api/
│   │   ├── __init__.py
│   │   ├── client.py        # Base async HTTP client with timeout/retry/circuit breaker
│   │   ├── coingecko.py     # Batched CoinGecko client (single call for all crypto)
│   │   └── yfinance.py      # Yahoo Finance client via run_in_executor
│   ├── service.py           # Service layer: orchestrate refresh, cache last known values, error state
│   ├── widgets.py           # Reusable widgets (price panel, sparkline, table)
│   ├── screens.py           # Main dashboard screen layout
│   └── styles.css           # Textual CSS (neon palette, panels, animations)
└── tests/
    ├── __init__.py
    ├── test_coingecko.py    # Mocked API client tests
    ├── test_yfinance.py     # Mocked API client tests
    └── test_service.py      # Service layer tests (retry, cache, fallback)
```

## 🛡️ Backup and Remote
- Remote configured: none yet
- Backup location: none yet
