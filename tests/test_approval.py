import json
from datetime import timedelta

import pytest

from tests.conftest import INFY
from tests.test_equity import put, trade


@pytest.fixture(autouse=True)
def _ask(desk):
    desk.cfg["approval"] = {"required": True, "timeout_minutes": 5}


def propose(desk, d=None, cycle="c1"):
    return desk.submit({"cycle_id": cycle, "market_view": "v", "decisions": [d or trade()]})[0]


def positions(desk):
    return desk.db.execute("SELECT COUNT(*) FROM positions").fetchone()[0]


def test_entry_becomes_a_pending_ticket_not_a_fill(desk, clock):
    put(desk, clock)
    r = propose(desk)
    assert r["status"] == "pending" and r["ticket"] == 1
    assert set(r["preview"]) == {"qty", "entry", "stop", "target", "risk"} and r["preview"]["qty"] > 0
    assert positions(desk) == 0


def test_a_rule_failure_is_rejected_straight_away(desk, clock):
    put(desk, clock)
    desk.halt("x")
    assert propose(desk)["status"] == "rejected"
    assert desk.tickets() == []


def test_approve_fills_at_the_price_at_approval_time(desk, clock):
    put(desk, clock)
    t = propose(desk, trade(target=1040))["ticket"]  # wide enough that reward:risk still clears 1.5 at the later, higher price
    clock.now += timedelta(minutes=2)
    put(desk, clock, bid=1004.9, ask=1005.0)
    r = desk.approve(t)
    assert r["status"] == "filled" and r["entry"] == pytest.approx(1005.0 * 1.0005, abs=0.01), r
    assert desk.tickets()[0]["status"] == "filled" and positions(desk) == 1


def test_approve_rechecks_rules(desk, clock):
    put(desk, clock)
    t = propose(desk)["ticket"]
    desk.halt("changed my mind")
    r = desk.approve(t)
    assert r["status"] == "rejected" and "halt" in r["reasons"][0] and positions(desk) == 0


def test_approve_rechecks_the_orb15_cutoff(desk, clock):
    put(desk, clock)
    day = clock.now.date().isoformat()
    item = {"symbol": "INFY", "side": "BUY", "or_high": 999.0, "or_low": 980.0, "stop": 990.0, "target": 1030.0}
    desk.db.execute("INSERT INTO watchlists VALUES(?,?,?,?)", (day, clock.now.isoformat(), 1, json.dumps({"list": [item]})))
    desk.db.commit()
    t = propose(desk, trade(setup="orb15"))
    assert t["status"] == "pending", t
    clock.now = clock.now.replace(hour=11, minute=31)
    desk.cfg["approval"]["timeout_minutes"] = 60
    put(desk, clock)
    r = desk.approve(t["ticket"])
    assert r["status"] == "rejected" and "orb15" in r["reasons"][0]


def test_ticket_expires_after_timeout(desk, clock):
    put(desk, clock)
    t = propose(desk)["ticket"]
    clock.now += timedelta(minutes=6)
    put(desk, clock)
    assert desk.approve(t)["status"] == "expired"
    assert desk.tickets()[0]["status"] == "expired" and positions(desk) == 0


def test_decline_records_reason_and_never_fills(desk, clock):
    put(desk, clock)
    t = propose(desk)["ticket"]
    assert desk.decline(t, "not convinced")["status"] == "declined"
    row = desk.tickets()[0]
    assert row["status"] == "declined" and row["result"] == "not convinced"
    with pytest.raises(ValueError):
        desk.approve(t)
    assert positions(desk) == 0


def test_a_decided_ticket_cannot_be_approved_twice(desk, clock):
    put(desk, clock)
    t = propose(desk)["ticket"]
    desk.approve(t)
    with pytest.raises(ValueError, match="already"):
        desk.approve(t)
    assert positions(desk) == 1


def test_closes_are_not_ticketed(desk, clock):
    put(desk, clock)
    desk.cfg["approval"]["required"] = False
    propose(desk)
    desk.cfg["approval"]["required"] = True
    r = desk.submit({"cycle_id": "c2", "market_view": "v", "decisions": [{"action": "close", "position_id": 1, "reason": "x"}]})[0]
    assert r["status"] == "closed" and desk.tickets() == []


def test_unknown_ticket_is_an_error(desk):
    with pytest.raises(ValueError, match="no ticket"):
        desk.approve(99)


def test_symbols_in_ticket_use_infy(desk, clock):
    put(desk, clock)
    desk.approve(propose(desk)["ticket"])
    assert INFY in desk.db.execute("SELECT legs FROM positions").fetchone()["legs"]
