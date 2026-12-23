"""Centralised configuration for the dashboard."""

# --- Refresh ---
REFRESH_INTERVAL_SECONDS = 60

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
]
YAHOO_TIMEOUT_SECONDS = 10
YAHOO_DELAY_BETWEEN_REQUESTS_SECONDS = 1.0

# --- HTTP / retry / circuit breaker ---
HTTP_TIMEOUT_SECONDS = 10
MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 1.0
CIRCUIT_BREAKER_THRESHOLD = 3  # consecutive failures before opening
CIRCUIT_BREAKER_RESET_SECONDS = 30

# --- UI ---
CURRENCY_SYMBOL = "$"
NEON_GREEN = "#00ff9d"
NEON_PINK = "#ff00ff"
NEON_BLUE = "#00bfff"
NEON_YELLOW = "#ffff00"
BG_COLOR = "#0a0a0a"
PANEL_BORDER = "#1a1a2e"
