# Go-live checklist

Go-live checklist** `docs/go-live.md` (below) | User signs off |

If step 1 shows less than 2 years of history, stop after step 2 and decide the data source (Kite Connect or
another history source) before building steps 3-4.

Go-live checklist (all must hold before any real order):
- Backtest gate from `docs/stock-selection.md`: >= 500 trades over 2+ years, positive expectancy after costs and
  realistic slippage, rules identical to live (step 8).
- Paper: >= 10 sessions on the new setup with the approval flow; zero missed square-offs, zero unpriced exits,
  feed uptime logged; paper results inside the backtest's range.
- Start size: fixed small capital and per-trade risk chosen by the user; a daily loss stop that halts proposals.
- Every order placed by the user in Kite, with the protective stop placed at entry.
- Zerodha specifics in finding 8 verified.
