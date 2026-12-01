import pytest

from tests.test_engine import buy_option, lose_once, reasons, submit


def test_a_lesson_can_be_logged_on_an_open_trade_and_is_stored_in_the_database(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    lid = desk.add_lesson(1, "bought inside a range")
    row = desk.db.execute("SELECT position_id, setup, stage, lesson FROM lessons WHERE id=?", (lid,)).fetchone()
    assert tuple(row) == (1, "breakout", "open", "bought inside a range")


def test_lesson_for_unknown_trade_or_empty_text_is_refused(desk):
    for args in ((99, "x"), (1, " ")):
        with pytest.raises(ValueError):
            desk.add_lesson(*args)


def test_review_after_close_also_lands_in_the_lessons_table(desk, feed):
    lose_once(desk, feed, "c1")
    desk.review(1, "stopped", "wait for the close")
    assert [(x["position_id"], x["stage"], x["lesson"]) for x in desk.lessons()] == [(1, "closed", "wait for the close")]


def test_a_new_entry_must_cite_the_lessons_in_the_database(desk, feed):
    lose_once(desk, feed, "c1")
    desk.review(1, "stopped", "wait for the close")
    feed(ce1=(99.9, 100.0))
    r = submit(desk, buy_option(), cycle="c2")
    assert r[0]["status"] == "rejected" and "L1" in reasons(r) and "wait for the close" in reasons(r)
    r = submit(desk, buy_option(lessons_applied=["L99: made up"]), cycle="c3")
    assert r[0]["status"] == "rejected"
    r = submit(desk, buy_option(lessons_applied=["L1: this time the 15m candle has closed above"]), cycle="c4")
    assert r[0]["status"] == "filled", r


def test_same_setup_lessons_are_required_even_when_they_are_old(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    first = desk.add_lesson(1, "breakout lesson")
    desk.db.execute("UPDATE lessons SET setup='trend' WHERE id=?", (first,))
    for i in range(4):
        desk.add_lesson(1, f"other {i}")
    desk.db.execute("UPDATE lessons SET setup='other' WHERE id>?", (first,))
    desk.db.commit()
    assert [x["id"] for x in desk.required_lessons("trend")] == [first, 3, 4, 5]
