# Architecture: equity intraday paper desk

```mermaid
flowchart LR
  K["Kite connector<br/>market data only"] -->|reply| H["Capture hook"]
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

Rules for the selection method: `docs/stock-selection.md`. Risk limits: `config.toml`.
No component can place a real order: the package has no broker client, and the project denies the Kite order and GTT tools.

## Real money: not built, not approved
Every order would be placed by you in Zerodha, with its stop, after you accept a proposal. Before that, the paper record
has to justify it (proposed gate in the dashboard's Gates tab). The 09:30-10:00 IST window is the one you can attend.
