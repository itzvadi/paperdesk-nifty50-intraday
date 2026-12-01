"""Read-only dashboard on 127.0.0.1. It shows the desk; it cannot trade, halt or change anything."""
import json
import re
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import technicals
from .engine import MIN_SAMPLE
from .feed import IST, Feed

PAGE = Path(__file__).with_name("dashboard.html")
NIFTY_TOKEN = 256265
LOCAL_HOSTS = ("127.0.0.1", "localhost")
ESTIMATE_MAX_AGE = 180  # seconds; an older Yahoo price is not shown


FNO_WORDS = re.compile(r"F&O|\bfutures?\b|\boption|\bspread|premium|system.test|\bstrike|\bexpiry", re.IGNORECASE)


def without_fno(text: str) -> str:
    """Drop the sentences of an older note that talk about F&O. The stored note is not changed."""
    return " ".join(x for x in re.split(r"(?<=[.;])\s+", text) if not FNO_WORDS.search(x))


def _age(now: datetime, ts: str) -> int:
    return int((now - datetime.fromisoformat(ts)).total_seconds())


def describe(structure: str, underlying: str, horizon: str, legs: list[dict]) -> dict:
    """Plain words for what kind of trade this is."""
    first = legs[0]
    if structure == "EQ":
        product, side = "Equity intraday", "Long" if first["sign"] > 0 else "Short"
    elif structure == "FUT":
        product, side = "Futures", "Long" if first["sign"] > 0 else "Short"
    elif structure == "OPTION":
        product, side = "Options", "Long call" if first["kind"] == "CE" else "Long put"
    else:
        lower_bought = first["strike"] < legs[1]["strike"]
        kind = "call" if first["kind"] == "CE" else "put"
        product, side = "Option spread", f"{'Bull' if lower_bought else 'Bear'} {kind} spread"
    return {"product": product, "side": side, "horizon": horizon.capitalize(), "name": underlying}


def touch(q: dict, sign: int) -> float:
    """The price a position would exit against: bid for a long, ask for a short; the last trade if that side is empty."""
    price = q["bid"] if sign > 0 else q["ask"]
    return price if price > 0 else q["last"]


def reward_risk(desk, p, legs: list[dict]) -> dict:
    """Stop and target as prices (a spread: net premium) and what each would pay after charges."""
    spread, qty = p["structure"] == "SPREAD", p["qty"]
    levels = {"stop_price": round(p["entry"] + p["stop"], 2) if spread else p["stop"],
              "target_price": round(p["entry"] + p["target"], 2) if spread else p["target"]}
    if spread:  # stop and target are profit or loss per unit; charges estimated at the last prices
        if not all("exit" in x for x in legs):
            return {**levels, "plan_rr": None}
        charges = p["entry_costs"] + desk._costs(legs, qty, "exit")
        win, loss = p["target"] * qty - charges, p["stop"] * qty - charges
    else:
        leg, slip = legs[0], desk._slip(legs[0]["kind"])
        stop_fill = p["stop"] * (1 - leg["sign"] * slip)
        win, loss = (desk._net_if_closed(p, [{**leg, "exit": price}]) for price in (p["target"], stop_fill))
    return {**levels, "plan_rr": round(win / -loss, 2) if loss < 0 else None}


def book(desk, quotes: dict, since: str, hidden: set = frozenset()) -> tuple[list, float, list]:
    """Zerodha-style view: one row per contract (open now or closed today), the charges on them, and every fill."""
    rows, fills, charges = [], [], 0.0
    for p in desk.db.execute("SELECT * FROM positions ORDER BY status DESC, id"):
        if p["id"] in hidden:
            continue
        legs = json.loads(p["legs"])
        is_open = p["status"] == "open"
        product = "NRML" if p["horizon"] == "positional" else "MIS"
        today = is_open or p["closed_at"][:10] == since
        for x in legs:
            name, qty, sign = x["symbol"].split(":")[1], p["qty"], x["sign"]
            buy, sell = ("BUY", "SELL") if sign > 0 else ("SELL", "BUY")
            fills.append({"ts": p["opened_at"], "side": buy, "instrument": name, "product": product, "qty": qty,
                          "price": x["entry"], "trade": p["id"]})
            exit_price = x.get("exit") if not is_open else None
            if not is_open:
                exit_price = exit_price if exit_price is not None else p["exit"]  # single leg closed before legs kept exits
                fills.append({"ts": p["closed_at"], "side": sell, "instrument": name, "product": product, "qty": qty,
                              "price": exit_price, "trade": p["id"]})
            if not today:
                continue
            q = quotes.get(x["symbol"])
            if is_open and q:
                slip = desk._slip(x["kind"])
                mark = round(touch(q, sign) * (1 - sign * slip), 2)
            else:
                mark = exit_price
            rows.append({"trade": p["id"], "product": product, "instrument": name, "open": is_open,
                         "qty": sign * qty if is_open else 0, "avg": x["entry"], "ltp": q["last"] if q else None,
                         "exit": mark, "pnl": 0.0 if mark is None else round(sign * (mark - x["entry"]) * qty, 2),
                         "setup": p["setup"]})
        if today:
            if not is_open:
                charges += p["costs"]
            elif all(quotes.get(x["symbol"]) for x in legs):
                for x in legs:
                    q, slip = quotes[x["symbol"]], desk._slip(x["kind"])
                    x["exit"] = round(touch(q, x["sign"]) * (1 - x["sign"] * slip), 2)
                charges += p["entry_costs"] + desk._costs(legs, p["qty"], "exit")
    return rows, round(charges, 2), sorted(fills, key=lambda f: f["ts"], reverse=True)  # newest first, legs in order


def estimates(desk, feed: Feed) -> dict:
    """What open equity trades look like on Yahoo's price. Display only: nothing is stored, filled or stopped on it.

    Yahoo has no bid/ask, so this is the last trade price less slippage and charges. F&O has no free feed.
    """
    now, out = desk.now(), {}
    for p in desk._open_rows():
        if p["structure"] != "EQ":
            continue
        legs = json.loads(p["legs"])
        live = feed.live(p["underlying"])
        price, stamp = live.get("price"), live.get("price_time")
        if live.get("error") or not price or not stamp:
            continue
        at = datetime.fromtimestamp(stamp, IST)
        kite = desk.db.execute("SELECT data FROM quotes WHERE symbol=?", (legs[0]["symbol"],)).fetchone()
        if (now - at).total_seconds() > ESTIMATE_MAX_AGE or (kite and datetime.fromisoformat(json.loads(kite["data"])["ts"]) >= at):
            continue
        leg, slip = legs[0], desk._slip("EQ")
        leg["exit"] = round(price * (1 - slip if leg["sign"] > 0 else 1 + slip), 2)
        out[p["id"]] = {"price": price, "exit": leg["exit"], "gross": round(desk._gross(legs, p["qty"]), 2),
                        "net": desk._net_if_closed(p, legs), "time": at.isoformat(timespec="seconds")}
    return {"estimates": out}


def snapshot(desk) -> dict:
    now = desk.now()
    quotes = {r["symbol"]: json.loads(r["data"]) for r in desk.db.execute("SELECT * FROM quotes")}
    # With F&O out of scope its old paper trades stay in the database (and in the loss limits) but are not shown.
    fno = desk.cfg["scope"]["fno"]
    old = [] if fno else desk.db.execute("SELECT id, status, net FROM positions WHERE structure<>'EQ'").fetchall()
    hidden = {r["id"] for r in old}
    positions = []
    for p in (p for p in desk._open_rows() if p["id"] not in hidden):
        legs = json.loads(p["legs"])
        row = {k: p[k] for k in ("id", "structure", "underlying", "setup", "horizon", "qty", "entry", "stop", "target",
                                 "risk", "expiry", "rationale", "invalidation", "opened_at", "entry_costs")}
        if p["structure"] == "EQ":
            row["expiry"] = None
        row["trade"] = describe(p["structure"], p["underlying"], p["horizon"], legs)
        row["symbols"] = [f"{'+' if x['sign'] > 0 else '-'}{x['symbol'].split(':')[1]}" for x in legs]
        known = [quotes.get(x["symbol"]) for x in legs]
        if all(known):
            for leg, q in zip(legs, known):
                # same exit formula as the engine, on the last price seen even if it is old
                slip = desk._slip(leg["kind"])
                leg["exit"] = round(touch(q, leg["sign"]) * (1 - leg["sign"] * slip), 2)
            for leg, q in zip(legs, known):
                leg["seen"] = touch(q, leg["sign"])
            row["last"] = desk._value(legs, "seen")
            row["open_pnl"] = desk._net_if_closed(p, legs)
            row["age_seconds"] = max(_age(now, q["ts"]) for q in known)
        else:
            row["last"] = row["open_pnl"] = row["age_seconds"] = None
        row.update(reward_risk(desk, p, legs))
        row["now_r"] = None if row["open_pnl"] is None else round(row["open_pnl"] / p["risk"], 2)
        positions.append(row)

    closed = [dict(r) for r in desk.db.execute(
        "SELECT p.id, p.structure, p.underlying, p.horizon, p.setup, p.qty, p.entry, p.exit, p.costs, p.net, p.risk, p.exit_reason,"
        " p.opened_at, p.closed_at, p.legs, p.stop, p.target, p.rationale, r.outcome, r.lesson FROM positions p LEFT JOIN reviews r"
        " ON r.position_id=p.id WHERE p.status='closed' ORDER BY p.closed_at, p.id") if r["id"] not in hidden]
    equity, total = [], 0.0
    for c in closed:
        legs = json.loads(c.pop("legs"))
        c["symbols"] = [x["symbol"].split(":")[1] for x in legs]
        c["gross"] = round(c["net"] + c["costs"], 2)
        c["minutes"] = round((datetime.fromisoformat(c["closed_at"]) - datetime.fromisoformat(c["opened_at"])).total_seconds() / 60)
        c["trade"] = describe(c["structure"], c["underlying"], c["horizon"], legs)
        total = round(total + c["net"], 2)
        equity.append({"ts": c["closed_at"], "net": total})

    rows = desk.db.execute("SELECT * FROM decisions ORDER BY ts DESC, rowid DESC LIMIT 5000").fetchall()
    decisions, nifty = [], []
    for r in rows:
        payload, results = json.loads(r["payload"]), json.loads(r["results"])
        spot = json.loads(r["quotes"]).get("NSE:NIFTY 50")
        decisions.append({"cycle_id": r["cycle_id"], "ts": r["ts"], "market_view": payload["market_view"],
                          "fno": payload.get("fno", ""), "equity": payload.get("equity", ""),
                          "actions": [{**d, "result": res} for d, res in zip(payload["decisions"], results)
                                      if fno or d.get("structure") == "EQ"
                                      or (d["action"] == "close" and d.get("position_id") not in hidden)]})
        if not fno:
            d = decisions[-1]
            d.update(fno="", market_view=without_fno(d["market_view"]), equity=without_fno(d["equity"]))
        if spot:
            nifty.append({"ts": r["ts"], "price": spot["last"]})

    bars = desk.db.execute(
        "SELECT ts, open, high, low, close FROM candles WHERE token=? AND interval='5minute' AND substr(ts,1,10)="
        "(SELECT MAX(substr(ts,1,10)) FROM candles WHERE token=? AND interval='5minute') ORDER BY ts",
        (NIFTY_TOKEN, NIFTY_TOKEN)).fetchall()
    levels = json.loads(rows[0]["payload"]).get("levels", []) if rows else []
    if not fno:
        levels = [x for x in levels if not FNO_WORDS.search(x["label"])]
    spot = quotes.get("NSE:NIFTY 50")
    prev = desk.db.execute("SELECT close FROM candles WHERE token=? AND interval='day' AND substr(ts,1,10)<? "
                           "ORDER BY ts DESC LIMIT 1", (NIFTY_TOKEN, now.date().isoformat())).fetchone()
    change = round((spot["last"] / prev["close"] - 1) * 100, 2) if spot and prev else None

    days: dict[str, dict] = {}

    def day_row(ts):
        return days.setdefault(ts[:10], {"date": ts[:10], "cycles": 0, "entries": 0, "rejected": 0, "closed": 0,
                                         "wins": 0, "net": 0.0, "costs": 0.0})

    for d in decisions:
        row = day_row(d["ts"])
        row["cycles"] += 1
        row["rejected"] += sum(a["result"].get("status") == "rejected" for a in d["actions"])
    for p in desk.db.execute("SELECT id, opened_at, closed_at, status, net, costs FROM positions"):
        if p["id"] in hidden:
            continue
        day_row(p["opened_at"])["entries"] += 1
        if p["status"] == "closed":
            row = day_row(p["closed_at"])
            row["closed"] += 1
            row["wins"] += p["net"] > 0
            row["net"] = round(row["net"] + p["net"], 2)
            row["costs"] = round(row["costs"] + p["costs"], 2)

    beat = desk.dir / "watcher.json"
    watcher_age = _age(now, json.loads(beat.read_text())["ts"]) if beat.exists() else None

    halt = desk.dir / "HALT"
    report = desk.report()
    # Display figures use the last price seen. The engine's limit checks are stricter: no fresh quote counts as full risk.
    today = now.date()
    monday = (today - timedelta(days=today.weekday())).isoformat()
    unrealised = round(sum(p["open_pnl"] or 0 for p in positions), 2)
    booked = desk._realised(today.isoformat())  # everything, F&O included: this is what the loss limits count
    gate_day, gate_week = booked + unrealised, desk._realised(monday) + unrealised
    realised = round(sum(c["net"] for c in closed if c["closed_at"] >= today.isoformat()), 2)
    day, week = realised + unrealised, sum(c["net"] for c in closed if c["closed_at"] >= monday) + unrealised
    market = {name: {"last": q["last"], "age_seconds": _age(now, q["ts"])}
              for name, q in quotes.items() if name.startswith("NSE:")}
    r, cap = desk.cfg["risk"], desk.cfg["account"]["capital"]
    pct = lambda key: round(cap * r[key] / 100)  # noqa: E731
    entries = desk.db.execute("SELECT COUNT(*) FROM positions WHERE opened_at>=?", (now.date().isoformat(),)).fetchone()[0]
    limits = [{"name": n, "used": u, "limit": m, "unit": unit} for n, u, m, unit in (
        ("Open risk", round(sum(p["risk"] for p in positions)), pct("max_open_risk_pct"), "rs"),
        ("Capital used", round(desk.db.execute("SELECT COALESCE(SUM(capital_used),0) FROM positions WHERE status='open'").fetchone()[0]),
         pct("max_capital_used_pct"), "rs"),
        ("Daily loss", round(max(0, -day)), pct("daily_loss_limit_pct") - round(max(0, day - gate_day)), "rs"),
        ("Weekly loss", round(max(0, -week)), pct("weekly_loss_limit_pct") - round(max(0, week - gate_week)), "rs"),
        ("Open positions", len(positions), r["max_positions"], ""),
        ("Entries today", entries, r["max_entries_per_day"], ""))]
    book_rows, book_charges, fills = book(desk, quotes, today.isoformat(), hidden)
    rules = {**{k: r[k] for k in ("min_reward_risk", "risk_per_trade_pct")},
             **{k: desk.cfg["market"][k] for k in ("no_entry_after", "square_off")}}
    return {"watchlist": desk.watchlist(), "rules": rules, "book": book_rows, "book_charges": book_charges, "fills": fills, "limits": limits, "lessons": [x for x in desk.lessons(500) if x["position_id"] not in hidden], "fno": fno, "watcher_age_seconds": watcher_age, "candles": [dict(b) for b in bars], "levels": levels, "nifty_change_pct": change,
            "universe": ["NIFTY", "BANKNIFTY", *desk.cfg["universe"]["equities"]], "min_sample": MIN_SAMPLE, "days": [days[k] for k in sorted(days, reverse=True)],
            "time": now.isoformat(timespec="seconds"), "capital": desk.cfg["account"]["capital"],
            "halted": halt.read_text() if halt.exists() else None, "day_pnl": round(day, 2), "week_pnl": round(week, 2), "realised": realised, "unrealised": unrealised,
            "market": market, "positions": positions, "closed": closed[::-1], "equity": equity, "report": report,
            "decisions": decisions, "nifty": nifty[::-1],
            "last_cycle_age_seconds": _age(now, rows[0]["ts"]) if rows else None}


def make_server(open_desk, port: int = 8600, feed: Feed | None = None) -> ThreadingHTTPServer:
    feed = feed or Feed()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body: bytes, kind="text/plain"):
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if (self.headers.get("Host") or "").split(":")[0] not in LOCAL_HOSTS:
                return self._send(403, b"forbidden host")  # blocks DNS rebinding
            url = urlsplit(self.path)
            if url.path == "/live":
                stock = parse_qs(url.query).get("symbol", [None])[0]
                if stock and stock not in open_desk().cfg["universe"]["equities"]:
                    return self._send(400, b"unknown symbol")
                return self._send(200, json.dumps(feed.live(stock)).encode(), "application/json")
            if url.path == "/estimate":
                return self._send(200, json.dumps(estimates(open_desk(), feed)).encode(), "application/json")
            if url.path == "/technicals":
                symbol = parse_qs(url.query).get("symbol", [""])[0]
                if symbol not in ("NIFTY", "BANKNIFTY", *open_desk().cfg["universe"]["equities"]):
                    return self._send(400, b"unknown symbol")
                five, days = feed.technical_bars(symbol)
                body = {**technicals.summary(five["candles"], days["candles"]), "symbol": symbol,
                        "error": five["error"] or days["error"], "source": five["source"]}
                return self._send(200, json.dumps(body).encode(), "application/json")
            if url.path == "/history":
                day = parse_qs(url.query).get("day", [None])[0]
                return self._send(200, json.dumps(feed.history(day)).encode(), "application/json")
            if self.path == "/":
                return self._send(200, PAGE.read_bytes(), "text/html")
            if self.path == "/api":
                try:
                    return self._send(200, json.dumps(snapshot(open_desk())).encode(), "application/json")
                except Exception as e:  # noqa: BLE001 - show the failure, never an empty desk
                    return self._send(500, f"{type(e).__name__}: {e}".encode())
            return self._send(404, b"not found")

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
