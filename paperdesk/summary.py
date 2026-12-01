"""A plain-text status printed in the user's own terminal. Costs no model usage."""
from .web import snapshot


def text(desk, feed) -> str:
    s = snapshot(desk)
    nifty = feed.live().get("price")
    out = [f"{s['time'][11:19]}  NIFTY {nifty or '-'}  Day P&L {s['day_pnl']:+,.0f} (booked {s['realised']:+,.0f}, "
           f"open {s['unrealised']:+,.0f})  watcher {'on' if (s['watcher_age_seconds'] or 999) < 60 else 'OFF'}"]
    for p in s["positions"]:
        t = p["trade"]
        age = "never" if p["age_seconds"] is None else f"{p['age_seconds'] // 60}m old"
        line = (f"  #{p['id']} {' '.join(p['symbols']):<36} {t['product']}, {t['side']:<18} qty {p['qty']:<4} "
                f"Kite P&L {p['open_pnl'] if p['open_pnl'] is not None else 0:+8,.0f} ({age})")
        if p["structure"] == "EQ":
            price = feed.live(p["underlying"]).get("price")
            if price:
                sign = 1 if t["side"] == "Long" else -1
                estimate = sign * (price - p["entry"]) * p["qty"] - 2 * p["entry_costs"]  # exit charges ~ entry charges
                line += f"  live est {estimate:+,.0f} at {price} (stop {p['stop']:g}, target {p['target']:g})"
        out.append(line)
    if not s["positions"]:
        out.append("  No open trades.")
    return "\n".join(out)
