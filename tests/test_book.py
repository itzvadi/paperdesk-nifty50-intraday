import pytest

from paperdesk import web
from tests.test_engine import CE1, CE2, spread, submit


def open_spread(desk, feed):
    feed(ce1=(99.9, 100.0), ce2=(40.0, 40.05))
    submit(desk, spread())


def test_position_book_lists_every_leg_and_totals_match_day_pnl(desk, feed):
    open_spread(desk, feed)
    feed(ce1=(110, 110.1), ce2=(42.0, 42.05))
    s = web.snapshot(desk)
    rows = s["book"]
    assert [(r["instrument"], r["qty"] > 0, r["open"]) for r in rows] == [(CE1[4:], True, True), (CE2[4:], False, True)]
    assert all(r["product"] == "MIS" and r["avg"] and r["ltp"] for r in rows)
    assert sum(r["pnl"] for r in rows) - s["book_charges"] == pytest.approx(s["day_pnl"], abs=0.02)


def test_closed_legs_keep_their_exit_prices_and_show_zero_quantity(desk, feed):
    open_spread(desk, feed)
    feed(ce1=(110, 110.1), ce2=(42.0, 42.05))
    submit(desk, {"action": "close", "position_id": 1, "reason": "done"}, cycle="c2")
    s = web.snapshot(desk)
    assert [(r["qty"], r["open"]) for r in s["book"]] == [(0, False), (0, False)]
    assert s["book"][0]["exit"] == pytest.approx(109.89) and s["book"][1]["exit"] == pytest.approx(42.09, abs=0.01)
    assert sum(r["pnl"] for r in s["book"]) - s["book_charges"] == pytest.approx(s["day_pnl"], abs=0.02)


def test_tradebook_has_one_row_per_fill(desk, feed):
    open_spread(desk, feed)
    assert [(f["side"], f["instrument"]) for f in web.snapshot(desk)["fills"]] == [("BUY", CE1[4:]), ("SELL", CE2[4:])]
    submit(desk, {"action": "close", "position_id": 1, "reason": "done"}, cycle="c2")
    fills = web.snapshot(desk)["fills"]
    assert len(fills) == 4 and sorted(f["side"] for f in fills) == ["BUY", "BUY", "SELL", "SELL"]
