"""Gaps found in the 2026-12-03 review: fills the replay could not see, overnight holds, charges, lessons."""
import json
import re

import pytest

from paperdesk.costs import leg_cost
from tests.conftest import INFY, ROOT, equity_quote
from tests.test_equity import put, submit, trade

TOKEN = 408065


def quote(desk, clock, bid, ask):
    q = equity_quote(clock, bid, ask)
    q["instrument_token"] = TOKEN
    desk.ingest({"data": {INFY: q}})


def bar(desk, hhmm, o, h, low, c, interval="5minute"):
    row = {"date": f"2026-12-01T{hhmm}:00+05:30", "open": o, "high": h, "low": low, "close": c, "volume": 1}
    desk.ingest({"data": [row]}, {"mode": "historical", "instrument_token": TOKEN, "interval": interval})


@pytest.fixture
def long_open(desk, clock):
    quote(desk, clock, 999.9, 1000.0)
    assert submit(desk, trade())["status"] == "filled"  # entry 1000.20, stop 990, target 1030
    clock.now = clock.now.replace(minute=10)
    quote(desk, clock, 999.9, 1000.0)
    return desk


# ---------------------------------------------------------------- stops between cycles

def test_a_stop_touched_between_cycles_is_filled_even_if_price_came_back(long_open):
    bar(long_open, "11:05", 1000, 1001, 985, 999.5)
    c = long_open.mark()[0]
    assert c["reason"] == "stop" and c["exit"] == pytest.approx(989.505, abs=0.01) and c["net"] < 0


def test_a_bar_that_opens_through_the_stop_fills_at_its_open(long_open):
    bar(long_open, "11:05", 980, 981, 975, 979)
    assert long_open.mark()[0]["exit"] == pytest.approx(979.51, abs=0.01)


def test_a_bar_touching_stop_and_target_counts_as_the_stop(long_open):
    bar(long_open, "11:05", 1000, 1035, 985, 1000)
    assert long_open.mark()[0]["reason"] == "stop"


def test_a_target_touched_between_cycles_fills_at_the_target(long_open):
    bar(long_open, "11:05", 1000, 1031, 999, 1000)
    c = long_open.mark()[0]
    assert c["reason"] == "target" and c["exit"] == 1030


def test_bars_before_the_entry_are_ignored(long_open):
    bar(long_open, "10:55", 1000, 1001, 985, 999.5)
    assert long_open.mark() == []


def test_a_short_stop_is_checked_on_the_bar_high(desk, clock):
    quote(desk, clock, 999.9, 1000.0)
    assert submit(desk, trade(side="SELL", stop=1010, target=970))["status"] == "filled"
    clock.now = clock.now.replace(minute=10)
    quote(desk, clock, 999.9, 1000.0)
    bar(desk, "11:05", 1000, 1012, 999, 1000)
    c = desk.mark()[0]
    assert c["reason"] == "stop" and c["exit"] == pytest.approx(1010.505, abs=0.01)


def test_state_names_the_token_so_the_loop_can_fetch_candles(long_open):
    assert long_open.state()["positions"][0]["token"] == TOKEN


# ---------------------------------------------------------------- square-off outside a live session

def test_a_missed_square_off_books_at_the_last_known_quote_and_is_not_counted_as_edge(long_open, clock):
    clock.now = clock.now.replace(hour=15, minute=40)  # nobody marked; the quote is hours old
    c = long_open.mark()[0]
    assert c["reason"] == "square_off_missed" and c["exit"] == pytest.approx(999.9 * 0.9995, abs=0.01)
    rep = long_open.report()
    assert rep["trades"] == 0 and rep["missed_square_offs"] == 1 and rep["system_tests"] == 0


def test_a_position_is_not_closed_early_on_a_stale_quote_while_the_market_is_open(long_open, clock):
    clock.now = clock.now.replace(hour=15, minute=20)
    assert long_open.mark() == []


def test_an_overnight_position_is_closed_before_the_next_open_without_a_new_price(long_open, clock):
    clock.now = clock.now.replace(day=2, hour=8, minute=0)
    assert long_open.mark()[0]["reason"] == "square_off_missed"


# ---------------------------------------------------------------- holidays

def test_exchange_holidays_block_entries(desk, clock, cfg):
    cfg["market"]["holidays"] = ["2026-12-01"]
    put(desk, clock)
    assert "market closed" in submit(desk, trade())["reasons"][0]


# ---------------------------------------------------------------- charges at the final size

def test_risk_includes_charges_at_the_size_actually_traded(desk, clock, cfg):
    cfg["risk"]["risk_per_trade_pct"] = 0.02  # budget 200: a small position, where the brokerage cap no longer applies
    put(desk, clock)
    r = submit(desk, trade(stop=985, target=1030))
    assert r["status"] == "filled" and r["qty"] < 30, r
    qty, entry = r["qty"], r["entry"]
    per_share = (leg_cost("EQ", "BUY", qty, entry) + leg_cost("EQ", "SELL", qty, 985)) / qty
    loss = entry - 985 * 0.9995
    assert r["risk"] == pytest.approx(qty * (loss + per_share), abs=0.05) and r["risk"] <= 200


# ---------------------------------------------------------------- lessons

def lose_once(desk, clock):
    quote(desk, clock, 999.9, 1000.0)
    submit(desk, trade())
    quote(desk, clock, 979, 979.1)
    desk.mark()


def test_reviewing_a_trade_again_replaces_its_lesson_instead_of_adding_one(desk, clock):
    lose_once(desk, clock)
    desk.review(1, "stopped", "first thought")
    desk.review(1, "stopped", "better thought")
    assert [x["lesson"] for x in desk.lessons()] == ["better thought"]


def test_required_lessons_are_capped_to_the_newest_five_on_a_setup_and_three_overall(desk, clock):
    put(desk, clock)
    submit(desk, trade())
    for i in range(7):
        desk.add_lesson(1, f"orb {i}")
    for i in range(2):
        desk.add_lesson(1, f"late {i}")
    desk.db.execute("UPDATE lessons SET setup='other' WHERE lesson LIKE 'late%'")
    desk.db.commit()
    # setup lessons 3..7 (the five newest), plus the three newest overall: orb 6, late 0, late 1
    assert [x["lesson"] for x in desk.required_lessons("orb")] == [f"orb {i}" for i in range(2, 7)] + ["late 0", "late 1"]


# ---------------------------------------------------------------- permissions the skills rely on

def test_every_command_the_skills_run_is_allowed_without_a_prompt():
    allow = json.loads((ROOT / ".claude/settings.json").read_text())["permissions"]["allow"]
    used = set()
    for skill in ("trade-loop", "eod"):
        used |= set(re.findall(r"\.venv/bin/paperdesk ([a-z-]+)", (ROOT / f".claude/skills/{skill}/SKILL.md").read_text()))
    prompting = {"watch", "web", "approve", "decline"}  # approve/decline deliberately prompt: the user's word is the gate
    missing = sorted(c for c in used - prompting if not any(a.startswith(f"Bash(.venv/bin/paperdesk {c}") for a in allow))
    assert not missing, f"not in the allow list: {missing}"
