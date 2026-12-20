# Architecture: equity intraday paper desk

![PaperDesk current architecture](paperdesk-architecture.svg)

The diagram is a high-level view of the current paper-only workflow. The market-data collector writes INDmoney quotes and candles to SQLite; the selection workflow validates the NIFTY 50 + NIFTY Next 50 universe before ORB15 analysis; the deterministic runner (`paperdesk auto`, one cycle a minute) or a Claude trade-loop proposes ORB15 entries or no trade; deterministic risk checks govern paper tickets and simulated fills; and durable audit rows support execution and runner diagnostics.

Kite quotes are kept in a separate cross-check table and are not the strategy's primary market-data source. The dashboard reads the database. No component places a real broker order.

## Key controls

- **Universe coverage:** the selection gate requires 100% coverage across the configured universe. Fresh quote, today's candle, and sufficient history are required; stale quotes are reported as gaps and are not usable.
- **Strategy rules:** ORB15 parameters and risk limits remain unchanged. Current key settings include RVOL ≥ 1.5x (fallback ≥ 0.75x), 14-session lookback, and a 0.25R max-chase limit.
- **Paper execution:** tickets are approved manually (and expire after the timeout), or by the unattended runner's `--approve-paper` flag after the engine rechecks every rule; fills and charges are simulated. Approval and fill are committed atomically, and ticket state transitions are guarded.
- **Auditability:** decisions, ticket outcomes, positions, execution diagnostics, and runner funnel diagnostics are persisted in SQLite.
- **Production status:** historical ORB15 replay evidence remains negative: about −0.12R per trade over one year of Kite history (152 trades, t −1.35), and no tested variant passes the gate (see [`stock-selection.md`](stock-selection.md)). The production gate has **not** passed.

## Supporting documentation

- Selection method: [`stock-selection.md`](stock-selection.md)
- Risk limits: [`../config.toml`](../config.toml)
- INDmoney feed: [`indmoney-feed.md`](indmoney-feed.md)
- Go-live gate: [`go-live.md`](go-live.md)

## Real money: not built, not approved

This repository is for paper-only equity intraday workflows. It does not place broker orders and does not trade F&O. A positive paper workflow or a successful code deployment is not evidence that the strategy is production-ready.
