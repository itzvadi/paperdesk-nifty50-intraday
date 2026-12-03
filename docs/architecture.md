# Architecture: equity intraday paper desk

```mermaid
flowchart LR
  I["INDmoney WebSocket<br/>live quotes"] --> CO["Collector (paperdesk collect)<br/>quotes · 1m candles · marks every second"]
  CO --> DB
  K["Kite connector<br/>cross-check only"] -->|reply| H["Capture hook"]
  H -->|kite_quotes| DB
  H --> DB[("SQLite desk.db<br/>quotes · 15m candles · positions · decisions · lessons · watchlists")]
  DB --> WL["09:30 watchlist<br/>relative volume · ATR · opening range"]
  subgraph CYCLE["Claude Code session: a cycle every 10 min, 09:15-15:30"]
    M["mark: stop · target · square-off 15:15"] --> R["review closed trades<br/>(entries blocked until done)"]
    R --> C["Claude analyst<br/>one setup: orb15, or no trade"]
    C --> V["Schema check"] --> E["Risk engine<br/>listed names only · 11:30 cutoff · 3 a day<br/>limits · sizing · reward:risk after charges"]
    E --> F["Paper fill<br/>bid/ask · slippage · charges"]
  end
  WL --> C
  DB <--> CYCLE
  R -->|lesson| J["lessons table + journal/playbook.md"]
  J -->|read before deciding| C
  DB -->|read only| W["Dashboard 127.0.0.1:8600"]
  Y["Yahoo feed<br/>display and alerts only"] --> W
  U(("You")) --> W
  U -->|halt| DB
```

Prices come from the INDmoney collector, which runs without a Claude session. Kite quotes go to their own table and
only feed `paperdesk xcheck`. Every entry is a ticket the user approves or declines; the engine re-checks every rule
at the price when it is approved. A token manager is the only code that creates INDmoney tokens.

Rules for the selection method: `docs/stock-selection.md`. Risk limits: `config.toml`.
No component can place a real order: the package has no broker client, and the project denies the Kite order and GTT tools.

## Real money: not built, not approved
Every order would be placed by you in Zerodha, with its stop, after you accept a proposal. Before that, the paper record
has to justify it (proposed gate in the dashboard's Gates tab). The 09:30-10:00 IST window is the one you can attend.
