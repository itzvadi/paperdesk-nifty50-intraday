# Architecture

```mermaid
flowchart LR
  K["Kite connector<br/>market data only"] -->|reply| H["Capture hook"]
  H --> DB[("SQLite desk.db<br/>quotes · candles · positions · decisions · lessons")]
  subgraph CYCLE["Claude Code session: one cycle every 10 min"]
    M["mark: stop · target · square-off"] --> R["review closed trades<br/>(entries blocked until done)"]
    R --> C["Claude analyst<br/>JSON proposal or no trade"]
    C --> V["Schema check"] --> E["Risk engine<br/>limits · sizing · refuse"]
    E --> F["Paper fill<br/>bid/ask · slippage · charges"]
  end
  DB <--> CYCLE
  R -->|lesson| J["journal/lessons.md + playbook"]
  J -->|read before deciding| C
  DB -->|read only| W["Dashboard 127.0.0.1:8600"]
  U(("You")) --> W
  U -->|halt| DB
```

No component can place a real order: the package has no broker client, and the project denies the Kite order and GTT tools.

## Production (planned, not built)

```mermaid
flowchart LR
  WS["Kite Connect WebSocket"] --> FS["Feed service<br/>heartbeat"] --> L[("Ledger + audit log")]
  FS --> SM["Stop monitor<br/>deterministic"]
  L --> C["Claude analyst<br/>proposals only"] --> R["Risk engine"] --> A{"You approve<br/>every order"}
  A --> X["Execution<br/>PaperBroker or KiteBroker"] --> Z["Zerodha<br/>static IP"]
  Z --> RC["Reconciliation<br/>mismatch halts"] --> L
  K["Kill switch"] --> X
  SM --> O["Grafana LGTM alerts"]
```

Needs, before any live use: a paper record that justifies it, a registered static IP
([Zerodha](https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/static-ip)),
and confirmation of the NSE 20 Nov 2026 static IP restriction (press reports only so far).
