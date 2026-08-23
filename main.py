"""
main.py

Entry point for kalshi-f1-poller. Wires kalshi_client (quote snapshots),
trades_client (executed trade history), and db (data sink) together into
a poll loop. No API or MySQL logic lives here directly — this is
orchestration only.

Each poll cycle:
    1. Fetch current quotes for every market in the event -> kalshi_f1_quotes
    2. For each of those markets, fetch trades -> kalshi_f1_trades
       (idempotent via INSERT IGNORE on trade_id, so re-fetching overlapping
       windows every poll is safe and simple — no watermark tracking needed)

Usage:
    python main.py
    python main.py --event KXF1RACE-DUTGP26 --interval 15
    python main.py --duration 3600   # auto-stop after 1 hour
    python main.py --no-trades       # quotes only, skip trade capture
"""

import argparse
import sys
import time
from datetime import datetime, timezone

import requests
from mysql.connector import Error as MySQLError

import config
import db
from kalshi_client import fetch_markets, KalshiClientError
from trades_client import fetch_trades, parse_trade_time, TradesClientError

# How far to rewind the watermark on each poll, in seconds. Small overlap
# is intentional and safe — INSERT IGNORE on trade_id dedupes anything
# re-fetched, but this protects against a trade landing right at the
# edge of the previous poll's min_ts due to API/clock latency.
WATERMARK_OVERLAP_SECONDS = 5


def parse_args():
    parser = argparse.ArgumentParser(description="Poll Kalshi F1 market data into MySQL")
    parser.add_argument("--event", default=config.KALSHI_EVENT_TICKER,
                         help=f"Kalshi event ticker (default from .env: {config.KALSHI_EVENT_TICKER})")
    parser.add_argument("--interval", type=int, default=config.POLL_INTERVAL_SECONDS,
                         help=f"Poll interval in seconds (default from .env: {config.POLL_INTERVAL_SECONDS})")
    parser.add_argument("--duration", type=int, default=0,
                         help="Stop after N seconds (0 = run until Ctrl+C)")
    parser.add_argument("--no-trades", action="store_true",
                         help="Skip trade capture, only poll quotes")
    return parser.parse_args()


def summarize(markets: list[dict]) -> str:
    top = sorted(markets, key=lambda m: (m.get("last_price_dollars") or "0"), reverse=True)[:3]
    return ", ".join(
        f"{m.get('yes_sub_title') or m.get('ticker')}: {m.get('last_price_dollars')}"
        for m in top
    )


def capture_trades(conn, markets: list[dict], event_ticker: str, session: requests.Session,
                    captured_ts, watermarks: dict) -> int:
    """
    Loop over every market ticker in this event and pull only trades
    since that ticker's watermark (last-seen trade time), inserting into
    kalshi_f1_trades. Updates watermarks in place after each fetch.

    watermarks: dict of {market_ticker: unix_ts}. On first sight of a
    ticker not yet in this dict, checks the DB for its latest captured
    trade (so a restart resumes correctly rather than re-fetching full
    history). Returns total trades processed across all markets.
    """
    total = 0
    for m in markets:
        market_ticker = m.get("ticker")
        if not market_ticker:
            continue

        if market_ticker not in watermarks:
            watermarks[market_ticker] = db.get_latest_trade_ts(conn, market_ticker)

        watermark = watermarks[market_ticker]
        min_ts = (watermark - WATERMARK_OVERLAP_SECONDS) if watermark else None

        try:
            trades = fetch_trades(market_ticker, min_ts=min_ts, session=session)
        except TradesClientError as e:
            print(f"  trades error for {market_ticker}: {e}", file=sys.stderr)
            continue

        if trades:
            n = db.insert_trades(conn, trades, event_ticker, market_ticker, captured_ts)
            total += n

            newest = max(parse_trade_time(t["created_time"]) for t in trades if t.get("created_time"))
            watermarks[market_ticker] = max(watermark or 0, newest)

    return total


def main():
    args = parse_args()

    try:
        conn = db.get_connection()
        db.ensure_table(conn)
    except MySQLError as e:
        print(f"MySQL connection/setup failed: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Connected to MySQL {config.MYSQL_HOST}:{config.MYSQL_PORT}/{config.MYSQL_DATABASE}")
    print(f"Polling event '{args.event}' every {args.interval}s "
          f"-> `{config.MYSQL_TABLE}`" + ("" if args.no_trades else " + `kalshi_f1_trades`"))
    print("Press Ctrl+C to stop.\n")

    session = requests.Session()
    start = time.time()
    poll_count = 0
    watermarks = {}  # market_ticker -> unix_ts of last-seen trade, persists across polls

    try:
        while True:
            poll_ts = datetime.now(timezone.utc)

            try:
                markets = fetch_markets(args.event, session=session)
            except KalshiClientError as e:
                print(f"[{poll_ts.isoformat()}] {e}", file=sys.stderr)
                markets = []

            if not markets:
                print(f"[{poll_ts.isoformat()}] No markets returned for event '{args.event}'.")
            else:
                try:
                    if not conn.is_connected():
                        conn.reconnect(attempts=3, delay=2)

                    n_quotes = db.insert_quotes(conn, markets, poll_ts)

                    trade_summary = ""
                    if not args.no_trades:
                        n_trades = capture_trades(conn, markets, args.event, session, poll_ts, watermarks)
                        trade_summary = f" | {n_trades} trades processed"

                    poll_count += 1
                    print(f"[{poll_ts.isoformat()}] poll #{poll_count} | {n_quotes} quote rows"
                          f"{trade_summary} | top: {summarize(markets)}")
                except MySQLError as e:
                    print(f"[{poll_ts.isoformat()}] MySQL error: {e}", file=sys.stderr)

            if args.duration and (time.time() - start) >= args.duration:
                print("Duration reached, stopping.")
                break

            time.sleep(args.interval)

    except KeyboardInterrupt:
        print(f"\nStopped. {poll_count} polls completed.")
    finally:
        try:
            conn.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
