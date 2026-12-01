"""The deterministic desk: risk rules, simulated fills, ledger. It has no path to a broker."""
import json
import math
import re
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from . import watchlist as selection
from .costs import STT_EXERCISE, leg_cost
from .market import candles, parse, stale
from .models import Batch, Close

IST = timezone(timedelta(hours=5, minutes=30))
SPOT = {"NIFTY": "NSE:NIFTY 50", "BANKNIFTY": "NSE:NIFTY BANK"}
MIN_SAMPLE = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS instruments(symbol TEXT PRIMARY KEY, underlying TEXT, kind TEXT, strike REAL,
  expiry TEXT, lot INTEGER);
CREATE TABLE IF NOT EXISTS quotes(symbol TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS candles(token INTEGER, interval TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL,
  volume REAL, PRIMARY KEY(token, interval, ts));
CREATE TABLE IF NOT EXISTS decisions(cycle_id TEXT PRIMARY KEY, ts TEXT, payload TEXT, quotes TEXT, results TEXT);
CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY, status TEXT, structure TEXT, underlying TEXT,
  setup TEXT, horizon TEXT, qty INTEGER, legs TEXT, entry REAL, stop REAL, target REAL, risk REAL,
  capital_used REAL, expiry TEXT, entry_costs REAL, rationale TEXT, invalidation TEXT, opened_at TEXT,
  closed_at TEXT, exit REAL, costs REAL, net REAL, exit_reason TEXT);
CREATE TABLE IF NOT EXISTS reviews(position_id INTEGER PRIMARY KEY, ts TEXT, setup TEXT, net REAL,
  outcome TEXT, lesson TEXT);
CREATE TABLE IF NOT EXISTS lessons(id INTEGER PRIMARY KEY, ts TEXT, position_id INTEGER, setup TEXT,
  stage TEXT, lesson TEXT);
CREATE TABLE IF NOT EXISTS watchlists(day TEXT PRIMARY KEY, built_at TEXT, builds INTEGER, data TEXT);
"""


class Reject(Exception):
    pass


def _t(hhmm: str) -> time:
    return time.fromisoformat(hhmm)


class Desk:
    def __init__(self, data_dir, cfg: dict, now=None):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cfg = cfg
        self.now = now or (lambda: datetime.now(IST))
        self.db = sqlite3.connect(self.dir / "desk.db", timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "volume" not in [c["name"] for c in self.db.execute("PRAGMA table_info(candles)")]:
            self.db.execute("ALTER TABLE candles ADD COLUMN volume REAL")
            self.db.commit()

    # ------------------------------------------------------------ data

    def ingest(self, payload, request: dict | None = None) -> dict:
        quotes, instruments = parse(payload)
        bars = candles(payload, request)
        with self.db:
            for k, q in quotes.items():
                self.db.execute("INSERT OR REPLACE INTO quotes VALUES(?,?)", (k, json.dumps(q)))
            for i in instruments:
                self.db.execute("INSERT OR REPLACE INTO instruments VALUES(?,?,?,?,?,?)",
                                (f"{i['exchange']}:{i['tradingsymbol']}", i.get("name"), i.get("instrument_type"),
                                 i.get("strike") or 0, i["expiry_date"], i["lot_size"]))
            self.db.executemany("INSERT OR REPLACE INTO candles(token,interval,ts,open,high,low,close,volume) VALUES(?,?,?,?,?,?,?,?)", bars)
        return {"quotes": len(quotes), "instruments": len(instruments), "candles": len(bars)}

    def _instrument(self, symbol):
        i = self.db.execute("SELECT * FROM instruments WHERE symbol=?", (symbol,)).fetchone()
        if not i:
            raise Reject(f"unknown instrument {symbol}: fetch it with an instrument search or option chain first")
        if i["underlying"] not in self.cfg["universe"]["underlyings"]:
            raise Reject(f"{i['underlying']} is not in the allowed underlyings")
        return i

    def _quote(self, symbol) -> dict:
        r = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (symbol,)).fetchone()
        if not r:
            raise Reject(f"no quote for {symbol} (use mode=quote)")
        q = json.loads(r["data"])
        if stale(q, self.now(), self.cfg["market"]["max_quote_age_seconds"]):
            raise Reject(f"stale quote for {symbol} (as of {q['ts']})")
        return q

    def _market_open(self, until: str) -> bool:
        n = self.now()
        return n.weekday() < 5 and _t(self.cfg["market"]["open"]) <= n.time() <= _t(until)

    # ------------------------------------------------------------ fills

    def _slip(self, kind) -> float:
        key = {"FUT": "slippage_pct_futures", "EQ": "slippage_pct_equity"}.get(kind, "slippage_pct_options")
        return self.cfg["fills"][key] / 100

    def _fill(self, symbol, side, kind) -> float:
        q = self._quote(symbol)
        px = q["ask"] if side == "BUY" else q["bid"]
        if px <= 0:
            raise Reject(f"illiquid: no {'offer' if side == 'BUY' else 'bid'} for {symbol}")
        slip = self._slip(kind)
        return round(px * (1 + slip if side == "BUY" else 1 - slip), 2)

    def _check_liquid(self, symbol):
        q = self._quote(symbol)
        if q["bid"] <= 0 or q["ask"] <= 0:
            raise Reject(f"illiquid: one-sided book for {symbol}")
        wide = (q["ask"] - q["bid"]) / ((q["ask"] + q["bid"]) / 2) * 100
        if wide > self.cfg["market"]["max_bid_ask_spread_pct"]:
            raise Reject(f"illiquid: {symbol} bid/ask spread {wide:.1f}%")

    @staticmethod
    def _segment(kind):
        return kind if kind in ("FUT", "EQ") else "OPT"

    def _costs(self, legs, qty, key) -> float:
        total = 0.0
        for leg in legs:
            side = "BUY" if (leg["sign"] > 0) == (key == "entry") else "SELL"
            total += leg_cost(self._segment(leg["kind"]), side, qty, leg[key])
        return round(total, 2)

    # ------------------------------------------------------------ portfolio

    def _open_rows(self):
        return self.db.execute("SELECT * FROM positions WHERE status='open' ORDER BY id").fetchall()

    def _exit_legs(self, p) -> list[dict]:
        """Legs with the price each would exit at now. Raises Reject if any quote is unusable."""
        legs = json.loads(p["legs"])
        for leg in legs:
            leg["exit"] = self._fill(leg["symbol"], "SELL" if leg["sign"] > 0 else "BUY", leg["kind"])
        return legs

    @staticmethod
    def _value(legs, key) -> float:
        """Spread: net premium. Single leg: that instrument's price."""
        if len(legs) == 1:
            return legs[0][key]
        return round(sum(x["sign"] * x[key] for x in legs), 2)

    @staticmethod
    def _gross(legs, qty) -> float:
        return sum(x["sign"] * (x["exit"] - x["entry"]) for x in legs) * qty

    def _net_if_closed(self, p, legs) -> float:
        """Open P&L after entry charges and the estimated charges to exit now."""
        return round(self._gross(legs, p["qty"]) - p["entry_costs"] - self._costs(legs, p["qty"], "exit"), 2)

    def _realised(self, since: str) -> float:
        return self.db.execute("SELECT COALESCE(SUM(net),0) FROM positions WHERE status='closed' AND closed_at>=?",
                               (since,)).fetchone()[0]

    def _pnl(self) -> tuple[float, float]:
        today = self.now().date()
        monday = (today - timedelta(days=today.weekday())).isoformat()
        unreal = 0.0
        for p in self._open_rows():
            try:
                unreal += self._net_if_closed(p, self._exit_legs(p))
            except Reject:
                unreal -= p["risk"]  # cannot value it: assume the worst planned loss
        return self._realised(today.isoformat()) + unreal, self._realised(monday) + unreal

    def _unreviewed(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT id, setup, structure, entry, exit, net, risk, exit_reason, rationale, invalidation, opened_at, "
            "closed_at FROM positions WHERE status='closed' AND id NOT IN (SELECT position_id FROM reviews)")]

    # ------------------------------------------------------------ entries

    def _gate(self, symbols):
        """Rules that apply to every new position, before sizing."""
        r, m, cap = self.cfg["risk"], self.cfg["market"], self.cfg["account"]["capital"]
        halt = self.dir / "HALT"
        if halt.exists():
            raise Reject(f"halted: {halt.read_text()}")
        if not self._market_open(m["no_entry_after"]):
            raise Reject(f"market closed for new entries ({m['open']}-{m['no_entry_after']} IST, weekdays)")
        if self._unreviewed():
            raise Reject("review the closed trade(s) first and record the lesson")
        open_rows = self._open_rows()
        if len(open_rows) >= r["max_positions"]:
            raise Reject(f"max {r['max_positions']} open positions")
        today = self.db.execute("SELECT COUNT(*) FROM positions WHERE opened_at>=?",
                                (self.now().date().isoformat(),)).fetchone()[0]
        if today >= r["max_entries_per_day"]:
            raise Reject(f"max {r['max_entries_per_day']} entries per day")
        day, week = self._pnl()
        if day <= -cap * r["daily_loss_limit_pct"] / 100:
            raise Reject(f"daily loss limit reached ({day:.0f})")
        if week <= -cap * r["weekly_loss_limit_pct"] / 100:
            raise Reject(f"weekly loss limit reached ({week:.0f})")
        held = {leg["symbol"] for p in open_rows for leg in json.loads(p["legs"])}
        if held & set(symbols):
            raise Reject("already holding one of these instruments")

    def _expiry_ok(self, inst):
        days = (date.fromisoformat(inst["expiry"]) - self.now().date()).days
        if days < self.cfg["risk"]["min_days_to_expiry"]:
            raise Reject(f"{inst['symbol']} expires too soon ({inst['expiry']})")

    def _size(self, risk_per_unit, lot, capital_per_unit, extra_cap_per_unit=0.0):
        """Whole lots within the per-trade risk, open-risk, capital and premium limits."""
        r, cap = self.cfg["risk"], self.cfg["account"]["capital"]
        rows = self._open_rows()
        open_risk = sum(p["risk"] for p in rows)
        budget = min(cap * r["risk_per_trade_pct"] / 100, cap * r["max_open_risk_pct"] / 100 - open_risk)
        free = cap * r["max_capital_used_pct"] / 100 - sum(p["capital_used"] for p in rows)
        lots = [math.floor(budget / (risk_per_unit * lot)), math.floor(free / (capital_per_unit * lot))]
        if extra_cap_per_unit:
            lots.append(math.floor(cap * r["max_option_premium_pct"] / 100 / (extra_cap_per_unit * lot)))
        if min(lots) < 1:
            raise Reject(f"one lot is too big: risk {risk_per_unit * lot:.0f} vs budget {max(budget, 0):.0f}, "
                         f"capital {capital_per_unit * lot:.0f} vs free {max(free, 0):.0f}")
        return min(lots) * lot

    # ------------------------------------------------------------ stock selection

    def watchlist(self) -> dict | None:
        r = self.db.execute("SELECT * FROM watchlists WHERE day=?", (self.now().date().isoformat(),)).fetchone()
        return {**json.loads(r["data"]), "built_at": r["built_at"], "builds": r["builds"]} if r else None

    def _bars(self, token) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT ts, open, high, low, close, volume FROM candles WHERE token=? AND interval='15minute' ORDER BY ts", (token,))]

    def build_watchlist(self) -> dict:
        """Once after 09:30, one refresh after 10:30, otherwise frozen."""
        now, rules = self.now(), selection.RULES
        clock, have = now.strftime("%H:%M"), self.watchlist()
        if clock < rules["build_after"]:
            raise ValueError(f"the opening range is not complete before {rules['build_after']}")
        if have and (have["builds"] > 1 or clock < rules["refresh_after"] or have["built_at"][11:16] >= rules["refresh_after"]):
            raise ValueError(f"the watchlist is frozen (built {have['built_at'][11:16]}; one refresh after {rules['refresh_after']})")
        nifty, rows, missing = self._bars(256265), [], []
        for name in self.cfg["universe"]["equities"]:
            r = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (f"NSE:{name}",)).fetchone()
            q = json.loads(r["data"]) if r else None
            bars = self._bars(q["token"]) if q and q.get("token") else []
            if not bars:
                missing.append({"symbol": name, "token": q.get("token") if q else None})
                continue
            fresh = q if not stale(q, now, self.cfg["market"]["max_quote_age_seconds"]) else None
            rows.append(selection.assess(name, bars, nifty, fresh, now.date()))
        if not rows:
            raise ValueError("no 15-minute history stored; quote all stocks, then fetch their histories")
        data = {"list": selection.select(rows), "assessed": len(rows), "missing": missing,
                "rejected": sorted((r for r in rows if not r["passes"]), key=lambda r: -r["rvol"])}
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO watchlists VALUES(?,?,?,?)",
                            (now.date().isoformat(), now.isoformat(), (have["builds"] if have else 0) + 1, json.dumps(data)))
        return self.watchlist()

    def history_needed(self) -> list[dict]:
        """Name and instrument token of every universe stock, for fetching histories."""
        out = []
        for name in self.cfg["universe"]["equities"]:
            r = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (f"NSE:{name}",)).fetchone()
            token = json.loads(r["data"]).get("token") if r else None
            today = self.now().date().isoformat()
            have = token and any(b["ts"].startswith(today) for b in self._bars(token))
            if not have:
                out.append({"symbol": name, "token": token})
        return out

    def _selection_rules(self, d) -> None:
        only = self.cfg.get("selection", {"only_setup": "orb15"})["only_setup"]
        if d.setup != "orb15":
            if only:
                raise Reject(f"only the {only} setup is allowed until it has data (docs/stock-selection.md)")
            return
        rules, found = selection.RULES, self.watchlist()
        if not found:
            raise Reject("no watchlist today: build it after 09:30")
        if self.now().strftime("%H:%M") >= rules["no_entry_after"]:
            raise Reject(f"no orb15 entry after {rules['no_entry_after']}")
        today = self.db.execute("SELECT COUNT(*) FROM positions WHERE setup='orb15' AND opened_at>=?",
                                (self.now().date().isoformat(),)).fetchone()[0]
        if today >= rules["max_per_day"]:
            raise Reject(f"{rules['max_per_day']} orb15 entries already today")
        name = d.symbol.split(":")[-1]
        item = next((x for x in found["list"] if x["symbol"] == name), None)
        if not item:
            raise Reject(f"{name} is not on today's watchlist")
        if d.side != item["side"]:
            raise Reject(f"{name} is listed as {item['side']} only")
        q = self._quote(d.symbol)
        broken = q["ask"] > item["or_high"] if d.side == "BUY" else q["bid"] < item["or_low"]
        if not broken:
            raise Reject(f"opening range not broken: {item['or_low']}-{item['or_high']}")

    def _open(self, d) -> dict:
        if d.structure != "EQ" and not self.cfg["scope"]["fno"]:
            raise Reject("F&O is out of scope: equity intraday only")
        if d.structure == "EQ":
            self._selection_rules(d)
            plan = self._plan_equity(d)
        elif d.structure == "SPREAD":
            plan = self._plan_spread(d)
        else:
            plan = self._plan_single(d)
        cited = {int(m.group(1)) for m in (re.match(r"\s*L(\d+)\b", x) for x in d.lessons_applied) if m}
        missing = [x for x in self.required_lessons(d.setup) if x["id"] not in cited]
        if missing:
            raise Reject("read the lessons first and cite each in lessons_applied: "
                         + " | ".join(f"L{x['id']} {x['lesson']}" for x in missing))
        legs, qty = plan["legs"], plan["qty"]
        entry_costs = self._costs(legs, qty, "entry")
        with self.db:
            cur = self.db.execute(
                "INSERT INTO positions(status,structure,underlying,setup,horizon,qty,legs,entry,stop,target,risk,"
                "capital_used,expiry,entry_costs,rationale,invalidation,opened_at) "
                "VALUES('open',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d.structure, plan["underlying"], d.setup, d.horizon, qty, json.dumps(legs),
                 self._value(legs, "entry"), plan["stop"], plan["target"], round(plan["risk"], 2),
                 round(plan["capital_used"], 2), plan["expiry"], entry_costs, d.rationale, d.invalidation,
                 self.now().isoformat()))
        return {"status": "filled", "position_id": cur.lastrowid, "qty": qty, "entry": self._value(legs, "entry"),
                "risk": round(plan["risk"], 2), "reasons": []}

    def _traded_value_cr(self, q) -> float:
        return q.get("volume", 0) * q.get("vwap", 0) / 1e7

    def _plan_equity(self, d) -> dict:
        ex, _, name = d.symbol.partition(":")
        if ex != "NSE" or name not in self.cfg["universe"]["equities"]:
            raise Reject(f"{d.symbol} is not in the allowed equity list")
        self._gate([d.symbol])
        rules, q = self.cfg["equity"], self._quote(d.symbol)
        value = self._traded_value_cr(q)
        if value < rules["min_traded_value_cr"]:
            raise Reject(f"traded value {value:.0f} cr today is below {rules['min_traded_value_cr']} cr")
        if q["bid"] <= 0 or q["ask"] <= 0 or (q["ask"] - q["bid"]) / q["ask"] * 100 > rules["max_spread_pct"]:
            raise Reject(f"illiquid: {d.symbol} book is one-sided or too wide")
        sign = 1 if d.side == "BUY" else -1
        exit_side = "SELL" if sign > 0 else "BUY"
        entry, now_exit = self._fill(d.symbol, d.side, "EQ"), self._fill(d.symbol, exit_side, "EQ")
        if sign * (now_exit - d.stop) <= 0:
            raise Reject(f"stop {d.stop} is on the wrong side of the current price {now_exit}")
        loss = sign * (entry - d.stop * (1 - sign * self._slip("EQ")))
        reward = sign * (d.target - entry)
        cap = self.cfg["account"]["capital"]
        max_qty = max(1, math.floor(cap * rules["max_notional_pct"] / 100 / entry))
        cost_unit = (leg_cost("EQ", d.side, max_qty, entry) + leg_cost("EQ", exit_side, max_qty, d.stop)) / max_qty
        if cost_unit > rules["max_cost_r"] * loss:
            raise Reject(f"charges {cost_unit:.2f} a share are too large against a stop of {loss:.2f}")
        if reward - cost_unit < self.cfg["risk"]["min_reward_risk"] * (loss + cost_unit):
            raise Reject(f"reward:risk after charges is below {self.cfg['risk']['min_reward_risk']}")
        qty = min(self._size(loss + cost_unit, 1, entry), max_qty)
        return {"legs": [{"symbol": d.symbol, "sign": sign, "kind": "EQ", "strike": 0, "entry": entry}], "qty": qty,
                "stop": d.stop, "target": d.target, "risk": qty * (loss + cost_unit), "capital_used": qty * entry,
                "expiry": "9999-12-31", "underlying": name}

    def screen(self) -> dict:
        """Fresh, liquid names from the last bulk quote, strongest first. Numbers only, no advice."""
        rows = []
        for r in self.db.execute("SELECT * FROM quotes WHERE symbol LIKE 'NSE:%'"):
            name, q = r["symbol"][4:], json.loads(r["data"])
            if name not in self.cfg["universe"]["equities"] or stale(q, self.now(), self.cfg["market"]["max_quote_age_seconds"]):
                continue
            value = self._traded_value_cr(q)
            if value < self.cfg["equity"]["min_traded_value_cr"] or not q["prev_close"] or not q["vwap"]:
                continue
            span = q["high"] - q["low"]
            rows.append({"symbol": name, "last": q["last"], "change_pct": round((q["last"] / q["prev_close"] - 1) * 100, 2),
                         "vs_vwap_pct": round((q["last"] / q["vwap"] - 1) * 100, 2),
                         "range_pos": round((q["last"] - q["low"]) / span, 2) if span else None,
                         "day_low": q["low"], "day_high": q["high"], "value_cr": round(value)})
        return {"time": self.now().isoformat(timespec="seconds"), "rows": sorted(rows, key=lambda x: -x["change_pct"])}

    def _plan_single(self, d) -> dict:
        inst = self._instrument(d.symbol)
        kind = inst["kind"]
        if (d.structure == "FUT") != (kind == "FUT") or kind not in ("FUT", "CE", "PE"):
            raise Reject(f"{d.symbol} is not a {d.structure} instrument")
        side = d.side if d.structure == "FUT" else "BUY"
        sign = 1 if side == "BUY" else -1
        self._gate([d.symbol])
        self._expiry_ok(inst)
        self._check_liquid(d.symbol)
        entry = self._fill(d.symbol, side, kind)
        exit_side = "SELL" if sign > 0 else "BUY"
        now_exit = self._fill(d.symbol, exit_side, kind)
        if sign * (now_exit - d.stop) <= 0:
            raise Reject(f"stop {d.stop} is on the wrong side of the current price {now_exit}")
        slip = self.cfg["fills"]["slippage_pct_futures" if kind == "FUT" else "slippage_pct_options"] / 100
        loss = sign * (entry - d.stop * (1 - sign * slip))
        reward = sign * (d.target - entry)
        lot = inst["lot"]
        seg = self._segment(kind)
        cost_unit = (leg_cost(seg, side, lot, entry) + leg_cost(seg, exit_side, lot, d.stop)) / lot
        if reward - cost_unit < self.cfg["risk"]["min_reward_risk"] * (loss + cost_unit):
            raise Reject(f"reward:risk after charges is below {self.cfg['risk']['min_reward_risk']}")
        if kind == "FUT":
            margin = entry * self.cfg["risk"]["futures_margin_pct"] / 100
            qty = self._size(loss + cost_unit, lot, margin)
            used = qty * margin
        else:
            qty = self._size(loss + cost_unit, lot, entry, extra_cap_per_unit=entry)
            used = qty * entry
        return {"legs": [{"symbol": d.symbol, "sign": sign, "kind": kind, "strike": inst["strike"], "entry": entry}],
                "qty": qty, "stop": d.stop, "target": d.target, "risk": qty * (loss + cost_unit),
                "capital_used": used, "expiry": inst["expiry"], "underlying": inst["underlying"]}

    def _plan_spread(self, d) -> dict:
        long, short = self._instrument(d.buy), self._instrument(d.sell)
        if (long["underlying"], long["expiry"], long["kind"]) != (short["underlying"], short["expiry"], short["kind"]) \
                or long["kind"] not in ("CE", "PE") or long["strike"] == short["strike"] or long["lot"] != short["lot"]:
            raise Reject("spread legs need the same underlying, expiry and option type, with different strikes")
        self._gate([d.buy, d.sell])
        self._expiry_ok(long)
        self._check_liquid(d.buy)
        self._check_liquid(d.sell)
        legs = [{"symbol": d.buy, "sign": 1, "kind": long["kind"], "strike": long["strike"],
                 "entry": self._fill(d.buy, "BUY", long["kind"])},
                {"symbol": d.sell, "sign": -1, "kind": short["kind"], "strike": short["strike"],
                 "entry": self._fill(d.sell, "SELL", short["kind"])}]
        net, width = self._value(legs, "entry"), abs(long["strike"] - short["strike"])
        debit = net > 0
        max_loss, max_profit = (net, width - net) if debit else (width + net, -net)
        if max_loss <= 0 or max_profit <= 0:
            raise Reject(f"quotes imply an impossible spread (net {net}, width {width})")
        lot = long["lot"]
        cost_unit = 2 * sum(leg_cost("OPT", s, lot, x["entry"]) for s, x in zip(("BUY", "SELL"), legs)) / lot
        qty = self._size(max_loss + cost_unit, lot, max_loss)
        return {"legs": legs, "qty": qty, "stop": round(-max_loss * d.stop_loss_pct / 100, 2),
                "target": round(max_profit * d.take_profit_pct / 100, 2), "risk": qty * (max_loss + cost_unit),
                "capital_used": qty * max_loss, "expiry": long["expiry"], "underlying": long["underlying"]}

    # ------------------------------------------------------------ exits

    def _book(self, p, legs, reason, exercised=False) -> dict:
        qty = p["qty"]
        if exercised:
            exit_costs = sum(x["exit"] * qty * STT_EXERCISE for x in legs if x["sign"] > 0 and x["kind"] != "FUT")
        else:
            exit_costs = self._costs(legs, qty, "exit")
        costs = round(p["entry_costs"] + exit_costs, 2)
        net = round(self._gross(legs, qty) - costs, 2)
        exit_value = self._value(legs, "exit")
        with self.db:
            self.db.execute("UPDATE positions SET status='closed', closed_at=?, exit=?, costs=?, net=?, exit_reason=?, legs=? "
                            "WHERE id=? AND status='open'",
                            (self.now().isoformat(), exit_value, costs, net, reason, json.dumps(legs), p["id"]))
        return {"position_id": p["id"], "reason": reason, "exit": exit_value, "costs": costs, "net": net}

    def _trigger(self, p, legs) -> str | None:
        if len(legs) == 1:
            sign, px = legs[0]["sign"], legs[0]["exit"]
            if sign * (px - p["stop"]) <= 0:
                return "stop"  # filled at the current price, which may be worse than the stop
            if sign * (px - p["target"]) >= 0:
                legs[0]["exit"] = p["target"]  # do not credit a move beyond the target
                return "target"
        else:
            pnl = self._value(legs, "exit") - p["entry"]
            if pnl <= p["stop"]:
                return "stop"
            if pnl >= p["target"]:
                return "target"
        n, m = self.now(), self.cfg["market"]
        if n.time() >= _t(m["square_off"]):
            if p["expiry"] == n.date().isoformat():
                return "expiry"
            if p["horizon"] == "intraday":
                return "square_off"
        if p["horizon"] == "intraday" and p["opened_at"][:10] < n.date().isoformat():
            return "square_off_missed"  # machine was off at square-off time
        return None

    def _settle(self, p) -> dict | None:
        """Expired while the desk was off: cash-settle at intrinsic value of the current spot."""
        try:
            spot = self._quote(SPOT[p["underlying"]])["last"]
        except Reject:
            return None
        legs = json.loads(p["legs"])
        for x in legs:
            x["exit"] = spot if x["kind"] == "FUT" else max(0.0, (spot - x["strike"]) * (1 if x["kind"] == "CE" else -1))
        return self._book(p, legs, "expired_settled_late", exercised=True)

    def mark(self) -> list[dict]:
        """Apply stops, targets and time exits. Without a fresh quote nothing is filled."""
        out = []
        today = self.now().date().isoformat()
        for p in self._open_rows():
            if p["expiry"] < today:
                r = self._settle(p)
                if r:
                    out.append(r)
                continue
            if not self._market_open(self.cfg["market"]["close"]):
                continue
            try:
                legs = self._exit_legs(p)
            except Reject:
                continue
            reason = self._trigger(p, legs)
            if reason:
                out.append(self._book(p, legs, reason))
        return out

    def _close(self, d: Close) -> dict:
        p = self.db.execute("SELECT * FROM positions WHERE id=? AND status='open'", (d.position_id,)).fetchone()
        if not p:
            raise Reject(f"no open position {d.position_id}")
        if not self._market_open(self.cfg["market"]["close"]):
            raise Reject("market closed")
        return {"status": "closed", "reasons": [], **self._book(p, self._exit_legs(p), f"claude: {d.reason}")}

    # ------------------------------------------------------------ commands

    def submit(self, payload: dict) -> list[dict]:
        batch = Batch.model_validate(payload)
        symbols = [s for d in batch.decisions for s in
                   (getattr(d, "symbol", None), getattr(d, "buy", None), getattr(d, "sell", None)) if s]
        seen = {r["symbol"]: json.loads(r["data"]) for r in self.db.execute("SELECT * FROM quotes")
                if r["symbol"] in symbols or r["symbol"] in SPOT.values()}
        try:
            with self.db:
                self.db.execute("INSERT INTO decisions VALUES(?,?,?,?,'[]')",
                                (batch.cycle_id, self.now().isoformat(), json.dumps(payload), json.dumps(seen)))
        except sqlite3.IntegrityError as e:
            raise ValueError(f"cycle_id {batch.cycle_id!r} was already submitted") from e
        results = []
        for d in batch.decisions:
            try:
                results.append(self._close(d) if isinstance(d, Close) else self._open(d))
            except Reject as e:
                results.append({"status": "rejected", "reasons": [str(e)]})
        with self.db:
            self.db.execute("UPDATE decisions SET results=? WHERE cycle_id=?", (json.dumps(results), batch.cycle_id))
        return results

    def review(self, position_id: int, outcome: str, lesson: str) -> None:
        p = self.db.execute("SELECT * FROM positions WHERE id=? AND status='closed'", (position_id,)).fetchone()
        if not p:
            raise ValueError(f"no closed position {position_id}")
        if not outcome.strip() or not lesson.strip():
            raise ValueError("outcome and lesson are required")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?,?)",
                            (position_id, self.now().isoformat(), p["setup"], p["net"], outcome, lesson))
        self.add_lesson(position_id, lesson)

    def add_lesson(self, position_id: int, lesson: str) -> int:
        """A lesson from any trade, open or closed."""
        p = self.db.execute("SELECT setup, status FROM positions WHERE id=?", (position_id,)).fetchone()
        if not p:
            raise ValueError(f"no trade {position_id}")
        if not lesson.strip():
            raise ValueError("lesson text is required")
        with self.db:
            cur = self.db.execute("INSERT INTO lessons(ts, position_id, setup, stage, lesson) VALUES(?,?,?,?,?)",
                                  (self.now().isoformat(), position_id, p["setup"], p["status"], lesson.strip()))
        return cur.lastrowid

    def lessons(self, limit=30) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT l.*, r.outcome, p.net FROM lessons l JOIN positions p ON p.id=l.position_id "
            "LEFT JOIN reviews r ON r.position_id=l.position_id AND l.stage='closed' ORDER BY l.id DESC LIMIT ?", (limit,))]

    def required_lessons(self, setup: str) -> list[dict]:
        """What a new entry must cite: every lesson on this setup, plus the three most recent of any kind."""
        rows = self.db.execute("SELECT id, setup, lesson FROM lessons WHERE setup=? OR id IN "
                               "(SELECT id FROM lessons ORDER BY id DESC LIMIT 3) ORDER BY id", (setup,))
        return [dict(r) for r in rows]

    def halt(self, reason: str) -> None:
        (self.dir / "HALT").write_text(reason or "halted")

    def resume(self) -> None:
        (self.dir / "HALT").unlink(missing_ok=True)

    def state(self) -> dict:
        positions, needed = [], []
        for p in self._open_rows():
            row = {k: p[k] for k in ("id", "structure", "underlying", "setup", "horizon", "qty", "entry", "stop",
                                     "target", "risk", "expiry", "rationale", "invalidation", "opened_at")}
            row["symbols"] = [x["symbol"] for x in json.loads(p["legs"])]
            if p["structure"] == "EQ":
                row["expiry"] = None
            try:
                legs = self._exit_legs(p)
                row["now"] = self._value(legs, "exit")
                row["open_pnl"] = self._net_if_closed(p, legs)
            except Reject as e:
                row["now"], row["open_pnl"] = None, None
                row["warning"] = str(e)
                needed += row["symbols"]
            positions.append(row)
        day, week = self._pnl()
        halt = self.dir / "HALT"
        return {"time": self.now().isoformat(timespec="seconds"), "capital": self.cfg["account"]["capital"],
                "halted": halt.read_text() if halt.exists() else None, "day_pnl": round(day, 2),
                "week_pnl": round(week, 2), "positions": positions, "quotes_needed": needed,
                "unreviewed": self._unreviewed(), "lessons": self.lessons()}

    def report(self) -> dict:
        closed = self.db.execute("SELECT * FROM positions WHERE status='closed' ORDER BY closed_at, id").fetchall()
        rows = [p for p in closed if not p["setup"].startswith("system-test")]  # plumbing tests say nothing about edge

        def stats(rs):
            r = [p["net"] / p["risk"] for p in rs]
            return {"trades": len(rs), "net": round(sum(p["net"] for p in rs), 2),
                    "costs": round(sum(p["costs"] for p in rs), 2),
                    "win_pct": round(100 * sum(p["net"] > 0 for p in rs) / len(rs), 1) if rs else 0,
                    "expectancy_r": round(sum(r) / len(r), 3) if r else 0}

        equity = peak = drawdown = 0.0
        for p in rows:
            equity += p["net"]
            peak = max(peak, equity)
            drawdown = max(drawdown, peak - equity)
        out = stats(rows)
        out["max_drawdown"] = round(drawdown, 2)
        out["system_tests"] = len(closed) - len(rows)
        out["by_setup"] = {s: stats([p for p in rows if p["setup"] == s]) for s in sorted({p["setup"] for p in rows})}
        if out["trades"] < MIN_SAMPLE:
            out["verdict"] = f"too few trades to judge ({out['trades']} of {MIN_SAMPLE})"
        elif out["expectancy_r"] <= 0:
            out["verdict"] = "no edge after costs so far: do not move any of this to real money"
        else:
            out["verdict"] = "positive after costs on paper; paper fills flatter reality"
        return out
