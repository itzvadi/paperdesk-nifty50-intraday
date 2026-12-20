import pytest

from paperdesk import web
from tests.test_engine import submit
from tests.test_equity import trade


def open_trade(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())


def test_position_book_lists_the_stock_and_totals_match_day_pnl(desk, feed):
    open_trade(desk, feed)
    feed(infy=(1010, 1010.1))
    s = web.snapshot(desk)
    rows = s["book"]
    assert [(r["instrument"], r["qty"], r["open"]) for r in rows] == [("INFY", 199, True)]
    assert all(r["product"] == "MIS" and r["avg"] and r["ltp"] for r in rows)
    assert sum(r["pnl"] for r in rows) - s["book_charges"] == pytest.approx(s["day_pnl"], abs=0.02)


def test_closed_position_keeps_its_exit_price_and_shows_zero_quantity(desk, feed):
    open_trade(desk, feed)
    feed(infy=(1010, 1010.1))
    submit(desk, {"action": "close", "position_id": 1, "reason": "done"}, cycle="c2")
    s = web.snapshot(desk)
    assert [(r["qty"], r["open"]) for r in s["book"]] == [(0, False)]
    assert s["book"][0]["exit"] == pytest.approx(1010 * 0.9995, abs=0.01)
    assert sum(r["pnl"] for r in s["book"]) - s["book_charges"] == pytest.approx(s["day_pnl"], abs=0.02)


def test_tradebook_has_one_row_per_fill(desk, feed):
    open_trade(desk, feed)
    assert [(f["side"], f["instrument"]) for f in web.snapshot(desk)["fills"]] == [("BUY", "INFY")]
    submit(desk, {"action": "close", "position_id": 1, "reason": "done"}, cycle="c2")
    fills = web.snapshot(desk)["fills"]
    assert len(fills) == 2 and sorted(f["side"] for f in fills) == ["BUY", "SELL"]
