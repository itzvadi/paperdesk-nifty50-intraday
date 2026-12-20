"""Relative-volume (RVOL) calculation is explainable and consistent across the 09:31 build and the 10:30 refresh.

Synthetic data only. These tests pin the formula and the diagnostics; they do not change any threshold.
"""
import pytest

from paperdesk import watchlist as w
from paperdesk.runner import rvol_report
from tests.conftest import equity_quote
from tests.test_watchlist import NIFTY, TIGHT, TODAY, days_before, history, store


def assess(bars, **kw):
    return w.assess("INFY", bars, NIFTY, TIGHT, TODAY, **kw)


def test_rvol_uses_exactly_the_latest_14_valid_opening_candles():
    r = assess(history(sessions=20))  # 20 earlier sessions of 100k, today 300k
    d = r["rvol_diag"]
    assert r["rvol"] == 3.0 and d["rvol"] == 3.0
    assert d["hist_sessions"] == 14 and len(d["hist_volumes"]) == 14 and len(d["hist_dates"]) == 14
    assert d["hist_dates"] == sorted(d["hist_dates"]) and d["hist_dates"][-1] < TODAY.isoformat()
    assert d["hist_avg"] == 100_000 and d["open_volume"] == 300_000 and d["min_rvol"] == 1.5
    assert d["source"] == "15minute" and d["fallback"] is False and d["passes"] is True


def test_a_session_without_an_opening_candle_is_skipped_not_counted_as_zero():
    bars = history(sessions=15)
    gap = days_before(15)[3].isoformat()
    bars = [b for b in bars if not (b["ts"].startswith(gap) and b["ts"][11:16] == "09:15")]
    d = assess(bars)["rvol_diag"]
    assert d["rvol"] == 3.0 and d["hist_avg"] == 100_000  # a zero would have dragged the average down
    assert {"date": gap, "reason": "no 09:15 candle"} in d["skipped_sessions"]


def test_a_zero_volume_session_is_skipped_and_reported():
    bars = history(sessions=15)
    zero = days_before(15)[5].isoformat()
    for b in bars:
        if b["ts"].startswith(zero) and b["ts"][11:16] == "09:15":
            b["volume"] = 0
    d = assess(bars)["rvol_diag"]
    assert d["hist_avg"] == 100_000
    assert {"date": zero, "reason": "zero or missing volume"} in d["skipped_sessions"]


def test_a_duplicated_historical_candle_is_not_counted_twice():
    bars = history(sessions=15)
    first = next(b for b in bars if b["ts"][11:16] == "09:15" and not b["ts"].startswith(TODAY.isoformat()))
    big = {**first, "volume": 900_000}  # a second copy of the same candle must not add a session
    d = assess(bars + [big])["rvol_diag"]
    assert d["hist_sessions"] == 14 and d["hist_volumes"].count(900_000) <= 1


def test_all_zero_history_is_safe_not_a_division_error():
    bars = [{**b, "volume": 0} if b["ts"][11:16] == "09:15" and not b["ts"].startswith(TODAY.isoformat()) else b
            for b in history(sessions=15)]
    r = assess(bars)
    d = r["rvol_diag"]
    assert not r["passes"] and d["hist_sessions"] == 0 and d["hist_avg"] is None and d["rvol"] is None


def test_the_normal_threshold_is_unchanged():
    assert w.RULES["min_rvol"] == 1.5 and w.RULES["lookback"] == 14 and w.RULES["max_chase_r"] == 0.25
    assert assess(history(volume_today=140_000))["rvol_diag"]["min_rvol"] == 1.5
    assert not assess(history(volume_today=140_000))["passes"]


# ---- 1-minute fallback in the engine

def minute_rows(minutes, volume, token=408065):
    return [(token, "1minute", f"2026-12-01T09:{m:02d}:00+05:30", 1000 if m == 15 else 1001,
             1004 if m == 20 else 1002, 999 if m == 18 else 1000, 1003 if m == 29 else 1001, volume) for m in minutes]


def only_minutes(desk, clock, minutes, volume):
    """Today's 09:15 candle exists only as collector 1-minute bars."""
    past = [b for b in history(daily_range=32) if not b["ts"].startswith(TODAY.isoformat())]
    nifty_today = [b for b in NIFTY if b["ts"].startswith(TODAY.isoformat())][0]
    store(desk, clock, bars=past)
    desk.db.execute("DELETE FROM candles WHERE interval='15minute' AND ts LIKE '2026-12-01%'")
    desk.put_candles(minute_rows(minutes, volume) + [
        (256265, "1minute", f"2026-12-01T09:{m:02d}:00+05:30", nifty_today["open"], nifty_today["high"],
         nifty_today["low"], nifty_today["close"], 0) for m in range(15, 30)])
    return desk


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    return desk


def today_bar(desk):
    return next(b for b in desk._bars(408065) if b["ts"].startswith(TODAY.isoformat()))


def test_fifteen_minute_bars_equal_one_15m_candle(orb, clock):
    only_minutes(orb, clock, range(15, 30), 20_000)
    fallback = today_bar(orb)
    assert fallback["volume"] == 300_000 and fallback["minute_bars"] == 15 and fallback["fallback_1m"]
    r = w.assess("INFY", orb._bars(408065), NIFTY, TIGHT, TODAY)
    assert r["rvol"] == 3.0  # same RVOL as the stored-15-minute-candle case
    assert r["rvol_diag"]["source"] == "1minute_fallback" and r["rvol_diag"]["partial"] is False


def test_missing_first_minute_never_builds_a_fallback_candle(orb, clock):
    only_minutes(orb, clock, range(16, 30), 20_000)  # 09:15 bar absent: the opening auction volume would be lost
    assert not any(b["ts"].startswith(TODAY.isoformat()) for b in orb._bars(408065))


def test_fewer_than_ten_minute_bars_build_no_candle(orb, clock):
    only_minutes(orb, clock, range(15, 24), 20_000)  # 9 bars
    assert not any(b["ts"].startswith(TODAY.isoformat()) for b in orb._bars(408065))


def test_a_partial_fallback_candle_is_explicitly_identified(orb, clock):
    only_minutes(orb, clock, range(15, 27), 25_000)  # 12 of 15 bars
    bar_ = today_bar(orb)
    assert bar_["minute_bars"] == 12
    d = w.assess("INFY", orb._bars(408065), NIFTY, TIGHT, TODAY)["rvol_diag"]
    assert d["partial"] is True and d["minute_bars"] == 12
    assert d["min_rvol"] == 0.75  # the existing fallback threshold, unchanged


# ---- 09:31 versus 10:30 builds

def test_refresh_keeps_the_first_build_and_reports_a_source_change(orb, clock):
    only_minutes(orb, clock, range(15, 30), 20_000)
    first = orb.build_watchlist()
    assert first["rvol"]["rows"]["INFY"]["source"] == "1minute_fallback"
    # The 15-minute history lands before the refresh.
    for b in history(daily_range=32):
        if b["ts"].startswith(TODAY.isoformat()):
            orb.ingest({"data": [{"date": b["ts"], **{k: b[k] for k in ("open", "high", "low", "close", "volume")}}]},
                       {"mode": "historical", "instrument_token": 408065, "interval": "15minute"})
    clock.now = clock.now.replace(hour=10, minute=30)
    q = equity_quote(clock, 1002.9, 1003.1)
    q["instrument_token"] = 408065
    orb.ingest({"data": {"NSE:INFY": q}})
    second = orb.build_watchlist()
    assert second["builds"] == 2
    assert second["rvol_first"]["rows"]["INFY"]["source"] == "1minute_fallback"  # the original is not overwritten
    assert second["rvol"]["rows"]["INFY"]["source"] == "15minute"
    report = rvol_report(orb)
    row = next(x for x in report["comparison"] if x["symbol"] == "INFY")
    assert row["cause"] == "source_change" and row["source_first"] != row["source_latest"]
    assert row["rvol_first"] == row["rvol_latest"] == 3.0 and row["change"] == "unchanged"
    assert report["first_built_at"][11:16] == "09:31" and report["latest_built_at"][11:16] == "10:30"


def test_compare_classifies_pass_to_fail_and_missing_data():
    base = {"symbol": "A", "source": "15minute", "open_volume": 300_000, "hist_avg": 100_000, "rvol": 3.0,
            "min_rvol": 1.5, "passes": True}
    cases = [
        ({**base, "open_volume": 100_000, "rvol": 1.0, "passes": False}, "pass->fail", "data_update"),
        ({**base, "source": "1minute_fallback"}, "unchanged", "source_change"),
        (None, "unchanged", "missing_data"),
    ]
    for latest, change, cause in cases:
        out = w.compare_builds({"A": base}, {"A": latest} if latest else {})
        assert (out[0]["change"], out[0]["cause"]) == (change, cause), out
