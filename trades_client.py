"""
trades_client.py

Thin wrapper around Kalshi's public trades API (GET /markets/trades).
Only responsibility here is talking to Kalshi and handing back plain
trade dicts — no database logic, no CLI parsing, no polling loop.

Unlike kalshi_client.fetch_markets() (a snapshot of current quotes), this
endpoint is filtered per market ticker and paginated via a cursor, so it
needs its own pagination loop to collect a full page set.
"""

import requests

import config
from http_utils import get_with_retry


class TradesClientError(Exception):
    """Raised when a Kalshi trades API request fails."""
    pass


def _headers() -> dict:
    headers = {}
    if config.KALSHI_API_KEY:
        headers["Authorization"] = f"Bearer {config.KALSHI_API_KEY}"
    return headers


def parse_trade_time(created_time: str) -> int:
    """
    Convert Kalshi's created_time string (RFC3339, e.g.
    '2026-08-23T03:57:39.671327Z') into a Unix timestamp, for use as
    the next poll's min_ts watermark.

    Kalshi trims trailing zeros from the fractional-seconds part (e.g.
    '.35718' instead of '.357180'), and Python's datetime.fromisoformat()
    on versions before 3.11 requires exactly 0, 3, or 6 fractional
    digits — so we pad/truncate to 6 before parsing rather than relying
    on fromisoformat's leniency.
    """
    import re
    from datetime import datetime

    ts = created_time[:-1] + "+00:00" if created_time.endswith("Z") else created_time

    match = re.match(r"^(.*?)(\.\d+)?([+-]\d{2}:\d{2})$", ts)
    if match:
        base, frac, tz = match.groups()
        if frac:
            digits = (frac[1:] + "000000")[:6]  # strip leading '.', pad/truncate to 6
            ts = f"{base}.{digits}{tz}"

    return int(datetime.fromisoformat(ts).timestamp())


def fetch_trades(
    ticker: str,
    min_ts: int = None,
    max_ts: int = None,
    limit: int = 1000,
    session: requests.Session = None,
) -> list[dict]:
    """
    Fetch all trades for a single market ticker, following pagination
    until the cursor comes back empty.

    ticker:  exact market ticker, e.g. 'KXF1RACE-DUTGP26-NOR'
             (the /markets/trades endpoint filters by one market at a
             time, not by event — see trades_client module docstring)
    min_ts:  optional Unix timestamp — only trades after this time
    max_ts:  optional Unix timestamp — only trades before this time
    limit:   page size, 1-1000 (Kalshi default 100, max 1000)

    Returns a flat list of trade dicts across all pages. Raises
    TradesClientError on any request failure.
    """
    session = session or requests.Session()
    url = f"{config.KALSHI_API_BASE}/markets/trades"

    all_trades = []
    cursor = None

    while True:
        params = {"ticker": ticker, "limit": limit}
        if min_ts is not None:
            params["min_ts"] = min_ts
        if max_ts is not None:
            params["max_ts"] = max_ts
        if cursor:
            params["cursor"] = cursor

        try:
            resp = get_with_retry(session, url, params=params, headers=_headers(), timeout=10)
        except requests.RequestException as e:
            raise TradesClientError(f"Failed to fetch trades for '{ticker}': {e}") from e

        data = resp.json()
        trades = data.get("trades", [])
        all_trades.extend(trades)

        cursor = data.get("cursor")
        if not cursor or not trades:
            break

    return all_trades


if __name__ == "__main__":
    # Quick sanity check: run `python trades_client.py` to confirm the API
    # is reachable and returning trade data. Uses the pole-market-leading
    # driver's ticker under the configured event as a spot check.
    import kalshi_client

    markets = kalshi_client.fetch_markets(config.KALSHI_EVENT_TICKER)
    if not markets:
        print(f"No markets found for event '{config.KALSHI_EVENT_TICKER}'.")
    else:
        sample_ticker = markets[0]["ticker"]
        trades = fetch_trades(sample_ticker)
        print(f"Fetched {len(trades)} trades for '{sample_ticker}':\n")
        for t in trades[:10]:
            print(f"  {t.get('created_time')}  {t.get('trade_id')}  "
                  f"yes_price={t.get('yes_price_dollars')}  "
                  f"count={t.get('count_fp')}  side={t.get('taker_outcome_side')}")
        if len(trades) > 10:
            print(f"  ... and {len(trades) - 10} more")
