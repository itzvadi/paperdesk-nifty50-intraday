"""A ticket decision and its consequences are one durable fact: the fill and the 'filled' status commit together,
a decision that lost a race never overwrites the winner, and diagnostics are derived from those durable rows."""
import json

import pytest

from paperdesk.runner import auto_cycle, execution_events, funnel
from tests.test_execution_diag import break_quote, pending_ticket, second_desk
from tests.test_watchlist import store

DAY = "2026-12-01"


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    store(desk, clock)
    return desk


class Hooked:
    """Connection wrapper: run a callback just before the first statement that starts with a given prefix."""
    def __init__(self, real):
        self.real, self.before = real, {}

    def on(self, prefix, fn):
        self.before[prefix] = fn

    def execute(self, sql, *a):
        for prefix in [p for p in self.before if sql.strip().startswith(p)]:
            self.before.pop(prefix)()
        return self.real.execute(sql, *a)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def __enter__(self):
        return self.real.__enter__()

    def __exit__(self, *a):
        return self.real.__exit__(*a)


def state(desk):
    other = second_desk(desk)  # a separate connection sees only committed data
    return ([dict(r) for r in other.db.execute("SELECT id, status, underlying FROM positions")],
            [dict(r) for r in other.db.execute("SELECT id, status, result FROM tickets ORDER BY id")])


def other_times_out(orb, other, clock):
    def hook():
        clock.now = clock.now.replace(minute=45)
        other._expire_old()
        clock.now = clock.now.replace(minute=33)
    return hook


# ---- Fix 2: approval and fill are one transaction

def test_approval_commits_the_position_and_the_filled_ticket_together(orb, clock):
    ticket = pending_ticket(orb, clock)
    out = orb.approve(ticket)
    positions, tickets = state(orb)
    assert out["status"] == "filled" and out["ticket"] == ticket
    assert [p["status"] for p in positions] == ["open"]
    assert tickets[0]["status"] == "filled"
    assert json.loads(tickets[0]["result"])["position_id"] == positions[0]["id"] == out["position_id"]


def test_approval_that_loses_to_a_timeout_commits_no_position(orb, clock):
    ticket = pending_ticket(orb, clock)
    other = second_desk(orb)
    clock.now = clock.now.replace(minute=33)
    real = orb.db
    orb.db = Hooked(real)
    orb.db.on("INSERT INTO positions", other_times_out(orb, other, clock))  # the timeout lands right before our insert
    out = orb.approve(ticket)
    orb.db = real
    positions, tickets = state(orb)
    assert positions == []  # nothing is left open for a ticket that is not filled
    assert (tickets[0]["status"], tickets[0]["result"]) == ("expired", "approval window passed")
    assert out["status"] == "expired" and out["ticket"] == ticket


def test_a_failure_updating_the_ticket_rolls_back_the_position_insert(orb, clock):
    ticket = pending_ticket(orb, clock)
    real = orb.db
    orb.db = Hooked(real)

    def boom():
        raise RuntimeError("disk full")
    orb.db.on("UPDATE tickets SET status='filled'", boom)
    with pytest.raises(RuntimeError):
        orb.approve(ticket)
    orb.db = real
    assert not orb.db.in_transaction
    positions, tickets = state(orb)
    assert positions == [] and tickets[0]["status"] == "pending"  # neither half happened
    assert orb.approve(ticket)["status"] == "filled"  # and the approval can simply be retried
    positions, tickets = state(orb)
    assert len(positions) == 1 and tickets[0]["status"] == "filled"


def test_approving_twice_cannot_create_a_second_position(orb, clock):
    ticket = pending_ticket(orb, clock)
    assert orb.approve(ticket)["status"] == "filled"
    with pytest.raises(ValueError, match="already filled"):
        orb.approve(ticket)
    assert len(state(orb)[0]) == 1


def test_the_other_gates_still_refuse_and_a_refusal_never_fills(orb, clock):
    ticket = pending_ticket(orb, clock)
    orb.halt("operator stop")
    out = orb.approve(ticket)
    positions, tickets = state(orb)
    assert out["status"] == "rejected" and positions == []
    assert tickets[0]["status"] == "rejected" and tickets[0]["result"].startswith("halted")


# ---- a decision that lost the race never overwrites the winner

def test_a_losing_decide_cannot_overwrite_the_winning_status_or_result(orb, clock):
    ticket = pending_ticket(orb, clock)
    other = second_desk(orb)
    clock.now = clock.now.replace(minute=45)
    other._expire_old()
    won = state(orb)[1][0]
    assert (won["status"], won["result"]) == ("expired", "approval window passed")
    assert orb._decide(ticket, "rejected", "late rejection") is False
    assert orb._decide(ticket, "declined", "late decline") is False
    assert orb._decide(ticket, "filled", "{}") is False
    assert state(orb)[1][0] == won  # unchanged, whoever tries


def test_decline_after_a_timeout_is_refused_and_changes_nothing(orb, clock):
    ticket = pending_ticket(orb, clock)
    clock.now = clock.now.replace(minute=45)
    second_desk(orb)._expire_old()
    before = state(orb)[1][0]
    with pytest.raises(ValueError, match="already expired"):
        orb.decline(ticket, "too late")
    assert state(orb)[1][0] == before


def test_a_rejection_that_loses_to_a_timeout_keeps_the_timeout_as_the_outcome(orb, clock, monkeypatch):
    from paperdesk.engine import Reject
    ticket = pending_ticket(orb, clock)
    other = second_desk(orb)
    clock.now = clock.now.replace(minute=33)

    def reject_after_losing(decision, ticket=None):
        other_times_out(orb, other, clock)()
        raise Reject("halted: raced")
    monkeypatch.setattr(orb, "_open", reject_after_losing)
    out = orb.approve(ticket)
    monkeypatch.undo()
    assert out["status"] == "expired" and out["reasons"] == ["approval window passed"]
    assert state(orb)[1][0]["result"] == "approval window passed"
    assert [e["reason"] for e in execution_events(second_desk(orb), DAY)] == ["approval window passed"]  # one event


# ---- Fix 1: diagnostics are derived from durable rows, so they cannot interrupt or double

def test_a_failing_diagnostic_cannot_affect_a_fill_a_ticket_or_a_decision_record(orb, clock, monkeypatch):
    monkeypatch.setattr(orb, "count_signal", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    orb.cfg["approval"] = {"required": False, "timeout_minutes": 5}
    auto_cycle_no_count(orb, clock)
    item = orb.watchlist()["list"][0]
    batch = {"cycle_id": "mixed", "market_view": "m", "equity": "e", "decisions": [
        decision(item), decision(item, "NSE:TCS")]}  # one fill, one refusal in the same batch
    results = orb.submit(batch)
    assert [r["status"] for r in results] == ["filled", "rejected"]
    row = second_desk(orb).db.execute("SELECT results FROM decisions WHERE cycle_id='mixed'").fetchone()
    assert [r["status"] for r in json.loads(row["results"])] == ["filled", "rejected"]  # the audit row is complete
    assert len(state(orb)[0]) == 1


def decision(item, symbol="NSE:INFY"):
    return {"action": "open", "structure": "EQ", "symbol": symbol, "side": item["side"], "stop": item["stop"],
            "target": item["target"], "setup": "orb15", "rationale": "t", "invalidation": "t", "lessons_applied": []}


def auto_cycle_no_count(orb, clock):
    """Build the watchlist and put the quote through the range without the runner's counters."""
    orb.build_watchlist()
    break_quote(orb, clock)


def test_submit_refusals_are_derived_from_the_decision_audit_rows(orb, clock):
    orb.cfg["approval"] = {"required": False, "timeout_minutes": 5}
    auto_cycle_no_count(orb, clock)
    item = orb.watchlist()["list"][0]
    orb.submit({"cycle_id": "c1", "market_view": "m", "equity": "e", "decisions": [decision(item, "NSE:TCS")]})
    (event,) = execution_events(orb, DAY)
    assert (event["symbol"], event["source"]) == ("TCS", "decision")
    assert "not on today's watchlist" in event["reason"] and event["ts"] == "2026-12-01T09:31:00+05:30"
    sig = funnel(orb)["signals"]
    assert sig["execution_blocks"] == {"other_rejection": 1}
    assert sig["by_symbol"]["TCS"]["exec:other_rejection"] == {
        "n": 1, "last": "2026-12-01T09:31:00+05:30", "why": event["reason"]}


def test_approval_and_timeout_events_come_from_ticket_rows_with_the_right_time(orb, clock):
    ticket = pending_ticket(orb, clock)
    orb.halt("operator stop")
    clock.now = clock.now.replace(minute=33)
    orb.approve(ticket)
    (event,) = execution_events(orb, DAY)
    assert (event["symbol"], event["source"], event["ts"]) == ("INFY", "ticket", "2026-12-01T09:33:00+05:30")
    assert event["reason"].startswith("halted")


def test_an_event_is_counted_once_across_sources_and_repeated_reads(orb, clock):
    ticket = pending_ticket(orb, clock)  # decision result is 'pending', not 'rejected'
    clock.now = clock.now.replace(minute=45)
    for _ in range(3):
        funnel(orb)
        orb.tickets()
        funnel(second_desk(orb))
    events = execution_events(second_desk(orb), DAY)
    assert [(e["source"], e["reason"]) for e in events] == [("ticket", "approval window passed")]
    assert state(orb)[1][0]["id"] == ticket


def test_reading_diagnostics_never_changes_a_decision_row_or_a_position(orb, clock):
    auto_cycle(orb)
    break_quote(orb, clock)
    auto_cycle(orb)
    before = [list(map(tuple, (second_desk(orb).db.execute(f"SELECT * FROM {t}").fetchall()))) for t in ("positions", "decisions")]
    for _ in range(3):
        funnel(orb)
        execution_events(orb, DAY)
    after = [list(map(tuple, (second_desk(orb).db.execute(f"SELECT * FROM {t}").fetchall()))) for t in ("positions", "decisions")]
    assert before == after


def test_legacy_expired_tickets_without_a_result_are_still_identified(orb, clock):
    pending_ticket(orb, clock)
    orb.db.execute("UPDATE tickets SET status='expired', decided=?, result=NULL", (clock.now.isoformat(),))
    orb.db.commit()  # the way an older version recorded a timeout
    assert [e["reason"] for e in execution_events(orb, DAY)] == ["approval window passed"]
