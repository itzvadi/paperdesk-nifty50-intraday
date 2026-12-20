"""`paperdesk state|submit|mark|review|report|halt|resume|ingest|web|watch|summary`. Output is JSON."""
import argparse
import json
import os
import sys
import time
import tomllib
from pathlib import Path

from . import technicals
from .engine import Desk
from .feed import Feed
from .summary import text as summary_text
from .watch import run as run_watcher
from .web import make_server

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = ROOT / "journal" / "lessons.md"


def data_dir() -> Path:
    if os.environ.get("PAPERDESK_DATA"):
        return Path(os.environ["PAPERDESK_DATA"])
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/PaperDesk"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "paperdesk"


def open_desk() -> Desk:
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    if os.environ.get("PAPERDESK_DATA_SOURCE"):  # test seam: replay Kite-shaped data against the live config
        cfg.setdefault("data", {})["source"] = os.environ["PAPERDESK_DATA_SOURCE"]
    return Desk(data_dir(), cfg)


def token_manager():
    from .indmoney_auth import default_manager
    return default_manager(data_dir())


def history_sync(desk, days: int, interval: str) -> dict:
    from datetime import datetime, timedelta

    from . import indmoney
    from .engine import IST
    from .indmoney_auth import TokenError
    client = indmoney.Client(token_manager().token)
    try:
        ids = client.ids(desk.cfg["universe"]["equities"], data_dir())
        end = datetime.now(IST)
        start = (end - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
        rows = client.history(list(ids.values()), interval, start, end)
        rows += client.history([indmoney.INDEX_ID], interval, start, end, index=True)
    except TokenError as e:
        raise ValueError(str(e)) from None
    return {"names": len(ids), "candles": desk.put_candles(rows), "interval": interval}


def append_journal(lessons: list[dict], position_id: int) -> None:
    """Human-readable copy of the lesson; the database stays the source of truth."""
    r = next(x for x in lessons if x["position_id"] == position_id)  # newest first
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("a") as f:
        result = "still open" if r["net"] is None else f"net {r['net']:.0f}"
        f.write(f"\n## #{r['position_id']} {r['setup']} ({r['ts'][:10]}) {result}\n"
                + (f"- Outcome: {r['outcome']}\n" if r.get("outcome") else "") + f"- Lesson L{r['id']}: {r['lesson']}\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="paperdesk")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("screen", "state", "mark", "report", "resume", "ingest"):
        sub.add_parser(name)
    sub.add_parser("watch").add_argument("--seconds", type=float, default=10)
    sub.add_parser("summary").add_argument("--every", type=int, default=0, help="repeat every N seconds (min 10)")
    sub.add_parser("web").add_argument("--port", type=int, default=8600)
    sub.add_parser("submit").add_argument("file", help="decision JSON file, or - for stdin")
    rv = sub.add_parser("review")
    rv.add_argument("position_id", type=int)
    rv.add_argument("--outcome", required=True)
    rv.add_argument("--lesson", required=True)
    ls = sub.add_parser("lesson", help="log a lesson on any trade")
    ls.add_argument("position_id", type=int)
    ls.add_argument("text")
    sub.add_parser("lessons")
    sub.add_parser("watchlist", help="build, or show, today's relative-volume list").add_argument("--show", action="store_true")
    sub.add_parser("history-needed", help="stocks whose 15-minute history for today is not stored")
    lh = sub.add_parser("load-history", help="store candles from a saved Kite historical reply file")
    lh.add_argument("file")
    lh.add_argument("--token", type=int, required=True)
    lh.add_argument("--interval", required=True)
    sub.add_parser("technicals", help="factors and pivots from stored Kite candles").add_argument("token", type=int)
    sub.add_parser("halt").add_argument("reason", nargs="?", default="halted by user")
    sub.add_parser("token", help="make sure a valid INDmoney token is cached; prints status, never the token")
    hs = sub.add_parser("history-sync", help="store INDmoney 15-minute history for the universe and NIFTY 50")
    hs.add_argument("--days", type=int, default=25)
    hs.add_argument("--interval", default="15minute")
    sub.add_parser("tickets", help="entry tickets waiting for the user, and recent decisions")
    sub.add_parser("approve", help="the user approved this ticket: re-check every rule and fill").add_argument("ticket", type=int)
    dc = sub.add_parser("decline", help="the user declined this ticket")
    dc.add_argument("ticket", type=int)
    dc.add_argument("reason", nargs="?", default="declined by user")
    sub.add_parser("collect", help="run the INDmoney live-price collector (one process; exits at --until)").add_argument(
        "--until", default="15:35")
    sub.add_parser("xcheck", help="compare Kite and INDmoney prices; halts entries on a large gap")
    auto = sub.add_parser("auto", help="one deterministic orb15 paper cycle; safe to run every minute")
    auto.add_argument("--approve-paper", action="store_true",
                      help="explicitly auto-approve paper tickets (engine rules still rechecked; no broker path)")
    sub.add_parser("funnel", help="count today's watchlist and entry rejection reasons")
    rv = sub.add_parser("rvol", help="read-only: how each symbol's relative volume was calculated at each build")
    rv.add_argument("--symbol", help="only this symbol, e.g. INFY")
    a = ap.parse_args(argv)
    if a.cmd == "collect":
        from .collector import run_collect
        return run_collect(open_desk, a.until)
    if a.cmd == "token":
        from .indmoney_auth import TokenError
        m = token_manager()
        try:
            m.token()
        except TokenError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(json.dumps({"ok": True, "source": m.last_source, "expires": m.status()["expires"]}, indent=1))
        return 0
    if a.cmd == "summary":
        desk, live = open_desk(), Feed()
        while True:
            print(summary_text(desk, live), flush=True)
            if not a.every:
                return 0
            time.sleep(max(10, a.every))
    if a.cmd == "watch":
        run_watcher(open_desk, Feed(), max(10, a.seconds))
    if a.cmd == "web":
        print(f"dashboard on http://127.0.0.1:{a.port}", flush=True)
        make_server(open_desk, a.port).serve_forever()

    desk = open_desk()
    try:
        if a.cmd == "screen":
            s = desk.screen()
            print(f"{s['time']}  {len(s['rows'])} liquid names\nsymbol       last    chg%  vsVWAP%  range  low      high     value_cr")
            for r in s["rows"]:
                print(f"{r['symbol']:<11}{r['last']:>8}{r['change_pct']:>7}{r['vs_vwap_pct']:>8}{r['range_pos'] or 0:>7}"
                      f"  {r['day_low']:<8} {r['day_high']:<8} {r['value_cr']}")
            return 0
        if a.cmd == "state":
            out = desk.state()
        elif a.cmd == "mark":
            out = desk.mark()
        elif a.cmd == "report":
            out = desk.report()
        elif a.cmd == "ingest":
            out = desk.ingest(json.load(sys.stdin))
        elif a.cmd == "submit":
            batch = json.loads(sys.stdin.read() if a.file == "-" else Path(a.file).read_text())
            if not str(batch.get("equity") or "").strip():
                raise ValueError("state the equity verdict (TRADE / HOLD / NO TRADE and why)")
            out = desk.submit(batch)
        elif a.cmd == "review":
            desk.review(a.position_id, a.outcome, a.lesson)
            append_journal(desk.lessons(1000), a.position_id)
            out = {"reviewed": a.position_id}
        elif a.cmd == "lesson":
            out = {"lesson_id": desk.add_lesson(a.position_id, a.text)}
            append_journal(desk.lessons(1000), a.position_id)
        elif a.cmd == "technicals":
            rows = lambda interval: [dict(r) for r in desk.db.execute(  # noqa: E731
                "SELECT ts, open, high, low, close FROM candles WHERE token=? AND interval=? ORDER BY ts", (a.token, interval))]
            out = technicals.summary(rows("15minute"), rows("day"))
        elif a.cmd == "watchlist":
            out = desk.watchlist() if a.show else desk.build_watchlist()
        elif a.cmd == "load-history":
            out = desk.ingest(json.loads(Path(a.file).read_text()),
                              {"mode": "historical", "instrument_token": a.token, "interval": a.interval})
            if not out["candles"]:
                raise ValueError("no candles found in that file")
        elif a.cmd == "history-sync":
            out = history_sync(desk, a.days, a.interval)
        elif a.cmd == "tickets":
            out = desk.tickets()
        elif a.cmd == "approve":
            out = desk.approve(a.ticket)
        elif a.cmd == "decline":
            out = desk.decline(a.ticket, a.reason)
        elif a.cmd == "xcheck":
            out = desk.xcheck()
        elif a.cmd == "auto":
            from .runner import auto_cycle
            out = auto_cycle(desk, approve_paper=a.approve_paper)
        elif a.cmd == "rvol":
            from .runner import rvol_report
            out = rvol_report(desk, a.symbol)
        elif a.cmd == "funnel":
            from .runner import funnel
            out = funnel(desk)
        elif a.cmd == "history-needed":
            out = desk.history_needed()
        elif a.cmd == "lessons":
            out = desk.lessons(1000)
        elif a.cmd == "halt":
            desk.halt(a.reason)
            out = {"halted": a.reason}
        else:
            desk.resume()
            out = {"halted": None}
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
