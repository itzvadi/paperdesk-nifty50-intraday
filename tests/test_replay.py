from paperdesk import replay


def bar(hhmm, o, h, lo, c, day="2026-06-01"):
    return {"ts": f"{day}T{hhmm}:00+05:30", "open": o, "high": h, "low": lo, "close": c, "volume": 1000}


PLAN = {"side": "BUY", "or_high": 100.0, "or_low": 99.0, "stop": 99.0, "target": 102.0}
BARS = lambda *x: list(x)  # noqa: E731


def run(bars, **kw):
    return replay.simulate(PLAN, bars, **{"slip": 0.0, "target_r": 2.0, "cutoff": "11:30", "capital": 1_000_000, **kw})


def test_target_is_hit_after_a_break():
    t = run(BARS(bar("09:30", 100, 100.5, 99.8, 100.4), bar("09:45", 100.4, 102.5, 100.3, 102.2)))
    assert t["why"] == "target" and t["r"] > 1.8


def test_stop_wins_when_one_bar_touches_both():
    t = run(BARS(bar("09:30", 100, 100.5, 99.8, 100.4), bar("09:45", 100.4, 103, 98.5, 101)))
    assert t["why"] == "stop" and t["r"] < -1


def test_no_target_holds_to_square_off():
    bars = [bar("09:30", 100, 100.5, 99.8, 100.4), bar("12:00", 100.4, 103, 100.2, 102.9), bar("15:15", 102.5, 102.6, 102, 102.2)]
    t = run(bars, target_r=None)
    assert t["why"] == "square_off" and 2 < t["r"] < 2.5


def test_break_after_cutoff_is_not_taken():
    assert run(BARS(bar("10:15", 100, 101, 99.8, 100.8)), cutoff="10:00") is None
    assert run(BARS(bar("10:15", 100, 101, 99.8, 100.8)), cutoff="11:30") is not None


def test_slippage_and_charges_reduce_the_result():
    bars = BARS(bar("09:30", 100, 100.5, 99.8, 100.4), bar("09:45", 100.4, 102.5, 100.3, 102.2))
    assert run(bars, slip=0.001)["r"] < run(bars)["r"]


def test_summary_reports_t_statistic_and_each_year():
    rows = [{"r": 0.5, "net": 5, "day": "2025-12-01", "why": "target"}, {"r": -0.2, "net": -2, "day": "2025-12-02", "why": "stop"},
            {"r": 0.4, "net": 4, "day": "2026-01-02", "why": "target"}]
    s = replay.summarise(rows)
    assert s["trades"] == 3 and set(s["by_year"]) == {"2025", "2026"} and "t" in s


def test_confirmed_entry_waits_for_a_close_beyond_the_range_and_fills_at_the_next_open():
    bars = [bar("09:30", 100, 100.6, 99.8, 99.9), bar("09:45", 99.9, 100.8, 99.9, 100.5), bar("10:00", 100.6, 102.5, 100.4, 102.2)]
    t = run(bars, confirm=True)
    assert t["at"] == "10:00" and t["why"] == "target"
    assert run(bars[:2], confirm=True) is None


def test_gap_fade_enters_at_the_next_open_and_targets_the_previous_close():
    plan = {"side": "SELL", "entry": 102.0, "stop": 103.0, "target": 100.0}
    hit = replay.fade([bar("09:30", 102, 102.5, 101, 101.2), bar("09:45", 101.2, 101.5, 99.8, 100.1)], plan, 0.0, 1_000_000)
    assert hit["why"] == "target" and hit["r"] > 1.8
    stopped = replay.fade([bar("09:30", 102, 103.5, 101.8, 103.2)], plan, 0.0, 1_000_000)
    assert stopped["why"] == "stop" and stopped["r"] < -1


def test_gap_is_open_against_the_previous_close():
    days = {"2026-06-01": [bar("15:15", 100, 101, 99, 100, "2026-06-01")], "2026-06-02": [bar("09:15", 102, 103, 101.5, 102.5, "2026-06-02")]}
    assert replay.gap(days, "2026-06-02") == 2.0
