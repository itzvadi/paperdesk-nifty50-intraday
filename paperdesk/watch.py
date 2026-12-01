"""Free price watcher: polls the Yahoo feed and prints one line when something needs a look.

It only raises alerts. It never fills, closes or edits anything; every action still goes through a
trade cycle that prices from Kite. Yahoo is unofficial, so a dead or stale feed is announced.
"""
import json
import time
from datetime import datetime
from datetime import time as clock_time

LOOK = "Run a trade-loop cycle now: re-price on Kite, then mark."
REPEAT_SECONDS = 120        # a stop or target still breached
LEVEL_COOLDOWN = 600        # stops flapping around a NIFTY level
MAX_CANDLE_AGE = 420        # five-minute candle start plus slack
FAILS_BEFORE_ALARM = 3


class Watcher:
    def __init__(self, desk, feed):
        self.desk, self.feed = desk, feed
        self.sent: dict[str, datetime] = {}
        self.last_nifty: float | None = None
        self.fails = 0
        self.down = False

    def _once(self, out: list, key: str, line: str, every: float = float("inf")):
        now = self.desk.now()
        if key not in self.sent or (now - self.sent[key]).total_seconds() >= every:
            self.sent[key] = now
            out.append(f"{now:%H:%M:%S} {line}")

    def _price(self, stock: str | None = None) -> float | None:
        data = self.feed.live(stock)
        if data.get("error") or not data.get("candles") or data.get("price") is None:
            return None
        age = (self.desk.now() - datetime.fromisoformat(data["candles"][-1]["ts"])).total_seconds()
        return data["price"] if age <= MAX_CANDLE_AGE else None

    def poll(self) -> list[str]:
        now = self.desk.now()
        (self.desk.dir / "watcher.json").write_text(json.dumps({"ts": now.isoformat()}))
        if now.weekday() >= 5 or not clock_time(9, 15) <= now.time() <= clock_time(15, 30):
            return []
        out: list[str] = []
        positions = self.desk._open_rows()
        square_off = clock_time.fromisoformat(self.desk.cfg["market"]["square_off"])
        if now.time() >= square_off and any(p["horizon"] == "intraday" for p in positions):
            self._once(out, f"squareoff{now.date()}", f"SQUARE-OFF time with intraday positions open. {LOOK}", REPEAT_SECONDS)

        nifty = self._price()
        ok = nifty is not None
        if ok:
            row = self.desk.db.execute("SELECT payload FROM decisions ORDER BY ts DESC, rowid DESC LIMIT 1").fetchone()
            for level in json.loads(row["payload"]).get("levels", []) if row else []:
                price, prev = level["price"], self.last_nifty
                if prev is not None and (prev < price <= nifty or prev > price >= nifty):
                    way = "up" if nifty >= price else "down"
                    self._once(out, f"level{price}", f"LEVEL NIFTY crossed {price:g} {way}, now {nifty} ({level['label']}). "
                               f"A touch is not a candle close: check before acting. {LOOK}", LEVEL_COOLDOWN)
            self.last_nifty = nifty

        for p in positions:
            if p["structure"] != "EQ":
                self._once(out, f"unwatched{p['id']}", f"NOT WATCHED: position {p['id']} is F&O; its premium stop and "
                           "target are only checked by the trade cycle.")
                continue
            price = self._price(p["underlying"])
            if price is None:
                ok = False
                continue
            sign = json.loads(p["legs"])[0]["sign"]
            for hit, kind, level in ((sign * (price - p["stop"]) <= 0, "STOP", p["stop"]),
                                     (sign * (price - p["target"]) >= 0, "TARGET", p["target"])):
                if hit:
                    self._once(out, f"{kind}{p['id']}", f"{kind} touched: {p['underlying']} {price} vs {level:g} "
                               f"(position {p['id']}). {LOOK}", REPEAT_SECONDS)

        self.fails = 0 if ok else self.fails + 1
        if self.fails >= FAILS_BEFORE_ALARM and not self.down:
            self.down = True
            out.append(f"{now:%H:%M:%S} FEED DOWN or stale: the watcher is blind. Rely on the 10 minute cycle.")
        elif ok and self.down:
            self.down = False
            out.append(f"{now:%H:%M:%S} FEED BACK: watching again.")
        return out


def run(open_desk, feed, seconds: float = 10) -> None:
    watcher = Watcher(open_desk(), feed)
    print(f"watcher started, polling every {seconds:g}s", flush=True)
    while True:
        try:
            for line in watcher.poll():
                print(line, flush=True)
        except Exception as e:  # noqa: BLE001 - never die quietly
            print(f"WATCHER ERROR {type(e).__name__}: {e}", flush=True)
        time.sleep(seconds)
