"""
config.py

Loads configuration from .env and validates required values are present.
Fails fast (RuntimeError) at import time if anything required is missing,
so you find out immediately rather than partway through a poll loop.

Every other module should import settings from here rather than reading
os.environ directly — this is the single source of truth for config.
"""

import os
from dotenv import load_dotenv

load_dotenv()  # reads .env in the current working directory, if present


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            f"Check your .env file against .env.example."
        )
    return value


def _optional(name: str, default: str) -> str:
    return os.environ.get(name, default)


# --- Kalshi ---
KALSHI_API_KEY = os.environ.get("KALSHI_API_KEY")  # optional — public data doesn't need it
KALSHI_API_BASE = _optional("KALSHI_API_BASE", "https://api.elections.kalshi.com/trade-api/v2")
KALSHI_EVENT_TICKER = _optional("KALSHI_EVENT_TICKER", "KXF1RACE-DUTGP26")
POLL_INTERVAL_SECONDS = int(_optional("POLL_INTERVAL_SECONDS", "15"))

# --- MySQL ---
MYSQL_HOST = _optional("MYSQL_HOST", "localhost")
MYSQL_PORT = int(_optional("MYSQL_PORT", "3306"))
MYSQL_USER = _require("MYSQL_USER")
MYSQL_PASSWORD = _require("MYSQL_PASSWORD")
MYSQL_DATABASE = _require("MYSQL_DATABASE")
MYSQL_TABLE = _optional("MYSQL_TABLE", "kalshi_f1_quotes")


if __name__ == "__main__":
    # Quick sanity check: run `python config.py` to confirm .env is being
    # read correctly without printing secrets.
    print("Config loaded OK:")
    print(f"  KALSHI_API_BASE       = {KALSHI_API_BASE}")
    print(f"  KALSHI_EVENT_TICKER   = {KALSHI_EVENT_TICKER}")
    print(f"  POLL_INTERVAL_SECONDS = {POLL_INTERVAL_SECONDS}")
    print(f"  MYSQL_HOST            = {MYSQL_HOST}")
    print(f"  MYSQL_PORT            = {MYSQL_PORT}")
    print(f"  MYSQL_DATABASE        = {MYSQL_DATABASE}")
    print(f"  MYSQL_TABLE           = {MYSQL_TABLE}")
    print(f"  MYSQL_USER            = {'set' if MYSQL_USER else 'MISSING'}")
    print(f"  MYSQL_PASSWORD        = {'set' if MYSQL_PASSWORD else 'MISSING'}")
    print(f"  KALSHI_API_KEY        = {'set' if KALSHI_API_KEY else 'not set (ok, optional)'}")
