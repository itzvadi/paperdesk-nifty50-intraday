import json

from paperdesk import watch
from tests.test_equity import put, submit, trade


class Prices:
    """Stands in for the Yahoo feed."""

    def __init__(self, clock):
        self.clock, self.values, self.error = clock, {None: 25900.0, "INFY": 1000.0}, None

    def live(self, stock=None):
        ts = self.clock.now.replace(second=0, microsecond=0).isoformat()
        return {"price": self.values.get(stock), "error": self.error, "candles": [{"ts": ts}]}


def levels(desk, *prices):
    desk.submit({"cycle_id": f"l{prices}", "market_view": "v", "decisions": [],
                 "levels": [{"price": p, "label": "break"} for p in prices]})


def setup(desk, clock):
    put(desk, clock)
    submit(desk, trade())  # long INFY, stop 990, target 1030
    feed = Prices(clock)
    return feed, watch.Watcher(desk, feed)


def later(clock, seconds):
    from datetime import timedelta
    clock.now += timedelta(seconds=seconds)


def test_quiet_while_nothing_happens(desk, clock):
    _, w = setup(desk, clock)
    assert w.poll() == [] and w.poll() == []


def test_stop_and_target_alert_once_then_repeat_only_after_a_while(desk, clock):
    feed, w = setup(desk, clock)
    feed.values["INFY"] = 989.5
    first = w.poll()
    assert len(first) == 1 and "STOP" in first[0] and "INFY" in first[0]
    later(clock, 10)
    assert w.poll() == []
    later(clock, 120)
    assert "STOP" in w.poll()[0]
    feed.values["INFY"] = 1031
    assert "TARGET" in w.poll()[0]


def test_short_position_stop_is_above(desk, clock):
    put(desk, clock)
    submit(desk, trade(side="SELL", stop=1010, target=970))
    feed = Prices(clock)
    feed.values["INFY"] = 1011
    assert "STOP" in watch.Watcher(desk, feed).poll()[0]


def test_nifty_level_alerts_on_a_cross_not_on_every_poll(desk, clock):
    levels(desk, 25850)
    feed = Prices(clock)
    w = watch.Watcher(desk, feed)
    assert w.poll() == []                       # first price only sets the reference
    feed.values[None] = 25849
    out = w.poll()
    assert len(out) == 1 and "LEVEL" in out[0] and "25850" in out[0] and "down" in out[0]
    feed.values[None] = 25851
    assert w.poll() == []                       # flapping around the level stays quiet
    later(clock, 700)
    feed.values[None] = 25840
    assert "LEVEL" in w.poll()[0]


def test_feed_failure_and_recovery_are_announced(desk, clock):
    feed, w = setup(desk, clock)
    feed.error = "down"
    assert w.poll() == [] and w.poll() == []
    assert "FEED DOWN" in w.poll()[0]
    assert w.poll() == []
    feed.error = None
    assert "FEED BACK" in w.poll()[0]


def test_old_candles_count_as_a_dead_feed(desk, clock):
    feed, w = setup(desk, clock)
    feed.live = lambda stock=None: {"price": 989.0, "error": None, "candles": [{"ts": "2026-12-01T10:00:00+05:30"}]}
    out = [w.poll() for _ in range(3)]
    assert not any("STOP" in line for lines in out for line in lines)
    assert "FEED DOWN" in out[2][0]


def test_square_off_reminder_and_silence_outside_market_hours(desk, clock):
    feed, w = setup(desk, clock)
    clock.now = clock.now.replace(hour=15, minute=15)
    assert "SQUARE-OFF" in w.poll()[0]
    clock.now = clock.now.replace(hour=16)
    feed.values["INFY"] = 900
    assert w.poll() == []


def test_option_positions_are_declared_unwatched(desk, clock, feed):
    from tests.test_engine import buy_option
    feed(ce1=(99.9, 100.0))
    desk.submit({"cycle_id": "o1", "market_view": "v", "decisions": [buy_option()]})
    w = watch.Watcher(desk, Prices(clock))
    assert "NOT WATCHED" in w.poll()[0] and w.poll() == []


def test_watcher_never_changes_the_book_and_leaves_a_heartbeat(desk, clock):
    from paperdesk import web
    feed, w = setup(desk, clock)
    feed.values["INFY"] = 900
    before = desk.db.execute("SELECT status FROM positions").fetchall()[0]["status"]
    w.poll()
    assert before == desk.db.execute("SELECT status FROM positions").fetchone()["status"] == "open"
    assert json.loads((desk.dir / "watcher.json").read_text())["ts"].startswith("2026-12-01T11:00")
    assert web.snapshot(desk)["watcher_age_seconds"] == 0
