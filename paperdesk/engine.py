"""The deterministic desk: risk rules, simulated fills, ledger. It has no path to a broker."""
import fcntl
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from . import watchlist as selection
from .costs import leg_cost
from .market import candles, parse, stale
from .models import Batch, Close, OpenEquity

IST = timezone(timedelta(hours=5, minutes=30))
NIFTY = "NSE:NIFTY 50"
MIN_SAMPLE = 30
SETUP_LESSONS = 5      # newest lessons on the setup a new entry must cite, besides the three newest of any kind
BAR_INTERVALS = "('1minute','5minute','15minute')"

SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes(symbol TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS kite_quotes(symbol TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS candles(token INTEGER, interval TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL,
  volume REAL, PRIMARY KEY(token, interval, ts));
CREATE TABLE IF NOT EXISTS decisions(cycle_id TEXT PRIMARY KEY, ts TEXT, payload TEXT, quotes TEXT, results TEXT);
CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY, status TEXT, structure TEXT, underlying TEXT,
  setup TEXT, horizon TEXT, qty INTEGER, legs TEXT, entry REAL, stop REAL, target REAL, risk REAL,
  capital_used REAL, entry_costs REAL, rationale TEXT, invalidation TEXT, opened_at TEXT,
  closed_at TEXT, exit REAL, costs REAL, net REAL, exit_reason TEXT);
CREATE TABLE IF NOT EXISTS reviews(position_id INTEGER PRIMARY KEY, ts TEXT, setup TEXT, net REAL,
  outcome TEXT, lesson TEXT);
CREATE TABLE IF NOT EXISTS lessons(id INTEGER PRIMARY KEY, ts TEXT, position_id INTEGER, setup TEXT,
  stage TEXT, lesson TEXT);
CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, created TEXT, cycle_id TEXT, decision TEXT, status TEXT,
  decided TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS watchlists(day TEXT PRIMARY KEY, built_at TEXT, builds INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS signal_counts(day TEXT, symbol TEXT, kind TEXT, n INTEGER, last_ts TEXT, last_detail TEXT,
  PRIMARY KEY(day, symbol, kind));
"""


class Reject(Exception):
    pass


class TicketAlreadyDecided(Exception):
    """The ticket left 'pending' (approved, rejected, declined or timed out) before this decision could be recorded."""


# Order matters: the first needle found wins. Needles are the engine's own Reject wording.
_EXECUTION_CATEGORIES = [
    ("no real order book", "no_real_book"), ("stale quote", "stale_quote"), ("no quote for", "no_quote"),
    ("halted", "halted"), ("market closed", "market_closed"), ("approval window", "approval_expired"),
    ("review the closed", "unreviewed_trade"), ("daily loss limit", "daily_loss_limit"),
    ("weekly loss limit", "weekly_loss_limit"), ("open positions", "position_limit"),
    ("entries per day", "position_limit"), ("entries already today", "position_limit"),
    ("traded value", "traded_value_rejection"), ("illiquid", "spread_rejection"), ("spread", "spread_rejection"),
    ("chasing", "chase_limit"), ("wrong side", "invalid_stop"), ("uses the list's levels", "invalid_levels"),
    ("reward:risk", "invalid_levels"), ("charges", "invalid_levels"),
]


def execution_category(reason: str) -> str:
    """Structured category of one engine rejection reason (what blocked an entry, not why a stock was listed)."""
    text = reason.lower()
    return next((label for needle, label in _EXECUTION_CATEGORIES if needle in text), "other_rejection")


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
        self._lock_depth = 0
        if "volume" not in [c["name"] for c in self.db.execute("PRAGMA table_info(candles)")]:
            self.db.execute("ALTER TABLE candles ADD COLUMN volume REAL")
            self.db.commit()

    # ------------------------------------------------------------ data

    @contextmanager
    def lock(self):
        """Cross-process lock so the collector and a Claude cycle never gate, fill or close at the same moment."""
        if self._lock_depth:
            yield
            return
        with (self.dir / "desk.lock").open("w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self._lock_depth = 1
            try:
                yield
            finally:
                self._lock_depth = 0

    def put_quotes(self, quotes: dict) -> int:
        """Quotes from the INDmoney collector, in the engine's shape, keyed like 'NSE:INFY'."""
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO quotes VALUES(?,?)", [(k, json.dumps(q)) for k, q in quotes.items()])
        return len(quotes)

    def put_candles(self, rows: list[tuple]) -> int:
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO candles(token,interval,ts,open,high,low,close,volume) "
                                "VALUES(?,?,?,?,?,?,?,?)", rows)
        return len(rows)

    def _index_token(self) -> int:
        return int(self.cfg["market"].get("index_token", 256265))

    def xcheck(self, max_pct: float = 0.5) -> dict:
        """Compare fresh Kite prices with fresh collector prices. A large gap halts entries."""
        age, worst, n = self.cfg["market"]["max_quote_age_seconds"], 0.0, 0
        for r in self.db.execute("SELECT symbol, data FROM kite_quotes"):
            mine = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (r["symbol"],)).fetchone()
            if not mine:
                continue
            k, c = json.loads(r["data"]), json.loads(mine["data"])
            if stale(k, self.now(), age) or stale(c, self.now(), age) or not c["last"]:
                continue
            n += 1
            worst = max(worst, abs(k["last"] - c["last"]) / c["last"] * 100)
        halted = worst > max_pct
        if halted:
            self.halt(f"price cross-check failed: Kite and INDmoney differ by {worst:.2f}%")
        return {"checked": n, "worst_pct": round(worst, 3), "halted": halted}

    def ingest(self, payload, request: dict | None = None) -> dict:
        quotes = parse(payload)
        if self.cfg.get("data", {}).get("source") == "indmoney":  # Kite is a cross-check only; never overwrite collector data
            with self.db:
                for k, q in quotes.items():
                    self.db.execute("INSERT OR REPLACE INTO kite_quotes VALUES(?,?)", (k, json.dumps(q)))
            return {"quotes": len(quotes), "candles": 0}
        bars = candles(payload, request)
        with self.db:
            for k, q in quotes.items():
                self.db.execute("INSERT OR REPLACE INTO quotes VALUES(?,?)", (k, json.dumps(q)))
            self.db.executemany("INSERT OR REPLACE INTO candles(token,interval,ts,open,high,low,close,volume) VALUES(?,?,?,?,?,?,?,?)", bars)
        return {"quotes": len(quotes), "candles": len(bars)}

    def _quote(self, symbol, stale_ok=False) -> dict:
        r = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (symbol,)).fetchone()
        if not r:
            raise Reject(f"no quote for {symbol} (use mode=quote)")
        q = json.loads(r["data"])
        if not stale_ok and stale(q, self.now(), self.cfg["market"]["max_quote_age_seconds"]):
            raise Reject(f"stale quote for {symbol} (as of {q['ts']})")
        return q

    def _market_open(self, until: str) -> bool:
        n = self.now()
        if n.weekday() >= 5 or n.date().isoformat() in self.cfg["market"].get("holidays", []):
            return False
        return _t(self.cfg["market"]["open"]) <= n.time() <= _t(until)

    # ------------------------------------------------------------ fills

    def _slip(self) -> float:
        return self.cfg["fills"]["slippage_pct_equity"] / 100

    def _fill(self, symbol, side, stale_ok=False) -> float:
        q = self._quote(symbol, stale_ok)
        px = q["ask"] if side == "BUY" else q["bid"]
        if px <= 0:
            raise Reject(f"illiquid: no {'offer' if side == 'BUY' else 'bid'} for {symbol}")
        return round(px * (1 + self._slip() if side == "BUY" else 1 - self._slip()), 2)

    def _costs(self, legs, qty, key) -> float:
        total = 0.0
        for leg in legs:
            side = "BUY" if (leg["sign"] > 0) == (key == "entry") else "SELL"
            total += leg_cost("EQ", side, qty, leg[key])
        return round(total, 2)

    # ------------------------------------------------------------ portfolio

    def _open_rows(self):
        return self.db.execute("SELECT * FROM positions WHERE status='open' ORDER BY id").fetchall()

    def _exit_legs(self, p, stale_ok=False) -> list[dict]:
        """Legs with the price each would exit at now. Raises Reject if any quote is unusable."""
        legs = json.loads(p["legs"])
        for leg in legs:
            leg["exit"] = self._fill(leg["symbol"], "SELL" if leg["sign"] > 0 else "BUY", stale_ok)
        return legs

    @staticmethod
    def _value(legs, key) -> float:
        """The price of the one leg every position has."""
        return legs[0][key]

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

    def _size(self, risk_per_share, price):
        """Whole shares within the per-trade risk, open-risk and capital limits."""
        r, cap = self.cfg["risk"], self.cfg["account"]["capital"]
        rows = self._open_rows()
        budget = min(cap * r["risk_per_trade_pct"] / 100, cap * r["max_open_risk_pct"] / 100 - sum(p["risk"] for p in rows))
        free = cap * r["max_capital_used_pct"] / 100 - sum(p["capital_used"] for p in rows)
        qty = min(math.floor(budget / risk_per_share), math.floor(free / price))
        if qty < 1:
            raise Reject(f"one share is too big: risk {risk_per_share:.0f} vs budget {max(budget, 0):.0f}, "
                         f"capital {price:.0f} vs free {max(free, 0):.0f}")
        return qty

    # ------------------------------------------------------------ stock selection

    def watchlist(self) -> dict | None:
        r = self.db.execute("SELECT * FROM watchlists WHERE day=?", (self.now().date().isoformat(),)).fetchone()
        return {**json.loads(r["data"]), "built_at": r["built_at"], "builds": r["builds"]} if r else None

    def _bars(self, token) -> list[dict]:
        bars = [dict(r) for r in self.db.execute(
            "SELECT ts, open, high, low, close, volume FROM candles "
            "WHERE token=? AND interval='15minute' ORDER BY ts", (token,))]
        today = self.now().date().isoformat()
        if not any(b["ts"][:16] == f"{today}T09:15" for b in bars):
            # The collector stores 1-minute bars; aggregate today's opening quarter
            # so the 09:31 watchlist does not depend on a just-in-time history sync.
            minute = [dict(r) for r in self.db.execute(
                "SELECT ts, open, high, low, close, volume FROM candles "
                "WHERE token=? AND interval='1minute' AND ts>=? AND ts<? ORDER BY ts",
                (token, f"{today}T09:15", f"{today}T09:30"))]
            if len(minute) >= 10 and minute[0]["ts"][11:16] == "09:15":
                bars.append({"ts": minute[0]["ts"], "open": minute[0]["open"],
                             "high": max(b["high"] for b in minute),
                             "low": min(b["low"] for b in minute),
                             "close": minute[-1]["close"],
                             "volume": sum(b["volume"] or 0 for b in minute), "fallback_1m": True,
                             "minute_bars": len(minute)})
                bars.sort(key=lambda b: b["ts"])
        return bars

    def build_watchlist(self) -> dict:
        """Once after 09:30, one refresh after 10:30, otherwise frozen."""
        now, rules = self.now(), selection.RULES
        clock, have = now.strftime("%H:%M"), self.watchlist()
        if clock < rules["build_after"]:
            raise ValueError(f"the opening range is not complete before {rules['build_after']}")
        if have and (have["builds"] > 1 or clock < rules["refresh_after"] or have["built_at"][11:16] >= rules["refresh_after"]):
            raise ValueError(f"the watchlist is frozen (built {have['built_at'][11:16]}; one refresh after {rules['refresh_after']})")
        nifty, rows, missing, missing_today = self._bars(self._index_token()), [], [], 0
        diag, gaps = {}, {}  # gaps: symbol -> why it could not be assessed (universe coverage, not a rejection)
        universe = list(dict.fromkeys(self.cfg["universe"]["equities"]))  # one entry per symbol: a duplicate cannot inflate coverage
        for name in universe:
            r = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (f"NSE:{name}",)).fetchone()
            q = json.loads(r["data"]) if r else None
            bars = self._bars(q["token"]) if q and q.get("token") else []
            if not bars:
                missing.append({"symbol": name, "token": q.get("token") if q else None})
                gaps[name] = "no_candles" if q and q.get("token") else "no_quote_or_token"
                diag[name] = {"date": now.date().isoformat(), "symbol": name, "source": None, "rvol": None,
                              "passes": False, "why_not": ["no candle history stored"]}
                continue
            if not any(b["ts"][:16] == f"{now.date().isoformat()}T09:15" for b in bars):
                missing_today += 1
                gaps[name] = "missing_today_candle"
            fresh = q if not stale(q, now, self.cfg["market"]["max_quote_age_seconds"]) else None
            rows.append(selection.assess(name, bars, nifty, fresh, now.date(),
                                         max_spread_pct=self.cfg["equity"]["max_spread_pct"]))
            diag[name] = rows[-1].pop("rvol_diag")
            if name not in gaps and diag[name]["hist_sessions"] < selection.RULES["min_sessions"]:
                gaps[name] = "short_history"  # a recent listing: excluded, never silently counted as a rejection
            if name not in gaps and fresh is None:
                gaps[name] = "stale_quote"  # has a token and history, but no current quote to assess against
        if not rows:
            raise ValueError("no 15-minute history stored; quote all stocks, then fetch their histories")
        index_missing = not any(b["ts"][:16] == f"{now.date().isoformat()}T09:15" for b in nifty)
        if index_missing or missing_today > len(rows) / 2:
            # Today's opening candle has not landed for most names (history sync or
            # collector lag). Do not freeze an empty list; the next cycle retries.
            raise ValueError(
                f"today's 09:15 candle missing for {missing_today}/{len(rows)} assessed names; "
                "run history-sync --days 1 and retry")
        policy = self.cfg.get("selection", {}).get("min_coverage_pct")
        usable = len(universe) - len(gaps)  # names with today's candle, enough history and a quote token
        # expected = configured symbols; gaps = those that cannot be traded today; usable = expected - gaps.
        # assessed = names that ran through assess() (includes names refused for a missing candle or short history),
        # so it is NOT the coverage figure.
        coverage = {"expected": len(universe), "gaps": len(gaps), "usable": usable, "assessed": len(rows),
                    "missing": [{"symbol": n, "reason": gaps[n]} for n in universe if n in gaps],
                    "by_reason": dict(sorted(Counter(gaps.values()).items())),
                    "coverage_pct": round(usable / len(universe) * 100, 1),
                    "min_coverage_pct": policy, "enforced": policy is not None}
        if policy is not None and usable * 100 < policy * len(universe):  # exact: no float rounding at the boundary
            # Retried on the next cycle, so a recoverable delay (history sync, collector lag) never freezes a partial list.
            shown = ", ".join(f"{m['symbol']}: {m['reason']}" for m in coverage["missing"][:10])
            more = f" (+{len(gaps) - 10} more)" if len(gaps) > 10 else ""
            raise ValueError(f"universe coverage {coverage['coverage_pct']}% is below {policy:g}% "
                             f"({len(gaps)} of {len(universe)} names missing data: {shown}{more}); "
                             "run history-sync --days 1 and retry")
        data = {"list": selection.select(rows), "coverage": coverage, "assessed": len(rows), "missing": missing,
                "rejected": sorted((r for r in rows if not r["passes"]), key=lambda r: -r["rvol"]),
                "rvol": {"built_at": now.isoformat(), "rows": diag}}
        if have:  # the refresh must not erase what the first build saw
            data["rvol_first"] = have.get("rvol_first") or have.get("rvol")
            data["first_build"] = have.get("first_build") or {
                "built_at": have["built_at"], "assessed": have.get("assessed", 0),
                "listed": [x["symbol"] for x in have.get("list", [])],
                "missing_history": len(have.get("missing", [])),
                "coverage_pct": (have.get("coverage") or {}).get("coverage_pct"),
                "rejected": [{"symbol": r["symbol"], "why_not": r.get("why_not", [])} for r in have.get("rejected", [])]}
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
        spread_limit = self.cfg["equity"]["max_spread_pct"]  # the one source, shared with the watchlist filter
        if q["bid"] > 0 and q["ask"] > 0 and selection.spread_pct(q) > spread_limit:
            raise Reject(f"spread {selection.spread_pct(q):.3f}% is over the list's {spread_limit:g}%")
        broken = q["ask"] > item["or_high"] if d.side == "BUY" else q["bid"] < item["or_low"]
        if not broken:
            raise Reject(f"opening range not broken: {item['or_low']}-{item['or_high']}")
        level = item["or_high"] if d.side == "BUY" else item["or_low"]
        run = q["ask"] - level if d.side == "BUY" else level - q["bid"]
        if run > rules["max_chase_r"] * abs(level - item["stop"]):
            raise Reject(f"chasing: {run:.2f} beyond the {level} break is over {rules['max_chase_r']}R of the list's stop")
        if abs(d.stop - item["stop"]) > 0.005 or abs(d.target - item["target"]) > 0.005:
            raise Reject(f"orb15 uses the list's levels: stop {item['stop']}, target {item['target']}")

    def _prepare(self, d) -> dict:
        """Every entry check and the sizing plan, without booking anything."""
        self._selection_rules(d)
        plan = self._plan_equity(d)
        cited = {int(m.group(1)) for m in (re.match(r"\s*L(\d+)\b", x) for x in d.lessons_applied) if m}
        missing = [x for x in self.required_lessons(d.setup) if x["id"] not in cited]
        if missing:
            raise Reject("read the lessons first and cite each in lessons_applied: "
                         + " | ".join(f"L{x['id']} {x['lesson']}" for x in missing))
        return plan

    def _open(self, d, ticket: int | None = None) -> dict:
        """Run every entry check, then book the position.

        With ``ticket`` (the approval path) the position insert and the ticket's move pending -> filled are ONE
        transaction. The ticket transition is guarded (``WHERE id=? AND status='pending'``) and must change exactly
        one row; if another process already decided the ticket (a timeout, a decline) the insert is rolled back and
        TicketAlreadyDecided is raised, so a position can never exist for a ticket that is not 'filled'."""
        plan = self._prepare(d)
        legs, qty = plan["legs"], plan["qty"]
        entry_costs = self._costs(legs, qty, "entry")
        with self.db:
            cur = self.db.execute(
                "INSERT INTO positions(status,structure,underlying,setup,horizon,qty,legs,entry,stop,target,risk,"
                "capital_used,entry_costs,rationale,invalidation,opened_at) "
                "VALUES('open',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d.structure, plan["underlying"], d.setup, d.horizon, qty, json.dumps(legs),
                 self._value(legs, "entry"), plan["stop"], plan["target"], round(plan["risk"], 2),
                 round(plan["capital_used"], 2), entry_costs, d.rationale, d.invalidation,
                 self.now().isoformat()))
            out = {"status": "filled", "position_id": cur.lastrowid, "qty": qty, "entry": self._value(legs, "entry"),
                   "risk": round(plan["risk"], 2), "reasons": []}
            if ticket is not None:
                moved = self.db.execute("UPDATE tickets SET status='filled', decided=?, result=? WHERE id=? AND status='pending'",
                                        (self.now().isoformat(), json.dumps(out), ticket)).rowcount
                if moved != 1:
                    raise TicketAlreadyDecided(ticket)  # leaving the with-block rolls the position insert back
        return out

    def _traded_value_cr(self, q) -> float:
        return q.get("volume", 0) * q.get("vwap", 0) / 1e7

    def _plan_equity(self, d) -> dict:
        ex, _, name = d.symbol.partition(":")
        if ex != "NSE" or name not in self.cfg["universe"]["equities"]:
            raise Reject(f"{d.symbol} is not in the allowed equity list")
        self._gate([d.symbol])
        rules, q = self.cfg["equity"], self._quote(d.symbol)
        if self.cfg.get("data", {}).get("source") == "indmoney" and q.get("book") != "real":
            raise Reject(f"no real order book for {d.symbol}: the feed has no bid/ask, and the collector only fetches it for "
                         "watchlist names and open positions")
        value = self._traded_value_cr(q)
        if value < rules["min_traded_value_cr"]:
            raise Reject(f"traded value {value:.0f} cr today is below {rules['min_traded_value_cr']} cr")
        if q["bid"] <= 0 or q["ask"] <= 0 or selection.spread_pct(q) > rules["max_spread_pct"]:  # same midpoint measure as the other gates
            raise Reject(f"illiquid: {d.symbol} book is one-sided or too wide")
        sign = 1 if d.side == "BUY" else -1
        exit_side = "SELL" if sign > 0 else "BUY"
        entry, now_exit = self._fill(d.symbol, d.side), self._fill(d.symbol, exit_side)
        if sign * (now_exit - d.stop) <= 0:
            raise Reject(f"stop {d.stop} is on the wrong side of the current price {now_exit}")
        loss = sign * (entry - d.stop * (1 - sign * self._slip()))
        reward = sign * (d.target - entry)
        cap = self.cfg["account"]["capital"]
        max_qty = max(1, math.floor(cap * rules["max_notional_pct"] / 100 / entry))
        unit = lambda n: (leg_cost("EQ", d.side, n, entry) + leg_cost("EQ", exit_side, n, d.stop)) / n  # noqa: E731

        def check(cost_unit):
            if cost_unit > rules["max_cost_r"] * loss:
                raise Reject(f"charges {cost_unit:.2f} a share are too large against a stop of {loss:.2f}")
            if reward - cost_unit < self.cfg["risk"]["min_reward_risk"] * (loss + cost_unit):
                raise Reject(f"reward:risk after charges is below {self.cfg['risk']['min_reward_risk']}")

        cost_unit = unit(max_qty)  # the cheapest per share: the brokerage cap spreads over the most shares
        check(cost_unit)
        qty = min(self._size(loss + cost_unit, entry), max_qty)
        for _ in range(5):  # a smaller position pays more per share: size again until the charges stop growing
            final = unit(qty)
            if final <= cost_unit + 1e-9:
                break
            cost_unit = final
            qty = min(self._size(loss + cost_unit, entry), qty)
        cost_unit = unit(qty)
        check(cost_unit)
        return {"legs": [{"symbol": d.symbol, "sign": sign, "entry": entry}], "qty": qty,
                "stop": d.stop, "target": d.target, "risk": qty * (loss + cost_unit), "capital_used": qty * entry,
                "underlying": name}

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

    # ------------------------------------------------------------ exits

    def _book(self, p, legs, reason) -> dict:
        qty = p["qty"]
        costs = round(p["entry_costs"] + self._costs(legs, qty, "exit"), 2)
        net = round(self._gross(legs, qty) - costs, 2)
        exit_value = self._value(legs, "exit")
        with self.db:
            cur = self.db.execute("UPDATE positions SET status='closed', closed_at=?, exit=?, costs=?, net=?, exit_reason=?, legs=? "
                                  "WHERE id=? AND status='open'",
                                  (self.now().isoformat(), exit_value, costs, net, reason, json.dumps(legs), p["id"]))
        if cur.rowcount != 1:
            raise Reject("already closed")
        return {"position_id": p["id"], "reason": reason, "exit": exit_value, "costs": costs, "net": net}

    def _trigger(self, p, legs) -> str | None:
        sign, px = legs[0]["sign"], legs[0]["exit"]
        if sign * (px - p["stop"]) <= 0:
            return "stop"  # filled at the current price, which may be worse than the stop
        if sign * (px - p["target"]) >= 0:
            legs[0]["exit"] = p["target"]  # do not credit a move beyond the target
            return "target"
        n = self.now()
        if n.time() >= _t(self.cfg["market"]["square_off"]):
            return "square_off"
        if p["opened_at"][:10] < n.date().isoformat():
            return "square_off_missed"  # machine was off at square-off time
        return None

    def _token(self, symbol):
        r = self.db.execute("SELECT data FROM quotes WHERE symbol=?", (symbol,)).fetchone()
        return json.loads(r["data"]).get("token") if r else None

    def _bar_exit(self, p) -> tuple[str, float] | None:
        """A stop or target touched by a stored candle during the entry session, even if price has come back since.

        Only bars of that session count, and the bound is applied in SQL on epoch seconds: a bar must start at or
        after the entry, and END at or before both that day's square-off (a bar ending exactly at square-off counts)
        and now (a bar ending exactly now counts). A bar that has started but not finished is not evidence: its high
        and low can still be extended, so it cannot book a stop or target from extremes that have not occurred yet.
        A candle backfilled after the square-off, or dated a later day, therefore cannot
        book a normal stop or target; such a position falls through to square_off / square_off_missed.
        Overlapping 1m/5m/15m bars are read in the order they ended (then the shorter bar first), not the order they
        started: a 1-minute bar inside a longer bar can have touched the stop before the longer bar closed.
        A candle touching both counts as the stop, and one that opens beyond the stop fills at its open: the same
        worst-case reading the replay uses.
        """
        leg = json.loads(p["legs"])[0]
        token = self._token(leg["symbol"])
        if not token:
            return None
        sign, slip, opened = leg["sign"], self._slip(), datetime.fromisoformat(p["opened_at"])
        if opened.tzinfo is None:
            opened = opened.replace(tzinfo=IST)
        cutoff = datetime.combine(opened.astimezone(IST).date(), _t(self.cfg["market"]["square_off"]), IST)
        start = "CAST(strftime('%s', CASE WHEN length(ts) > 19 THEN ts ELSE ts || '+05:30' END) AS INTEGER)"
        span = "CASE interval WHEN '1minute' THEN 60 WHEN '5minute' THEN 300 ELSE 900 END"
        for b in self.db.execute(
                f"SELECT open, high, low FROM candles WHERE token=? AND interval IN {BAR_INTERVALS} "
                f"AND {start} >= ? AND {start} + {span} <= ? AND {start} + {span} <= ? ORDER BY {start} + {span}, {span}",
                # opened keeps its microseconds: truncating it would admit a candle that began just before the real entry
                (token, opened.timestamp(), int(cutoff.timestamp()), int(self.now().timestamp()))):
            touched_stop = b["low"] <= p["stop"] if sign > 0 else b["high"] >= p["stop"]
            if touched_stop:
                worse = min if sign > 0 else max
                return "stop", round(worse(p["stop"], b["open"]) * (1 - sign * slip), 2)
            if (b["high"] >= p["target"]) if sign > 0 else (b["low"] <= p["target"]):
                return "target", p["target"]
        return None

    def _overdue(self, p) -> bool:
        n = self.now()
        return p["opened_at"][:10] < n.date().isoformat() or n.time() >= _t(self.cfg["market"]["close"])

    def mark(self) -> list[dict]:
        with self.lock():
            return self._mark()

    def _book_once(self, out, p, legs, reason) -> None:
        try:
            out.append(self._book(p, legs, reason))
        except Reject:
            pass  # another process closed it first

    def _mark(self) -> list[dict]:
        """Apply stops, targets and time exits. Without a fresh quote nothing is filled, except that a position
        still open after the close is booked at the last known quote: no session means no overnight MIS holding."""
        out = []
        for p in self._open_rows():
            if hit := self._bar_exit(p):
                legs = json.loads(p["legs"])
                legs[0]["exit"] = hit[1]
                self._book_once(out, p, legs, hit[0])
                continue
            if not self._market_open(self.cfg["market"]["close"]):
                if self._overdue(p):
                    try:
                        self._book_once(out, p, self._exit_legs(p, stale_ok=True), "square_off_missed")
                    except Reject:
                        pass
                continue
            try:
                legs = self._exit_legs(p)
            except Reject:
                continue
            reason = self._trigger(p, legs)
            if reason:
                self._book_once(out, p, legs, reason)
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
        with self.lock():
            return self._submit(payload)

    def _submit(self, payload: dict) -> list[dict]:
        batch = Batch.model_validate(payload)
        symbols = [d.symbol for d in batch.decisions if isinstance(d, OpenEquity)]
        seen = {r["symbol"]: json.loads(r["data"]) for r in self.db.execute("SELECT * FROM quotes")
                if r["symbol"] in symbols or r["symbol"] == NIFTY}
        try:
            with self.db:
                self.db.execute("INSERT INTO decisions VALUES(?,?,?,?,'[]')",
                                (batch.cycle_id, self.now().isoformat(), json.dumps(payload), json.dumps(seen)))
        except sqlite3.IntegrityError as e:
            raise ValueError(f"cycle_id {batch.cycle_id!r} was already submitted") from e
        results = []
        ask = self.cfg.get("approval", {}).get("required", False)
        for d in batch.decisions:
            try:
                if isinstance(d, Close):
                    results.append(self._close(d))
                elif ask:
                    results.append(self._ticket(d, batch.cycle_id))
                else:
                    results.append(self._open(d))
            except Reject as e:
                results.append({"status": "rejected", "reasons": [str(e)]})
        # The audit record of this batch's outcome is its own transaction. Diagnostics are derived from it later
        # (runner.execution_events), so nothing here can be interrupted by, or interrupt, a counter write.
        with self.db:
            self.db.execute("UPDATE decisions SET results=? WHERE cycle_id=?", (json.dumps(results), batch.cycle_id))
        return results

    # ------------------------------------------------------------ approval

    def _ticket(self, d, cycle_id: str) -> dict:
        plan = self._prepare(d)  # a dry run: a trade that would be rejected never reaches the user
        with self.db:
            cur = self.db.execute("INSERT INTO tickets(created, cycle_id, decision, status) VALUES(?,?,?,'pending')",
                                  (self.now().isoformat(), cycle_id, d.model_dump_json()))
        return {"status": "pending", "ticket": cur.lastrowid, "reasons": [],
                "preview": {"qty": plan["qty"], "entry": plan["legs"][0]["entry"], "stop": plan["stop"],
                            "target": plan["target"], "risk": round(plan["risk"], 2)}}

    def _expire_old(self) -> None:
        """Time out stale pending tickets. One guarded statement: a ticket that is no longer pending is untouched,
        and the stored result makes the timeout distinguishable (and countable) from the ticket row alone."""
        cutoff = (self.now() - timedelta(minutes=self.cfg["approval"]["timeout_minutes"])).isoformat()
        with self.db:
            self.db.execute("UPDATE tickets SET status='expired', decided=?, result='approval window passed' "
                            "WHERE status='pending' AND created<?", (self.now().isoformat(), cutoff))

    def count_signal(self, symbol: str, kind: str, detail: str = "") -> None:
        """Persist one runner observation (valid quote, breakout, feed block) as a counter per (day, symbol, kind).
        Observations only: entry refusals are not counted here, they are derived from the audit rows."""
        now = self.now()
        with self.db:
            self.db.execute(
                "INSERT INTO signal_counts(day, symbol, kind, n, last_ts, last_detail) VALUES(?,?,?,1,?,?) "
                "ON CONFLICT(day, symbol, kind) DO UPDATE SET n=n+1, last_ts=excluded.last_ts, "
                "last_detail=excluded.last_detail",
                (now.date().isoformat(), symbol, kind, now.isoformat(timespec="seconds"), detail[:200]))

    def tickets(self, limit: int = 50) -> list[dict]:
        self._expire_old()
        rows = [dict(r) for r in self.db.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT ?", (limit,))]
        for r in rows:
            r["decision"] = json.loads(r["decision"])
        return rows

    def _pending(self, ticket: int):
        r = self.db.execute("SELECT * FROM tickets WHERE id=?", (ticket,)).fetchone()
        if not r:
            raise ValueError(f"no ticket {ticket}")
        if r["status"] != "pending":
            raise ValueError(f"ticket {ticket} is already {r['status']}")
        return r

    def _decide(self, ticket: int, status: str, result) -> bool:
        """Move a ticket out of 'pending'. Returns False, and changes nothing, if it was no longer pending: a decision
        that lost a race never overwrites the winner's status or result."""
        text = result if isinstance(result, str) else json.dumps(result)
        with self.db:
            return self.db.execute("UPDATE tickets SET status=?, decided=?, result=? WHERE id=? AND status='pending'",
                                   (status, self.now().isoformat(), text, ticket)).rowcount == 1

    def _settled(self, ticket: int) -> dict:
        """The ticket's recorded outcome (ours if we won the transition, the winner's if we did not)."""
        r = self.db.execute("SELECT status, result FROM tickets WHERE id=?", (ticket,)).fetchone()
        if r["status"] == "filled":
            return {**json.loads(r["result"]), "ticket": ticket}
        return {"status": r["status"], "ticket": ticket, "reasons": [r["result"]]}

    def approve(self, ticket: int) -> dict:
        """The user approved: run every rule again against the price now, then fill or reject."""
        with self.lock():
            r = self._pending(ticket)
            if datetime.fromisoformat(r["created"]) + timedelta(minutes=self.cfg["approval"]["timeout_minutes"]) < self.now():
                self._decide(ticket, "expired", "approval window passed")
                return self._settled(ticket)
            decision = OpenEquity.model_validate_json(r["decision"])
            try:
                out = self._open(decision, ticket=ticket)  # position + 'filled' ticket in one transaction
            except Reject as e:
                self._decide(ticket, "rejected", str(e))
                return self._settled(ticket)
            except TicketAlreadyDecided:
                return self._settled(ticket)
            return {**out, "ticket": ticket}

    def decline(self, ticket: int, reason: str) -> dict:
        with self.lock():
            self._pending(ticket)
            if not self._decide(ticket, "declined", reason):
                status = self.db.execute("SELECT status FROM tickets WHERE id=?", (ticket,)).fetchone()["status"]
                raise ValueError(f"ticket {ticket} is already {status}")
        return {"status": "declined", "ticket": ticket, "reasons": [reason]}

    def review(self, position_id: int, outcome: str, lesson: str) -> None:
        p = self.db.execute("SELECT * FROM positions WHERE id=? AND status='closed'", (position_id,)).fetchone()
        if not p:
            raise ValueError(f"no closed position {position_id}")
        if not outcome.strip() or not lesson.strip():
            raise ValueError("outcome and lesson are required")
        before = self.db.execute("SELECT lesson FROM reviews WHERE position_id=?", (position_id,)).fetchone()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?,?)",
                            (position_id, self.now().isoformat(), p["setup"], p["net"], outcome, lesson))
            replaced = before and self.db.execute(
                "UPDATE lessons SET lesson=?, ts=? WHERE position_id=? AND stage='closed' AND lesson=?",
                (lesson.strip(), self.now().isoformat(), position_id, before["lesson"].strip())).rowcount
        if not replaced:  # a second review of the same trade edits its lesson instead of adding another to cite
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
        """What a new entry must cite: the newest few lessons on this setup, plus the three most recent of any kind."""
        rows = self.db.execute("SELECT id, setup, lesson FROM lessons WHERE id IN "
                               "(SELECT id FROM lessons WHERE setup=? ORDER BY id DESC LIMIT ?) OR id IN "
                               "(SELECT id FROM lessons ORDER BY id DESC LIMIT 3) ORDER BY id", (setup, SETUP_LESSONS))
        return [dict(r) for r in rows]

    def halt(self, reason: str) -> None:
        (self.dir / "HALT").write_text(reason or "halted")

    def resume(self) -> None:
        (self.dir / "HALT").unlink(missing_ok=True)

    def state(self) -> dict:
        positions, needed = [], []
        for p in self._open_rows():
            row = {k: p[k] for k in ("id", "underlying", "setup", "horizon", "qty", "entry", "stop",
                                     "target", "risk", "rationale", "invalidation", "opened_at")}
            row["symbols"] = [x["symbol"] for x in json.loads(p["legs"])]
            row["token"] = self._token(row["symbols"][0])  # for fetching candles to check stops between cycles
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
        tests = [p for p in closed if p["setup"].startswith("system-test")]  # plumbing tests say nothing about edge
        missed = [p for p in closed if p["exit_reason"] == "square_off_missed" and p not in tests]  # no session was running
        rows = [p for p in closed if p not in tests and p not in missed]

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
        out["system_tests"], out["missed_square_offs"] = len(tests), len(missed)
        out["by_setup"] = {s: stats([p for p in rows if p["setup"] == s]) for s in sorted({p["setup"] for p in rows})}
        if out["trades"] < MIN_SAMPLE:
            out["verdict"] = f"too few trades to judge ({out['trades']} of {MIN_SAMPLE})"
        elif out["expectancy_r"] <= 0:
            out["verdict"] = "no edge after costs so far: do not move any of this to real money"
        else:
            out["verdict"] = "positive after costs on paper; paper fills flatter reality"
        return out
