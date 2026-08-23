# kalshi-f1-poller

Polls Kalshi's public market data API for an F1 event and captures both
live quote snapshots and the full executed trade tape into MySQL.

Built for capturing pricing and trade flow on Kalshi's F1 race-winner
market (e.g. `KXF1RACE-DUTGP26` for the Dutch Grand Prix) leading into
and through a race.

## What it captures

Two tables, two different jobs:

**`kalshi_f1_quotes`** — a periodic snapshot. Every poll, one row per
driver/contract in the event: current bid/ask, last price, volume, open
interest. Good for "what did the market think at time X."

**`kalshi_f1_trades`** — the actual trade tape. Every individual executed
trade, captured once (deduped via a `UNIQUE KEY` on `trade_id`, so
re-polling overlapping windows is always safe). Good for "what actually
traded, at what price, when."

## Project structure

```
config.py          loads and validates .env, single source of truth for settings
kalshi_client.py    wraps GET /markets — quote snapshots for all contracts in an event
trades_client.py    wraps GET /markets/trades — paginated trade history per market ticker
http_utils.py       shared GET-with-retry helper (handles 429 rate limiting)
db.py               MySQL connection, schema setup, inserts for both tables
main.py             orchestration: CLI args, poll loop, wires everything together
schema.sql          standalone DDL for both tables (single source of truth for schema)
```

Each module has a single job and can be run directly for a quick sanity
check, e.g. `python kalshi_client.py` or `python db.py`.

## Setup

```bash
git clone <your-repo-url>
cd kalshi-f1-poller
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` with your MySQL credentials, then create the schema:

```powershell
Get-Content schema.sql | mysql -u your_user -p your_database
```

(On macOS/Linux: `mysql -u your_user -p your_database < schema.sql`)

## Usage

```bash
python main.py
```

Flags override anything set in `.env`:

```bash
python main.py --event KXF1RACE-DUTGP26 --interval 5
python main.py --duration 7200       # auto-stop after 2 hours
python main.py --no-trades           # quotes only, skip trade capture
```

Run multiple instances pointed at different `--event` tickers to capture
several markets in parallel (e.g. race winner + pole position).

## How polling works

**Quotes**: one call to `GET /markets?event_ticker=...` per poll returns
every contract in the event at once — cheap, one row per driver per poll.

**Trades**: `GET /markets/trades` only filters by a single market ticker,
not by event, so the poller loops over every driver ticker each cycle.
To avoid re-walking a market's entire trade history on every poll, each
ticker has a **watermark** (the timestamp of the last trade already
captured) — on startup this is seeded from the database
(`MAX(trade_created_time)` per ticker), then kept in memory and advanced
as new trades come in. Only trades since the watermark are requested,
with a small overlap buffer for safety; `INSERT IGNORE` on `trade_id`
handles any resulting duplicates. This is what makes short poll intervals
(down to a few seconds) practical without running into rate limits.

Both `kalshi_client.py` and `trades_client.py` retry on HTTP 429 with
exponential backoff (or honor `Retry-After` if Kalshi sends one) via the
shared `http_utils.get_with_retry()`.

## Schema notes

Kalshi's API returns prices as fixed-point **dollar strings**
(`yes_bid_dollars: "0.5600"`) and contract counts as fixed-point **count
strings** (`volume_fp: "10.00"`) — not integer cents like some older
tutorials show. `db.py`'s `_to_decimal()` converts these to floats for
storage; both tables use `DECIMAL` columns to match.

`liquidity` is captured but Kalshi has deprecated that field — it will
always return `0.0000` regardless of actual market liquidity. Bid/ask
size (`yes_bid_size`, `yes_ask_size`) or the bid-ask spread are better
liquidity proxies if you need one.

## Notes

- No API key is required for read-only public market/trade data. Set
  `KALSHI_API_KEY` in `.env` only if you have one.
- The poller auto-reconnects to MySQL if the connection drops mid-run.
- `.env` is gitignored — never commit real credentials. `.env.example`
  is the template.
