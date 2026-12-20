"""Execution-side rejections reach the persistent funnel, once each, in structured categories."""
import pytest

from paperdesk.engine import execution_category
from paperdesk.runner import auto_cycle, funnel
from tests.conftest import equity_quote
from tests.test_runner import break_quote
from tests.test_watchlist import store


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    store(desk, clock)
    return desk


@pytest.mark.parametrize("reason,category", [
    ("no real order book for NSE:INFY: the feed has no bid/ask, and the collector only fetches it", "no_real_book"),
    ("stale quote for NSE:INFY (as of 2026-12-01T09:00:00+05:30)", "stale_quote"),
    ("no quote for NSE:INFY (use mode=quote)", "no_quote"),
    ("spread 0.080% is over the list's 0.05%", "spread_rejection"),
    ("illiquid: NSE:INFY book is one-sided or too wide", "spread_rejection"),
    ("traded value 3 cr today is below 10 cr", "traded_value_rejection"),
    ("daily loss limit reached (-30000)", "daily_loss_limit"),
    ("weekly loss limit reached (-60000)", "weekly_loss_limit"),
    ("max 3 open positions", "position_limit"),
    ("max 3 entries per day", "position_limit"),
    ("3 orb15 entries already today", "position_limit"),
    ("review the closed trade(s) first and record the lesson", "unreviewed_trade"),
    ("stop 996 is on the wrong side of the current price 995", "invalid_stop"),
    ("orb15 uses the list's levels: stop 996, target 1020", "invalid_levels"),
    ("reward:risk after charges is below 1.5", "invalid_levels"),
    ("charges 2.00 a share are too large against a stop of 3.00", "invalid_levels"),
    ("chasing: 3.00 beyond the 1004 break is over 0.25R of the list's stop", "chase_limit"),
    ("halted: test", "halted"),
    ("market closed for new entries (09:15-14:45 IST, weekdays)", "market_closed"),
    ("approval window passed", "approval_expired"),
    ("something the engine never said", "other_rejection"),
])
def test_categories_match_the_engines_real_messages(reason, category):
    assert execution_category(reason) == category


def blocks(desk):
    return funnel(desk)["signals"]["execution_blocks"]


def test_no_real_book_is_persisted_and_each_retry_is_its_own_observation(orb, clock):
    auto_cycle(orb)  # builds the watchlist; range not yet broken
    break_quote(orb, clock)
    orb.cfg["data"] = {"source": "indmoney"}  # the stored quote has no real order book (book != "real")
    first = auto_cycle(orb)
    assert first["submitted"][0]["status"] == "rejected"
    assert blocks(orb) == {"no_real_book": 1}
    auto_cycle(orb)  # a desk-side rejection may be retried next minute: a second, separate rejection
    sig = funnel(orb)["signals"]
    assert sig["execution_blocks"] == {"no_real_book": 2}
    assert sig["breakout_observations"] == 2 and sig["unique_breakouts"] == 1
    assert sig["by_symbol"]["INFY"]["exec:no_real_book"]["n"] == 2
    assert "no real order book" in sig["by_symbol"]["INFY"]["exec:no_real_book"]["why"]


def test_daily_loss_limit_and_position_limit(orb, clock):
    orb.cfg["risk"]["daily_loss_limit_pct"] = 0.0  # test config only: day P&L 0 <= 0
    auto_cycle(orb)
    break_quote(orb, clock)
    auto_cycle(orb)
    assert blocks(orb) == {"daily_loss_limit": 1}
    orb.cfg["risk"]["daily_loss_limit_pct"] = 3.0
    orb.cfg["risk"]["max_positions"] = 0
    auto_cycle(orb)
    assert blocks(orb) == {"daily_loss_limit": 1, "position_limit": 1}


def test_paper_approval_rejection_is_counted_once(orb, clock):
    orb.cfg["approval"] = {"required": True, "timeout_minutes": 5}
    auto_cycle(orb)
    break_quote(orb, clock)
    pending = auto_cycle(orb)["submitted"][0]
    assert pending["status"] == "pending" and blocks(orb) == {}
    orb.halt("operator stop")
    rejected = orb.approve(pending["ticket"])
    assert rejected["status"] == "rejected"
    sig = funnel(orb)["signals"]
    assert sig["execution_blocks"] == {"halted": 1}
    assert funnel(orb)["tickets"] == {"rejected": 1}


def test_an_expired_ticket_is_counted_once(orb, clock):
    orb.cfg["approval"] = {"required": True, "timeout_minutes": 5}
    auto_cycle(orb)
    break_quote(orb, clock)
    auto_cycle(orb)
    clock.now = clock.now.replace(minute=45)
    funnel(orb)
    funnel(orb)  # expiring is idempotent; reading twice must not count twice
    assert blocks(orb) == {"approval_expired": 1}


def test_a_filled_trade_records_no_block(orb, clock):
    auto_cycle(orb)
    break_quote(orb, clock)
    assert auto_cycle(orb)["submitted"][0]["status"] == "filled"
    assert blocks(orb) == {}


def test_funnel_separates_inactivity_feed_problems_and_execution_blocks(orb, clock):
    auto_cycle(orb)
    auto_cycle(orb)  # two valid quotes, range not broken: market inactivity
    clock.now = clock.now.replace(minute=50)
    auto_cycle(orb)  # stale quote: a feed problem
    classes = funnel(orb)["signals"]["classes"]
    assert classes == {"market_inactivity": 2, "feed_problems": 1, "execution_blocks": 0}


def test_legacy_counters_are_unchanged(orb, clock):
    auto_cycle(orb)
    orb.ingest({"data": {"NSE:INFY": equity_quote(clock, 1006.4, 1006.5)}})
    out = auto_cycle(orb)["funnel"]
    assert out["entry_rejection_reasons"] == {"chase_limit": 1}
    assert out["signals"]["breakout"] == 1 and out["signals"]["execution_blocks"] == {"chase_limit": 1}


# ---- exactly once: races, crashes, restarts, CLI

def pending_ticket(orb, clock):
    orb.cfg["approval"] = {"required": True, "timeout_minutes": 5}
    auto_cycle(orb)
    break_quote(orb, clock)
    return auto_cycle(orb)["submitted"][0]["ticket"]


def second_desk(orb):
    from paperdesk.engine import Desk
    return Desk(orb.dir, orb.cfg, orb.now)


def test_two_desks_timing_out_the_same_ticket_leave_one_event_and_one_stable_result(orb, clock):
    pending_ticket(orb, clock)
    other = second_desk(orb)
    clock.now = clock.now.replace(minute=45)
    orb._expire_old()
    other._expire_old()  # the second one finds nothing pending
    assert blocks(other) == {"approval_expired": 1}
    row = other.db.execute("SELECT status, result FROM tickets").fetchone()
    assert (row["status"], row["result"]) == ("expired", "approval window passed")  # the timeout leaves a durable, distinct result


def test_a_failing_counter_write_cannot_touch_an_approval_decision(orb, clock, monkeypatch):
    """Refusals are derived from the ticket row, so there is no counter write that could roll the decision back."""
    ticket = pending_ticket(orb, clock)
    orb.halt("operator stop")
    monkeypatch.setattr(orb, "count_signal", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    assert orb.approve(ticket)["status"] == "rejected"
    monkeypatch.undo()
    assert second_desk(orb).db.execute("SELECT status FROM tickets").fetchone()[0] == "rejected"
    assert blocks(orb) == {"halted": 1}  # and the event is still there to be derived


def test_repeated_funnel_calls_and_a_restart_never_recount(orb, clock):
    pending_ticket(orb, clock)
    clock.now = clock.now.replace(minute=45)
    for _ in range(3):
        funnel(orb)
    restarted = second_desk(orb)  # a new process on the same data folder
    for _ in range(3):
        assert funnel(restarted)["signals"]["execution_blocks"] == {"approval_expired": 1}
    assert restarted.tickets()[0]["status"] == "expired"
    assert blocks(restarted) == {"approval_expired": 1}


def run_cli(orb, monkeypatch, capsys, *argv):
    import paperdesk.cli as cli
    monkeypatch.setattr(cli, "open_desk", lambda: orb)
    code = cli.main(list(argv))
    import json
    return code, json.loads(capsys.readouterr().out)


def test_cli_approval_rejection_uses_the_same_counter(orb, clock, monkeypatch, capsys):
    ticket = pending_ticket(orb, clock)
    orb.halt("operator stop")
    _, out = run_cli(orb, monkeypatch, capsys, "approve", str(ticket))
    assert out["status"] == "rejected"
    _, f = run_cli(orb, monkeypatch, capsys, "funnel")
    assert f["signals"]["execution_blocks"] == {"halted": 1}


def test_cli_timeout_paths_count_once_whichever_command_notices_first(orb, clock, monkeypatch, capsys):
    pending_ticket(orb, clock)
    clock.now = clock.now.replace(minute=45)
    run_cli(orb, monkeypatch, capsys, "tickets")  # listing times it out
    run_cli(orb, monkeypatch, capsys, "funnel")
    run_cli(orb, monkeypatch, capsys, "tickets")
    assert blocks(orb) == {"approval_expired": 1}


def test_cli_approve_after_the_window_counts_the_timeout_once(orb, clock, monkeypatch, capsys):
    ticket = pending_ticket(orb, clock)
    clock.now = clock.now.replace(minute=45)
    _, out = run_cli(orb, monkeypatch, capsys, "approve", str(ticket))
    assert out["status"] == "expired"
    run_cli(orb, monkeypatch, capsys, "funnel")
    run_cli(orb, monkeypatch, capsys, "tickets")
    assert blocks(orb) == {"approval_expired": 1}


def test_approval_racing_a_timeout_in_another_process_counts_once(orb, clock, monkeypatch):
    from paperdesk.engine import Reject
    ticket = pending_ticket(orb, clock)
    other = second_desk(orb)
    real_open = orb._open

    def open_then_lose_the_race(decision, ticket=None):
        clock.now = clock.now.replace(minute=45)
        other._expire_old()  # another process times the ticket out while this approval is in flight
        clock.now = clock.now.replace(minute=33)
        raise Reject("halted: raced")
    monkeypatch.setattr(orb, "_open", open_then_lose_the_race)
    clock.now = clock.now.replace(minute=33)
    out = orb.approve(ticket)
    monkeypatch.setattr(orb, "_open", real_open)
    assert out["status"] == "expired"  # the timeout won; the losing rejection did not overwrite it
    row = second_desk(orb).db.execute("SELECT status, result FROM tickets").fetchone()
    assert (row["status"], row["result"]) == ("expired", "approval window passed")
    assert blocks(orb) == {"approval_expired": 1}  # one durable event


class BeforeDecisionWrite:
    """Runs ``hook`` once, just before this desk writes a ticket decision: the last moment another process can win."""
    def __init__(self, real, hook):
        self.real, self.hook, self.fired = real, hook, False

    def execute(self, sql, *a):
        if not self.fired and sql.strip().startswith("UPDATE tickets SET status=?"):
            self.fired = True
            self.hook()
        return self.real.execute(sql, *a)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def __enter__(self):
        return self.real.__enter__()

    def __exit__(self, *a):
        return self.real.__exit__(*a)


def test_a_timeout_landing_inside_the_decision_write_is_not_double_counted(orb, clock):
    """The window between reading a ticket's status and writing the new one must not exist: the write itself decides."""
    ticket = pending_ticket(orb, clock)
    other = second_desk(orb)
    orb.halt("operator stop")
    clock.now = clock.now.replace(minute=33)
    real_db = orb.db

    def lose_the_race():
        clock.now = clock.now.replace(minute=45)
        other._expire_old()
        clock.now = clock.now.replace(minute=33)
    orb.db = BeforeDecisionWrite(real_db, lose_the_race)
    out = orb.approve(ticket)
    orb.db = real_db
    assert out["status"] == "expired"
    row = second_desk(orb).db.execute("SELECT status, result FROM tickets").fetchone()
    assert (row["status"], row["result"]) == ("expired", "approval window passed")  # the loser did not overwrite
    assert blocks(orb) == {"approval_expired": 1}, blocks(orb)  # exactly one transition out of 'pending'
