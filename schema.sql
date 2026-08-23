-- schema.sql
--
-- Standalone schema for kalshi-f1-poller. Run this manually once against
-- your database (via `mysql < schema.sql`, a GUI tool, etc.) instead of
-- relying on the app to create the table at runtime.
--
-- Usage:
--   mysql -u your_user -p your_database < schema.sql
--
-- NOTE (2026-08): Kalshi's API returns prices as fixed-point DOLLAR
-- strings (e.g. yes_bid_dollars: "0.5600"), not integer cents like older
-- docs/tutorials show. Columns below are DECIMAL to match. Contract
-- counts (volume, open interest) are also fixed-point strings
-- (*_fp fields, e.g. "10.00").

-- CREATE DATABASE IF NOT EXISTS kalshi_f1 CHARACTER SET utf8mb4;
-- USE kalshi_f1;

-- If you already created the table with the old INT columns, drop it
-- first (safe to do now since those rows never had price data in them):
--   DROP TABLE IF EXISTS kalshi_f1_quotes;

CREATE TABLE IF NOT EXISTS kalshi_f1_quotes (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY,
    poll_ts_utc    DATETIME(6)    NOT NULL,   -- timestamp of the poll, UTC, microsecond precision
    event_ticker   VARCHAR(64)    NOT NULL,   -- e.g. KXF1RACE-DUTGP26
    market_ticker  VARCHAR(64)    NOT NULL,   -- one per contract/driver within the event
    yes_sub_title  VARCHAR(255),              -- human-readable label, e.g. driver name
    status         VARCHAR(32),               -- initialized, active, closed, determined, finalized, etc.

    yes_bid        DECIMAL(10,6),             -- best YES bid, in dollars (from yes_bid_dollars)
    yes_bid_size   DECIMAL(12,2),             -- contract size at best YES bid (from yes_bid_size_fp)
    yes_ask        DECIMAL(10,6),             -- best YES ask, in dollars (from yes_ask_dollars)
    yes_ask_size   DECIMAL(12,2),             -- contract size at best YES ask (from yes_ask_size_fp)
    no_bid         DECIMAL(10,6),             -- best NO bid, in dollars (from no_bid_dollars)
    no_ask         DECIMAL(10,6),             -- best NO ask, in dollars (from no_ask_dollars)
    last_price     DECIMAL(10,6),             -- last traded price, in dollars (from last_price_dollars)

    volume         DECIMAL(12,2),             -- total contract volume (from volume_fp)
    volume_24h     DECIMAL(12,2),             -- rolling 24h volume (from volume_24h_fp)
    open_interest  DECIMAL(12,2),             -- from open_interest_fp

    liquidity      DECIMAL(10,6),             -- DEPRECATED by Kalshi; always 0.0000 as of 2026-08

    INDEX idx_market_ts (market_ticker, poll_ts_utc),
    INDEX idx_event_ts  (event_ticker, poll_ts_utc)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- kalshi_f1_trades
--
-- One row per actual executed trade (not a periodic snapshot like
-- kalshi_f1_quotes). Populated from GET /markets/trades, filtered per
-- market ticker. trade_id is unique per trade on Kalshi's side, so
-- inserts use INSERT IGNORE against uq_trade_id to make re-polling
-- overlapping time windows safe (no duplicate rows even if the same
-- trade shows up across two polls).

CREATE TABLE IF NOT EXISTS kalshi_f1_trades (
    id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
    trade_id           VARCHAR(64)   NOT NULL,   -- Kalshi's unique trade identifier
    event_ticker       VARCHAR(64)   NOT NULL,   -- e.g. KXF1RACE-DUTGP26 (not returned by the API; we attach it ourselves)
    market_ticker      VARCHAR(64)   NOT NULL,   -- e.g. KXF1RACE-DUTGP26-NOR
    yes_price          DECIMAL(10,6),            -- YES price for this trade, in dollars (from yes_price_dollars)
    no_price           DECIMAL(10,6),            -- NO price for this trade, in dollars (from no_price_dollars)
    count              DECIMAL(12,2),            -- number of contracts traded (from count_fp)
    taker_outcome_side VARCHAR(8),                -- 'yes' or 'no' — which side the taker was positioned for
    taker_book_side    VARCHAR(8),                -- 'bid' or 'ask' — same direction, book vocabulary
    is_block_trade     BOOLEAN,                   -- true if matched off-book (RFQ/negotiated), false if on standard order book
    trade_created_time DATETIME(6)   NOT NULL,    -- when Kalshi executed the trade (from created_time)
    captured_ts_utc    DATETIME(6)   NOT NULL,    -- when our poller recorded this row (for our own bookkeeping)

    UNIQUE KEY uq_trade_id (trade_id),
    INDEX idx_market_time (market_ticker, trade_created_time),
    INDEX idx_event_time  (event_ticker, trade_created_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
