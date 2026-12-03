# INDmoney feed facts (recorded 2026-12-03, 09:15 IST)

Sources: a 10-minute live recording (`research/indmoney-ws-2026-12-03.jsonl`, probe `research/indmoney_probe.py`) and the
public API docs (api-docs.indstocks.com). Everything below marked "recorded" was seen live.

## WebSocket `wss://ws-prices.indstocks.com/api/v1/ws/prices`, mode `quote`

Message (recorded):

    {"mode":"quote","instrument":"2885","timestamp":1796269516242,
     "data":{"open":1358.1,"high":1358.7,"low":1354.2,"close":1357.2,"prev_close":1349.1,"volume":270746}}

| Wire field | Meaning | Engine quote field |
|---|---|---|
| `instrument` | security id, no `NSE:` prefix; NIFTY 50 is `40000001` | `token` (int) and the symbol key (`NSE:<name>`, `NSE:NIFTY 50`) |
| `timestamp` | exchange time, epoch milliseconds | `ts` and `traded` (ISO, +05:30) |
| `data.close` | **the live last price** (it changes every tick) | `last` |
| `data.open/high/low` | day's open, high, low so far | `high`, `low` (open unused) |
| `data.prev_close` | previous session close | `prev_close` |
| `data.volume` | cumulative day volume; 0 for the index | `volume` |
| (none) | **no bid, no ask, no depth, no average price** | `bid = ask = last` unless the REST book is fresh (see below); `vwap` computed by the collector from volume changes |

Fix (2026-12-03): the collector polls the real order book from REST `GET /market/quotes/mkt` every 2 s for watchlist names and
open positions only, and uses its best bid and ask (quote field `book: "real"`). Any other name, or a book older than 10 s, gets
bid = ask = last (`book: "last"`): exits still work on it, but the engine refuses new entries without a real book.
Response shape: `data[NSE_<id>].market_depth[NSE_<id>].depth[0].buy.price` and `.sell.price`, strings like "1,161.50".
Quote APIs: 5 requests a second, up to 1000 instruments a call. VWAP starts from the collector's first tick, so a late start under-weights the
morning.

Rates (recorded, 108 s window): stocks about 125 ticks a minute each, NIFTY 50 about 600 a minute. NIFTY does stream.
Receive lag against the exchange timestamp: median 7 ms, max 0.22 s. Docs: up to 3 connections per user and 3000
instruments per connection. Subscribe: `{"action":"subscribe","mode":"quote","instruments":["NSE:2885","NIDX:40000001"]}`.

## REST history `GET /market/historical/{interval}`

Query: `scrip-codes` (max 5, e.g. `NSE_2885`, index `NIDX_40000001`), `start_time`, `end_time` (epoch ms). Candle `ts` is epoch
seconds. Range cap per call (docs): 7 days for 1/2/3/4/5/10/15/30-minute, 15 days for 60-240-minute, 1 year for day/week/month;
a wider window silently returns the maximum window. Data APIs: 5 requests a second, 100,000 a day.

History depth (recorded, RELIANCE): both `15minute` and `1minute` reach back to **2024-08-27**, about 2.27 years. The 2-year
backtest gate is therefore reachable from INDmoney for 15-minute data.
