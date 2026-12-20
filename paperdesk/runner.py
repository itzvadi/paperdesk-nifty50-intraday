"""Deterministic paper-trading runner.

The strategy rules do not live here. This module only removes the fragile human/model
steps from the operating chain: build the frozen watchlist when it is due, mark exits,
notice an opening-range break from the stored quote, and submit the same decision the
engine already validates. It cannot place a real order; PaperDesk has no broker path.
"""
import json
import uuid
from collections import Counter

from . import watchlist as selection
from .engine import Reject, execution_category


def _category(reason: str) -> str:
    text = reason.lower()
    checks = [
        ("history", "missing_history"),
        ("volume only", "relative_volume"),
        ("atr", "atr"),
        ("traded value", "traded_value"),
        ("spread", "spread"),
        ("no direction", "no_direction"),
        ("nifty", "relative_strength"),
        # Chase and charges reasons mention the stop; they must win over stop_distance.
        ("chasing", "chase_limit"),
        ("reward:risk", "reward_risk_after_charges"),
        ("charges", "charges"),
        ("stop", "stop_distance"),
        ("not broken", "range_not_broken"),
        ("real order book", "no_real_book"),
        ("stale quote", "stale_quote"),
        ("no quote", "missing_quote"),
        ("review the closed", "unreviewed_trade"),
        ("halted", "halted"),
        ("market closed", "market_closed"),
        ("approval window", "approval_expired"),
    ]
    return next((label for needle, label in checks if needle in text), "other")


# Rejections that are a strategy verdict on the name itself. Everything else
# (halted, no_real_book, unreviewed_trade, loss limits, stale/missing quote) is
# desk-side state that can clear, so the name may be attempted again.
STRATEGY_REJECTIONS = {"chase_limit", "stop_distance", "charges",
                       "reward_risk_after_charges", "spread"}


def funnel(desk, day: str | None = None) -> dict:
    """Why today did or did not produce a paper trade, counted at every gate."""
    desk._expire_old()  # a missed approval is an operations failure, not a pending ticket forever
    day = day or desk.now().date().isoformat()
    row = desk.db.execute("SELECT data, built_at, builds FROM watchlists WHERE day=?", (day,)).fetchone()
    watch = json.loads(row["data"]) if row else None
    reasons = Counter()
    if watch:
        for rejected in watch.get("rejected", []):
            reasons.update(_category(reason) for reason in rejected.get("why_not", []))
        reasons["missing_history"] += len(watch.get("missing", []))
    builds_detail = _builds_detail(watch, row)

    decisions = [json.loads(r["results"] or "[]") for r in desk.db.execute(
        "SELECT results FROM decisions WHERE ts>=? AND ts<?", (day, day + "T99"))]
    entry_reasons = Counter()
    statuses = Counter()
    for results in decisions:
        for result in results:
            statuses[result.get("status", "unknown")] += 1
            entry_reasons.update(_category(reason) for reason in result.get("reasons", []))

    tickets = Counter(r["status"] for r in desk.db.execute(
        "SELECT status FROM tickets WHERE created>=? AND created<?", (day, day + "T99")))
    positions = Counter(r["status"] for r in desk.db.execute(
        "SELECT status FROM positions WHERE opened_at>=? AND opened_at<?", (day, day + "T99")))
    return {
        "day": day,
        "watchlist_built": bool(watch),
        "watchlist_built_at": row["built_at"] if row else None,
        "watchlist_builds": row["builds"] if row else 0,
        "assessed": watch.get("assessed", 0) if watch else 0,
        "coverage": watch.get("coverage") if watch else None,
        "missing_history": len(watch.get("missing", [])) if watch else 0,
        "listed": [item["symbol"] for item in watch.get("list", [])] if watch else [],
        "fallback_1m": [item["symbol"] for item in watch.get("list", []) if item.get("fallback_1m")] if watch else [],
        "pending_review": [x["id"] for x in desk._unreviewed()],
        "review_block": ("entries refused: closed trade(s) need `paperdesk review` first"
                         if desk._unreviewed() else None),
        "watchlist_rejection_reasons": dict(sorted(reasons.items())),
        "builds_detail": builds_detail,
        "decision_cycles": len(decisions),
        "decision_statuses": dict(sorted(statuses.items())),
        "entry_rejection_reasons": dict(sorted(entry_reasons.items())),
        "tickets": dict(sorted(tickets.items())),
        "positions": dict(sorted(positions.items())),
        "signals": _signals(desk, day),
    }


def _build_view(build: int, built_at: str, assessed: int, listed: list, missing: int, coverage_pct, rejected: list) -> dict:
    reasons = Counter()
    for r in rejected:
        reasons.update(_category(reason) for reason in r.get("why_not", []))
    reasons["missing_history"] += missing
    return {"build": build, "built_at": built_at, "assessed": assessed, "listed": listed, "missing_history": missing,
            "coverage_pct": coverage_pct, "rejection_reasons": dict(sorted((k, v) for k, v in reasons.items() if v))}


def _builds_detail(watch: dict | None, row) -> list[dict]:
    """One entry per build of the day, oldest first. A refresh overwrites the stored list, so the first build's
    rejection detail is read from the ``first_build`` summary the engine kept when it refreshed."""
    if not watch:
        return []
    out = []
    if row["builds"] > 1:
        first = watch.get("first_build")
        out.append(_build_view(1, first["built_at"], first["assessed"], first["listed"], first["missing_history"],
                               first["coverage_pct"], first["rejected"]) if first else
                   {"build": 1, "available": False,
                    "note": "first-build detail was not stored by the version that built it"})
    out.append(_build_view(row["builds"], row["built_at"], watch.get("assessed", 0),
                           [x["symbol"] for x in watch.get("list", [])], len(watch.get("missing", [])),
                           (watch.get("coverage") or {}).get("coverage_pct"), watch.get("rejected", [])))
    return out


def _count(desk, symbol: str, kind: str, detail: str = "") -> None:
    """Runner-side observation (valid_quote, breakout, blocked:<feed reason>). Entry refusals are not counted here:
    they are derived from the durable audit rows by ``execution_events``."""
    desk.count_signal(symbol, kind, detail)


def execution_events(desk, day: str) -> list[dict]:
    """Every entry the engine refused on ``day``, oldest first, derived from durable rows (read-only, no side effects).

    Sources, which cannot overlap because a decision whose entry went to a ticket records ``pending``, not ``rejected``:
      * ``decisions``: an open decision whose recorded result is ``rejected`` (refused at submission, or at the
        approval-ticket dry run); symbol from the stored payload, reason from the stored result, time = decision time.
      * ``tickets``: status ``rejected`` (refused when approved) or ``expired`` (timed out); time = when it was decided.
    One refusal is one row, so it is counted once however often this is read."""
    events = []
    for row in desk.db.execute("SELECT ts, payload, results FROM decisions WHERE substr(ts, 1, 10)=?", (day,)):
        results = json.loads(row["results"] or "[]")
        for decision, result in zip(json.loads(row["payload"]).get("decisions", []), results):
            if decision.get("action") == "open" and result.get("status") == "rejected":
                events.append({"symbol": decision["symbol"].split(":")[-1], "ts": row["ts"], "source": "decision",
                               "reason": (result.get("reasons") or [""])[0]})
    for row in desk.db.execute("SELECT decision, status, result, decided FROM tickets "
                               "WHERE status IN ('rejected', 'expired') AND substr(decided, 1, 10)=?", (day,)):
        events.append({"symbol": json.loads(row["decision"])["symbol"].split(":")[-1], "ts": row["decided"],
                       "source": "ticket", "reason": row["result"] or "approval window passed"})  # older timeouts have no text
    return sorted(events, key=lambda e: e["ts"])


def _signals(desk, day: str) -> dict:
    """Runner observations (persistent counters) plus entry refusals (derived from the audit rows) for ``day``.

    ``breakout`` (= ``breakout_observations``) counts polling cycles that saw price through the range; a name whose
    entry is refused for a desk-side reason is retried every minute, so one real breakout can be observed many times.
    ``unique_breakouts`` is the number of distinct names that broke out."""
    out = {"valid_quote": 0, "breakout": 0, "blocked": {}, "execution_blocks": {}, "by_symbol": {}}
    broke = set()
    for r in desk.db.execute("SELECT symbol, kind, n, last_ts, last_detail FROM signal_counts WHERE day=?", (day,)):
        kind, symbol = r["kind"], r["symbol"]
        if kind.startswith("blocked:"):
            label = kind[8:]
            out["blocked"][label] = out["blocked"].get(label, 0) + r["n"]
            out["by_symbol"].setdefault(symbol, {})[kind] = {"n": r["n"], "last": r["last_ts"], "why": r["last_detail"]}
        elif kind in ("valid_quote", "breakout"):
            out[kind] += r["n"]
            out["by_symbol"].setdefault(symbol, {})[kind] = r["n"]
            if kind == "breakout":
                broke.add(symbol)
    for event in execution_events(desk, day):  # oldest first, so the last one seen is the latest
        label = execution_category(event["reason"])
        out["execution_blocks"][label] = out["execution_blocks"].get(label, 0) + 1
        slot = out["by_symbol"].setdefault(event["symbol"], {}).setdefault(
            f"exec:{label}", {"n": 0, "last": None, "why": ""})
        slot.update(n=slot["n"] + 1, last=event["ts"], why=event["reason"][:200])
    out["blocked"] = dict(sorted(out["blocked"].items()))
    out["execution_blocks"] = dict(sorted(out["execution_blocks"].items()))
    out["breakout_observations"], out["unique_breakouts"] = out["breakout"], len(broke)
    out["classes"] = {"market_inactivity": out["valid_quote"] - out["breakout"],
                      "feed_problems": sum(out["blocked"].values()),
                      "execution_blocks": sum(out["execution_blocks"].values())}
    return out


def rvol_report(desk, symbol: str | None = None) -> dict:
    """Read-only: how every symbol's RVOL was formed at each of today's builds, and how the builds differ."""
    from .watchlist import compare_builds
    watch = desk.watchlist()
    if not watch or "rvol" not in watch:
        return {"day": desk.now().date().isoformat(), "built": False,
                "note": "no watchlist with RVOL diagnostics today (builds before this version did not store them)"}
    latest, first = watch["rvol"], watch.get("rvol_first")
    pick = (lambda rows: {symbol: rows[symbol]} if symbol in rows else {}) if symbol else (lambda rows: rows)
    out = {"day": desk.now().date().isoformat(), "built": True, "builds": watch["builds"],
           "latest_built_at": latest["built_at"], "latest": pick(latest["rows"]),
           "first_built_at": first["built_at"] if first else latest["built_at"],
           "comparison": None}
    if first:
        out["first"] = pick(first["rows"])
        out["comparison"] = compare_builds(pick(first["rows"]), pick(latest["rows"]))
    return out


def _already_attempted(desk, symbol: str) -> bool:
    """One deterministic attempt per listed name per day; no duplicate tickets every minute."""
    day = desk.now().date().isoformat()
    if desk.db.execute("SELECT 1 FROM positions WHERE underlying=? AND opened_at>=? LIMIT 1",
                       (symbol, day)).fetchone():
        return True
    for row in desk.db.execute("SELECT decision FROM tickets WHERE created>=?", (day,)):
        if json.loads(row["decision"]).get("symbol") == f"NSE:{symbol}":
            return True
    # A strategy rejection is today's one attempt: retrying every minute would break
    # that rule and double-count the rejection in the funnel. A desk-side rejection
    # (halt, missing order book, unreviewed trade, loss limit) is an operations state,
    # not a strategy verdict on this name, so it must not block a later retry.
    for row in desk.db.execute("SELECT payload, results FROM decisions WHERE ts>=?", (day,)):
        payload = json.loads(row["payload"])
        results = json.loads(row["results"] or "[]")
        for decision, result in zip(payload.get("decisions", []), results):
            if decision.get("symbol") != f"NSE:{symbol}" or result.get("status") != "rejected":
                continue
            if {_category(reason) for reason in result.get("reasons", [])} & STRATEGY_REJECTIONS:
                return True
    return False


def _ensure_watchlist(desk) -> tuple[dict | None, str | None]:
    now = desk.now()
    rules = selection.RULES
    if now.strftime("%H:%M") < rules["build_after"]:
        return None, f"waiting for the opening range to complete at {rules['build_after']}"
    have = desk.watchlist()
    refresh_due = bool(have and have["builds"] == 1 and now.strftime("%H:%M") >= rules["refresh_after"]
                       and have["built_at"][11:16] < rules["refresh_after"])
    if have and not refresh_due:
        return have, None
    try:
        return desk.build_watchlist(), None
    except ValueError as e:
        return have, str(e)


def _auto_cycle(desk, approve_paper: bool = False) -> dict:
    """Run one unattended paper cycle. Safe to call every minute from cron/systemd.

    Approval remains the default when the config requires it. ``approve_paper`` is an
    explicit paper-only choice by the operator; every engine rule is still rechecked
    at approval time, and there is still no path to a broker.

    Lessons: the runner cites every required lesson verbatim in the decision. That is
    an audit acknowledgement, not a claim of discretionary judgement: orb15 entry,
    stop, target and sizing are deterministic, so there is no discretion for a lesson
    to change. A lesson that should change behaviour must become a rule or a playbook
    change, reviewed by a human, not a silent runner judgement.
    """
    now = desk.now()
    out = {"time": now.isoformat(timespec="seconds"), "marks": desk.mark(), "watchlist": [],
           "waiting": [], "submitted": [], "blocked": []}
    watch, problem = _ensure_watchlist(desk)
    if problem:
        out["blocked"].append(problem)
    if not watch:
        out["funnel"] = funnel(desk)
        return out
    out["watchlist"] = [item["symbol"] for item in watch.get("list", [])]
    if now.strftime("%H:%M") >= selection.RULES["no_entry_after"]:
        out["blocked"].append(f"no orb15 entry after {selection.RULES['no_entry_after']}")
        out["funnel"] = funnel(desk)
        return out

    if desk._unreviewed():
        out["blocked"].append(
            "entries refused: closed trade(s) "
            f"{[x['id'] for x in desk._unreviewed()]} need `paperdesk review` first")
    lessons = [f"L{x['id']}: {x['lesson']}" for x in desk.required_lessons("orb15")]
    for item in watch.get("list", []):
        symbol = item["symbol"]
        if _already_attempted(desk, symbol):
            out["waiting"].append({"symbol": symbol, "reason": "already attempted today"})
            continue
        try:
            quote = desk._quote(f"NSE:{symbol}")
        except Reject as e:
            out["blocked"].append({"symbol": symbol, "reason": str(e)})
            _count(desk, symbol, f"blocked:{_category(str(e))}", str(e))
            continue
        _count(desk, symbol, "valid_quote")
        broken = quote["ask"] > item["or_high"] if item["side"] == "BUY" else quote["bid"] < item["or_low"]
        if not broken:
            out["waiting"].append({"symbol": symbol, "reason": "opening range not broken",
                                   "range": [item["or_low"], item["or_high"]], "side": item["side"]})
            continue
        _count(desk, symbol, "breakout", f"{item['side']} ask={quote['ask']} bid={quote['bid']}")
        cycle_id = f"auto-{now:%Y%m%d-%H%M%S}-{symbol}-{uuid.uuid4().hex[:8]}"
        decision = {
            "action": "open", "structure": "EQ", "symbol": f"NSE:{symbol}", "side": item["side"],
            "stop": item["stop"], "target": item["target"], "setup": "orb15",
            "rationale": (f"Deterministic orb15 break: {item['side']} through "
                          f"{item['or_high'] if item['side'] == 'BUY' else item['or_low']} "
                          f"on the frozen relative-volume watchlist (RVOL {item.get('rvol')})."),
            "invalidation": f"Stop at {item['stop']}; square off by 15:15 IST.",
            "lessons_applied": lessons,
        }
        result = desk.submit({
            "cycle_id": cycle_id,
            "market_view": "Deterministic runner: frozen orb15 watchlist only; no discretionary market view.",
            "equity": f"TRADE: {symbol} {item['side']} opening-range break",
            "decisions": [decision],
        })[0]
        if approve_paper and result.get("status") == "pending":
            result = desk.approve(result["ticket"])
        out["submitted"].append({"symbol": symbol, **result})
    out["funnel"] = funnel(desk)
    return out


def auto_cycle(desk, approve_paper: bool = False) -> dict:
    """One cycle under the desk lock, so overlapping cron runs cannot both ticket a break."""
    with desk.lock():
        return _auto_cycle(desk, approve_paper=approve_paper)
