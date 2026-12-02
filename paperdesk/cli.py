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
    return Path(os.environ.get("PAPERDESK_DATA") or Path.home() / "Library/Application Support/PaperDesk")


def open_desk() -> Desk:
    return Desk(data_dir(), tomllib.loads((ROOT / "config.toml").read_text()))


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
    a = ap.parse_args(argv)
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
            needed = ("fno", "equity") if desk.cfg["scope"]["fno"] else ("equity",)
            missing = [k for k in needed if not str(batch.get(k) or "").strip()]
            if missing:
                raise ValueError(f"state a verdict for every market; missing: {', '.join(missing)}")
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
