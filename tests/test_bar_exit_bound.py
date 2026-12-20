"""A stored candle may close a position only if it is a real bar of the entry session: starting at or after the
entry, ending at or before that day's square-off, and not in the future. Anything else must not book a normal
stop or target (a late backfill after 15:15 or on a later day used to)."""
from datetime import datetime, timedelta

import pytest

from paperdesk.engine import IST
from tests.conftest import INFY, equity_quote

TOKEN = 408065


def at(day, hh, mm):
    return datetime(2026, 12, day, hh, mm, tzinfo=IST)


def open_long(desk, clock):
    """Open a long INFY paper position at the clock's current time, stop ~990 and target ~1020."""
    desk.cfg["selection"] = {"only_setup": None}
    q = equity_quote(clock, 999.9, 1000.0)
    q["instrument_token"] = TOKEN
    desk.ingest({"data": {INFY: q}})
    out = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [
        {"action": "open", "structure": "EQ", "symbol": INFY, "side": "BUY", "stop": 990.0, "target": 1020.0,
         "setup": "t", "rationale": "t", "invalidation": "t"}]})
    assert out[0]["status"] == "filled", out
    desk.db.execute("UPDATE quotes SET data=json_set(data,'$.token',?) WHERE symbol=?", (TOKEN, INFY))
    desk.db.commit()


@pytest.fixture
def held(desk, clock):
    """A long INFY paper position opened at 11:00 with stop ~990 and target ~1020; the clock is then 15:10."""
    open_long(desk, clock)
    clock.now = at(1, 15, 10)
    return desk


def bars(desk, *rows):
    desk.put_candles([(TOKEN, iv, ts.isoformat(), o, h, lo, c, 100) for iv, ts, o, h, lo, c in rows])


def result(desk, clock, when):
    clock.now = when
    desk._mark()
    row = desk.db.execute("SELECT status, exit_reason FROM positions").fetchone()
    return row["status"], row["exit_reason"]


def p(desk):
    return desk.db.execute("SELECT * FROM positions").fetchone()


# ---- must NOT book a normal exit

def test_a_candle_after_the_square_off_touching_the_stop_is_not_a_stop_exit(held, clock):
    bars(held, ("1minute", at(1, 15, 20), 995, 996, 985, 986))  # backfilled later; the position should have been out at 15:15
    status, reason = result(held, clock, at(1, 15, 40))
    assert (status, reason) != ("closed", "stop")
    assert reason in (None, "square_off_missed", "square_off")


def test_a_candle_starting_at_the_square_off_minute_does_not_count(held, clock):
    bars(held, ("1minute", at(1, 15, 15), 995, 996, 985, 986))  # ends 15:16, after the square-off
    assert result(held, clock, at(1, 15, 40))[1] != "stop"


def test_a_next_day_candle_touching_the_target_is_not_a_target_exit(held, clock):
    bars(held, ("15minute", at(2, 9, 15), 1015, 1025, 1014, 1024))
    assert result(held, clock, at(2, 9, 45))[1] != "target"  # not booked as a win while the next session is open
    status, reason = result(held, clock, at(2, 16, 0))
    assert (status, reason) == ("closed", "square_off_missed")  # no session was running: booked as missed, never as a target


def test_a_future_dated_candle_is_ignored(held, clock):
    bars(held, ("1minute", at(1, 11, 1) + timedelta(hours=2), 995, 996, 985, 986))  # 13:01, but it is only 11:05
    clock.now = at(1, 11, 5)
    held._mark()
    assert p(held)["status"] == "open"


def test_a_bar_that_started_before_the_entry_is_still_ignored(held, clock):
    bars(held, ("1minute", at(1, 10, 59), 995, 996, 985, 986))
    assert result(held, clock, at(1, 11, 5))[0] == "open"


# ---- must still book normally

def test_a_bar_ending_exactly_at_the_square_off_counts(held, clock):
    bars(held, ("15minute", at(1, 15, 0), 995, 996, 985, 986))  # 15:00-15:15
    assert result(held, clock, at(1, 15, 20)) == ("closed", "stop")


def test_the_last_one_minute_bar_before_the_square_off_counts(held, clock):
    bars(held, ("1minute", at(1, 15, 14), 1000, 1025, 999, 1024))  # 15:14-15:15
    assert result(held, clock, at(1, 15, 20)) == ("closed", "target")


def test_an_in_session_stop_is_booked_normally_at_the_stop(held, clock):
    bars(held, ("1minute", at(1, 12, 0), 995, 996, 985, 986))
    status, reason = result(held, clock, at(1, 12, 5))
    assert (status, reason) == ("closed", "stop")
    assert p(held)["exit"] <= 990.0  # at the stop, or worse

def test_an_in_session_target_is_booked_normally(held, clock):
    bars(held, ("5minute", at(1, 12, 0), 1005, 1025, 1004, 1024))
    assert result(held, clock, at(1, 12, 10)) == ("closed", "target")


def test_a_bar_touching_both_is_still_the_stop(held, clock):
    bars(held, ("1minute", at(1, 12, 0), 1000, 1025, 985, 1000))
    assert result(held, clock, at(1, 12, 5))[1] == "stop"


# ---- overlapping intervals are read in the order they ended

def test_a_shorter_bar_that_ended_first_decides_over_a_longer_bar_that_started_earlier(held, clock):
    """The 15-minute bar 12:00-12:15 touched the target; but the 1-minute bar 12:05-12:06 inside it touched the
    stop, so the stop happened first. Sorting by start time alone would book the target."""
    bars(held, ("15minute", at(1, 12, 0), 1000, 1025, 999, 1020),
         ("1minute", at(1, 12, 5), 995, 996, 985, 986))
    assert result(held, clock, at(1, 12, 20)) == ("closed", "stop")


def test_overlapping_bars_after_a_gap_pick_the_earliest_ending_touch(held, clock):
    bars(held, ("1minute", at(1, 12, 0), 1000, 1001, 999, 1000),            # quiet
         ("5minute", at(1, 13, 0), 1000, 1025, 999, 1022),                   # 13:00-13:05 target, after a gap
         ("1minute", at(1, 13, 1), 995, 996, 985, 986))                      # 13:01-13:02 stop inside it
    assert result(held, clock, at(1, 13, 30)) == ("closed", "stop")


def test_a_late_bar_never_beats_an_in_session_touch(held, clock):
    bars(held, ("1minute", at(1, 12, 0), 1005, 1025, 1004, 1024),            # target in session
         ("1minute", at(1, 15, 30), 995, 996, 985, 986))                     # stop, backfilled after the close
    assert result(held, clock, at(1, 15, 45)) == ("closed", "target")


# ---- a bar is evidence only once it has ENDED: an unfinished candle's high/low can still be extended

def test_an_unfinished_five_minute_bar_touching_the_stop_does_not_close(held, clock):
    bars(held, ("5minute", at(1, 12, 0), 995, 996, 985, 990))  # 12:00-12:05, looked at 12:03
    assert result(held, clock, at(1, 12, 3))[0] == "open"


def test_an_unfinished_fifteen_minute_bar_touching_the_target_does_not_close(held, clock):
    bars(held, ("15minute", at(1, 12, 0), 1005, 1025, 1004, 1024))  # 12:00-12:15, looked at 12:10
    assert result(held, clock, at(1, 12, 10))[0] == "open"


def test_an_unfinished_one_minute_bar_does_not_close_either(held, clock):
    bars(held, ("1minute", at(1, 12, 0), 995, 996, 985, 990))
    assert result(held, clock, at(1, 12, 0).replace(second=30))[0] == "open"


def test_the_same_bars_close_the_position_once_they_have_ended(held, clock):
    bars(held, ("5minute", at(1, 12, 0), 995, 996, 985, 990))
    assert result(held, clock, at(1, 12, 6)) == ("closed", "stop")


def test_a_completed_fifteen_minute_bar_triggers_the_target(held, clock):
    bars(held, ("15minute", at(1, 12, 0), 1005, 1025, 1004, 1024))
    assert result(held, clock, at(1, 12, 16)) == ("closed", "target")


def test_a_bar_ending_exactly_now_counts(held, clock):
    bars(held, ("5minute", at(1, 12, 0), 995, 996, 985, 990))
    assert result(held, clock, at(1, 12, 5)) == ("closed", "stop")  # now == bar end, to the second


def test_a_bar_ending_one_second_from_now_does_not_count(held, clock):
    bars(held, ("5minute", at(1, 12, 0), 995, 996, 985, 990))
    assert result(held, clock, at(1, 12, 4).replace(second=59))[0] == "open"


def test_an_unfinished_bar_does_not_hide_an_earlier_finished_touch(held, clock):
    bars(held, ("1minute", at(1, 12, 0), 995, 996, 985, 986),     # finished at 12:01: the stop
         ("15minute", at(1, 12, 0), 1005, 1025, 1004, 1024))      # unfinished at 12:10: would have been the target
    assert result(held, clock, at(1, 12, 10)) == ("closed", "stop")


# ---- the entry time keeps its sub-second part: a candle that started before the actual entry is not evidence

def test_a_candle_starting_fractionally_before_a_half_second_entry_cannot_close_the_position(desk, clock):
    clock.now = at(1, 12, 0).replace(microsecond=500_000)
    open_long(desk, clock)
    assert desk.db.execute("SELECT opened_at FROM positions").fetchone()[0].endswith("12:00:00.500000+05:30")
    bars(desk, ("1minute", at(1, 12, 0), 995, 996, 985, 986))  # 12:00:00-12:01:00 began half a second before the entry
    assert result(desk, clock, at(1, 12, 5))[0] == "open"


def test_the_next_candle_after_a_half_second_entry_does_close_it(desk, clock):
    clock.now = at(1, 12, 0).replace(microsecond=500_000)
    open_long(desk, clock)
    bars(desk, ("1minute", at(1, 12, 0), 995, 996, 985, 986),   # before the entry: ignored
         ("1minute", at(1, 12, 1), 995, 996, 985, 986))         # the first whole bar after it: counts
    assert result(desk, clock, at(1, 12, 5)) == ("closed", "stop")


def test_a_candle_starting_exactly_at_a_whole_second_entry_still_counts(desk, clock):
    clock.now = at(1, 12, 0)
    open_long(desk, clock)
    bars(desk, ("1minute", at(1, 12, 0), 995, 996, 985, 986))
    assert result(desk, clock, at(1, 12, 5)) == ("closed", "stop")  # start == entry is allowed, as before
