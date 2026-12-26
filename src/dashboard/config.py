"""Centralised configuration for the dashboard."""

import os
from pathlib import Path

# --- Raw configuration ---
APP_DIR_NAME = "dashboard-crypto-stocks"
WATCHLIST_FILENAME = "watchlist.toml"
SETTINGS_FILENAME = "settings.toml"
HISTORY_DB_FILENAME = "history.db"

# --- Startup quote cache ---
LATEST_QUOTES_MAX_AGE_SECONDS = 7 * 24 * 3600

# --- Refresh ---
REFRESH_INTERVAL_SECONDS = 60
INITIAL_REFRESH_DELAY_MAX_SECONDS = 30.0
REFRESH_JITTER_SECONDS = 5.0

# --- Alerts ---
# A fresh alert uses the strong highlight; older cycles fade, then clear.
ALERT_HIGHLIGHT_CYCLES = 3
ALERT_HISTORY_LIMIT = 50

# --- Detail view ---
DETAIL_PERIODS = (60, 120, 240)
DETAIL_DEFAULT_PERIOD = 60
DETAIL_MAX_BARS = max(DETAIL_PERIODS)

# --- CoinGecko ---
COINGECKO_BASE_URL = "https://api.coingecko.com/api/v3"
COINGECKO_CRYPTO_IDS = ["bitcoin", "ethereum", "solana", "zcash"]
COINGECKO_VS_CURRENCY = "usd"
COINGECKO_TIMEOUT_SECONDS = 10

# --- Yahoo Finance ---
YAHOO_STOCK_SYMBOLS = [
    "AMD",
    "ANT",
    "NVDA",
    "TSLA",
    "META",
    "SPCX",
    "AAPL",
    "IBM",
    "GOOGL",
    "SNDK",
]
YAHOO_PSI20_SYMBOLS = [
    "CTT.LS",
    "GALP.LS",
    "PHR.LS",
    "RENE.LS",
    "EDP.LS",
]
YAHOO_TIMEOUT_SECONDS = 10
YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS = 1.0

# --- Built-in display metadata (lowercase key lookup) ---
ASSET_TICKERS = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "solana": "SOL",
    "zcash": "ZEC",
    "amd": "AMD",
    "ant": "ANT",
    "nvda": "NVDA",
    "tsla": "TSLA",
    "meta": "META",
    "spcx": "SPCX",
    "aapl": "AAPL",
    "ibm": "IBM",
    "googl": "GOOGL",
    "sndk": "SNDK",
    "ctt.ls": "CTT",
    "galp.ls": "GALP",
    "phr.ls": "PHR",
    "rene.ls": "REN",
    "edp.ls": "EDP",
}

ASSET_NAMES = {
    "bitcoin": "Bitcoin",
    "ethereum": "Ethereum",
    "solana": "Solana",
    "zcash": "Zcash",
    "amd": "AMD",
    "ant": "Anthropic",
    "nvda": "NVIDIA",
    "tsla": "Tesla",
    "meta": "Meta",
    "spcx": "SpaceX",
    "aapl": "Apple",
    "ibm": "IBM",
    "googl": "Alphabet",
    "sndk": "SanDisk",
    "ctt.ls": "CTT",
    "galp.ls": "Galp",
    "phr.ls": "Pharol",
    "rene.ls": "REN",
    "edp.ls": "EDP",
}

# --- HTTP / retry / circuit breaker ---
HTTP_TIMEOUT_SECONDS = 10
MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 1.0
CIRCUIT_BREAKER_THRESHOLD = 3  # consecutive failures before opening
CIRCUIT_BREAKER_RESET_SECONDS = 30


def default_watchlist_path() -> Path:
    """Path to the user watchlist: $XDG_CONFIG_HOME/dashboard-crypto-stocks/watchlist.toml."""
    config_home = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(config_home) if config_home else Path.home() / ".config"
    return base_dir / APP_DIR_NAME / WATCHLIST_FILENAME


def default_settings_path() -> Path:
    """Path to user settings: $XDG_CONFIG_HOME/dashboard-crypto-stocks/settings.toml."""
    config_home = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(config_home) if config_home else Path.home() / ".config"
    return base_dir / APP_DIR_NAME / SETTINGS_FILENAME


def default_history_path() -> Path:
    """Path to the local history DB: $XDG_STATE_HOME/dashboard-crypto-stocks/history.db."""
    state_home = os.environ.get("XDG_STATE_HOME")
    base_dir = Path(state_home) if state_home else Path.home() / ".local" / "state"
    return base_dir / APP_DIR_NAME / HISTORY_DB_FILENAME
