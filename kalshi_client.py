"""
kalshi_client.py

Thin wrapper around Kalshi's public market data API. Only responsibility
here is talking to Kalshi and handing back plain data — no database logic,
no CLI parsing, no polling loop. Keeps this swappable if the data source
ever changes.
"""

import requests

import config
from http_utils import get_with_retry


class KalshiClientError(Exception):
    """Raised when a Kalshi API request fails."""
    pass


def _headers() -> dict:
    headers = {}
    if config.KALSHI_API_KEY:
        headers["Authorization"] = f"Bearer {config.KALSHI_API_KEY}"
    return headers


def fetch_markets(event_ticker: str, session: requests.Session = None) -> list[dict]:
    """
    Fetch all markets (contracts) under a given Kalshi event ticker.

    Returns a list of market dicts as returned by the API, e.g. one per
    driver for an F1 race-winner event. Raises KalshiClientError on any
    request failure so callers can handle it without needing to know
    about requests.RequestException directly.
    """
    session = session or requests.Session()
    url = f"{config.KALSHI_API_BASE}/markets"
    params = {"event_ticker": event_ticker, "limit": 100}

    try:
        resp = get_with_retry(session, url, params=params, headers=_headers(), timeout=10)
    except requests.RequestException as e:
        raise KalshiClientError(f"Failed to fetch markets for '{event_ticker}': {e}") from e

    data = resp.json()
    return data.get("markets", [])


if __name__ == "__main__":
    # Quick sanity check: run `python kalshi_client.py` to confirm the API
    # is reachable and returning data for the configured event ticker.
    markets = fetch_markets(config.KALSHI_EVENT_TICKER)
    print(f"Fetched {len(markets)} markets for event '{config.KALSHI_EVENT_TICKER}':\n")
    for m in markets:
        print(f"  {m.get('ticker'):<30} {m.get('yes_sub_title') or m.get('subtitle'):<25} "
              f"last={m.get('last_price')}c  yes_bid={m.get('yes_bid')}  yes_ask={m.get('yes_ask')}")
