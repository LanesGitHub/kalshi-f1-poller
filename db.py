"""
db.py

MySQL connection handling and data access for kalshi-f1-poller. Only
responsibility here is talking to the database — no knowledge of Kalshi
HTTP details beyond parsing the fields it hands us, no CLI parsing, no
polling loop.

Table schema lives in schema.sql (single source of truth). This module
executes that file on startup to ensure both tables exist, rather than
keeping a second copy of the CREATE TABLE statements in Python.

NOTE (2026-08): Kalshi's API returns prices as fixed-point DOLLAR
strings (e.g. "yes_bid_dollars": "0.5600") and contract counts as
fixed-point count strings (e.g. "volume_fp": "10.00") — not plain integer
cents like older tutorials show. _to_decimal() below handles the string
-> float conversion, treating missing/empty values as NULL.
"""

import os

import mysql.connector
from mysql.connector import Error as MySQLError

import config

SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")

INSERT_QUOTE_SQL = f"""
INSERT INTO {config.MYSQL_TABLE} (
    poll_ts_utc, event_ticker, market_ticker, yes_sub_title, status,
    yes_bid, yes_bid_size, yes_ask, yes_ask_size, no_bid, no_ask, last_price,
    volume, volume_24h, open_interest, liquidity
) VALUES (
    %(poll_ts_utc)s, %(event_ticker)s, %(market_ticker)s, %(yes_sub_title)s, %(status)s,
    %(yes_bid)s, %(yes_bid_size)s, %(yes_ask)s, %(yes_ask_size)s, %(no_bid)s, %(no_ask)s, %(last_price)s,
    %(volume)s, %(volume_24h)s, %(open_interest)s, %(liquidity)s
);
"""

INSERT_TRADE_SQL = """
INSERT IGNORE INTO kalshi_f1_trades (
    trade_id, event_ticker, market_ticker, yes_price, no_price, count,
    taker_outcome_side, taker_book_side, is_block_trade,
    trade_created_time, captured_ts_utc
) VALUES (
    %(trade_id)s, %(event_ticker)s, %(market_ticker)s, %(yes_price)s, %(no_price)s, %(count)s,
    %(taker_outcome_side)s, %(taker_book_side)s, %(is_block_trade)s,
    %(trade_created_time)s, %(captured_ts_utc)s
);
"""


def _to_decimal(value):
    """
    Convert a Kalshi fixed-point string (dollars or contract count) to a
    float for storage. Returns None for missing/empty/unparseable values
    so they land as SQL NULL rather than erroring or silently becoming 0.
    """
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def get_connection():
    """Open a new MySQL connection using settings from config.py."""
    return mysql.connector.connect(
        host=config.MYSQL_HOST,
        port=config.MYSQL_PORT,
        user=config.MYSQL_USER,
        password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DATABASE,
        autocommit=True,
    )


def _strip_sql_comments(raw_sql: str) -> str:
    """
    Remove '-- ...' comments from each line before we do anything else
    with the SQL. Splitting on ';' has to happen *after* this, not
    before — a semicolon used as ordinary punctuation inside a comment
    (e.g. "-- deprecated by Kalshi; always 0.0000") would otherwise be
    mistaken for a statement terminator and chop a CREATE TABLE in half.
    """
    lines = []
    for line in raw_sql.splitlines():
        idx = line.find("--")
        lines.append(line[:idx] if idx != -1 else line)
    return "\n".join(lines)


def ensure_table(conn):
    """
    Run schema.sql against the connection to make sure both tables exist.
    Safe to call every time the app starts — schema.sql uses
    CREATE TABLE IF NOT EXISTS throughout.
    """
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        raw_sql = f.read()

    cleaned_sql = _strip_sql_comments(raw_sql)
    statements = [s.strip() for s in cleaned_sql.split(";") if s.strip()]

    cur = conn.cursor()
    for statement in statements:
        cur.execute(statement)
    cur.close()


def insert_quotes(conn, markets: list[dict], poll_ts) -> int:
    """
    Insert one row per market/contract for this poll into kalshi_f1_quotes.
    Returns the number of rows inserted.

    Reads Kalshi's current fixed-point field names (*_dollars, *_fp) and
    converts them to floats for storage.
    """
    rows = [
        {
            "poll_ts_utc": poll_ts,
            "event_ticker": m.get("event_ticker"),
            "market_ticker": m.get("ticker"),
            "yes_sub_title": m.get("yes_sub_title") or m.get("subtitle"),
            "status": m.get("status"),

            "yes_bid": _to_decimal(m.get("yes_bid_dollars")),
            "yes_bid_size": _to_decimal(m.get("yes_bid_size_fp")),
            "yes_ask": _to_decimal(m.get("yes_ask_dollars")),
            "yes_ask_size": _to_decimal(m.get("yes_ask_size_fp")),
            "no_bid": _to_decimal(m.get("no_bid_dollars")),
            "no_ask": _to_decimal(m.get("no_ask_dollars")),
            "last_price": _to_decimal(m.get("last_price_dollars")),

            "volume": _to_decimal(m.get("volume_fp")),
            "volume_24h": _to_decimal(m.get("volume_24h_fp")),
            "open_interest": _to_decimal(m.get("open_interest_fp")),

            "liquidity": _to_decimal(m.get("liquidity_dollars")),  # deprecated by Kalshi, always 0
        }
        for m in markets
    ]

    cur = conn.cursor()
    cur.executemany(INSERT_QUOTE_SQL, rows)
    cur.close()
    return len(rows)


def get_latest_trade_ts(conn, market_ticker: str):
    """
    Return the Unix timestamp of the most recent trade already captured
    for this market ticker, or None if we have no trades for it yet.

    Used to seed an in-memory watermark on startup (or after a restart)
    so the poller resumes from where it left off instead of re-fetching
    a market's entire trade history every time.

    Deliberately does NOT use MySQL's UNIX_TIMESTAMP() for this — that
    function assumes the stored DATETIME is in the server's configured
    time_zone, which is typically local system time, not UTC. Since we
    always store UTC values (with no timezone marker, because DATETIME
    doesn't carry one), UNIX_TIMESTAMP() would silently misinterpret
    them as local time and shift the result by the server's UTC offset —
    which, depending on the sign, can seed a watermark hours in the
    *future*, causing every subsequent fetch to ask for trades that
    haven't happened yet and get nothing back. Converting in Python with
    an explicit UTC tag avoids that entirely.
    """
    from datetime import timezone

    cur = conn.cursor()
    cur.execute(
        "SELECT MAX(trade_created_time) FROM kalshi_f1_trades WHERE market_ticker = %s",
        (market_ticker,),
    )
    row = cur.fetchone()
    cur.close()
    if row and row[0] is not None:
        return int(row[0].replace(tzinfo=timezone.utc).timestamp())
    return None


def insert_trades(conn, trades: list[dict], event_ticker: str, market_ticker: str, captured_ts) -> int:
    """
    Insert trades for a single market ticker into kalshi_f1_trades.
    Uses INSERT IGNORE against the UNIQUE KEY on trade_id, so re-fetching
    overlapping time windows across polls is safe — already-seen trades
    are silently skipped rather than erroring or duplicating.

    Returns the number of trades passed in (not the number actually
    inserted — MySQL doesn't report that cleanly for INSERT IGNORE with
    executemany, and for a poller "how many new trades did we see this
    round" is usually a less useful number than "how many total trades
    exist for this market" which you can just query directly).
    """
    if not trades:
        return 0

    rows = [
        {
            "trade_id": t.get("trade_id"),
            "event_ticker": event_ticker,
            "market_ticker": market_ticker,
            "yes_price": _to_decimal(t.get("yes_price_dollars")),
            "no_price": _to_decimal(t.get("no_price_dollars")),
            "count": _to_decimal(t.get("count_fp")),
            "taker_outcome_side": t.get("taker_outcome_side"),
            "taker_book_side": t.get("taker_book_side"),
            "is_block_trade": t.get("is_block_trade"),
            "trade_created_time": t.get("created_time"),
            "captured_ts_utc": captured_ts,
        }
        for t in trades
    ]

    cur = conn.cursor()
    cur.executemany(INSERT_TRADE_SQL, rows)
    cur.close()
    return len(rows)


if __name__ == "__main__":
    # Quick sanity check: run `python db.py` to confirm the connection
    # works and both tables exist (creating them if needed).
    try:
        conn = get_connection()
        print(f"Connected to MySQL {config.MYSQL_HOST}:{config.MYSQL_PORT}/{config.MYSQL_DATABASE}")
        ensure_table(conn)
        print(f"Tables `{config.MYSQL_TABLE}` and `kalshi_f1_trades` are ready.")
        conn.close()
    except MySQLError as e:
        print(f"MySQL error: {e}")
