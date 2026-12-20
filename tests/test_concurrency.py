"""Real SQLite, real OS processes: a ticket leaves 'pending' once, and is counted once. Temporary data only."""
import copy
import json
import subprocess
import sys
from datetime import datetime

import pytest

from paperdesk.engine import Desk, execution_category
from paperdesk.runner import auto_cycle, execution_events, funnel
from tests.conftest import ROOT
from tests.test_execution_diag import break_quote, pending_ticket, second_desk
from tests.test_watchlist import store


WORKER = str(ROOT / "tests" / "mp_worker.py")


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    store(desk, clock)
    return desk


def spawn(desk, mode, now, go, *extra):
    return subprocess.Popen([sys.executable, WORKER, str(desk.dir), mode, now, str(go), *map(str, extra)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT)


def finish(procs):
    out = []
    for p in procs:
        stdout, stderr = p.communicate(timeout=60)
        assert p.returncode == 0, stderr
        out.append(json.loads(stdout))
    return out


def counted(desk):
    """Refusal events by category for the test day, derived from the durable rows on a fresh connection.
    execution_events is read-only, so observing cannot change anything (funnel() would time out stale tickets)."""
    out = {}
    for event in execution_events(second_desk(desk), "2026-12-01"):
        label = execution_category(event["reason"])
        out[label] = out.get(label, 0) + 1
    return out


def clone_pending(desk, n):
    """n more pending tickets, copies of the real one, inserted into the temporary database."""
    row = desk.db.execute("SELECT created, decision FROM tickets ORDER BY id LIMIT 1").fetchone()
    ids = []
    with desk.db:
        for i in range(n):
            ids.append(desk.db.execute("INSERT INTO tickets(created, cycle_id, decision, status) VALUES(?,?,?,'pending')",
                                       (row["created"], f"clone-{i}-{len(ids)}", row["decision"])).lastrowid)
    return ids


def test_four_processes_expiring_the_same_tickets_count_each_once(orb, clock, tmp_path):
    pending_ticket(orb, clock)
    clone_pending(orb, 5)  # six pending tickets in all
    go = tmp_path / "go"
    procs = [spawn(orb, "expire", "2026-12-01T09:45:00+05:30", go) for _ in range(4)]
    go.write_text("go")
    assert all(r["ok"] for r in finish(procs))
    other = second_desk(orb)
    assert [r["status"] for r in other.db.execute("SELECT status FROM tickets")] == ["expired"] * 6
    assert counted(orb) == {"approval_expired": 6}  # 4 processes x 6 tickets, counted 6 times, not 24


def test_approval_racing_timeout_in_separate_processes_counts_each_ticket_once(orb, clock, tmp_path):
    pending_ticket(orb, clock)
    orb.halt("operator stop")  # an approval that wins is refused ('halted'); a timeout that wins is 'approval_expired'
    rounds = 5
    for n in range(1, rounds + 1):
        ticket = 1 if n == 1 else clone_pending(orb, 1)[0]  # one pending ticket per round
        go = tmp_path / f"go{n}"
        approve = spawn(orb, "approve", "2026-12-01T09:33:00+05:30", go, ticket)
        expire = spawn(orb, "expire", "2026-12-01T09:45:00+05:30", go)
        go.write_text("go")
        a, e = finish([approve, expire])
        assert e["ok"]
        # whichever process lost the race reports it; neither crashes
        assert a["ok"] or "already" in a["error"], a
        done = counted(orb)
        assert sum(done.values()) == n, (n, done)  # exactly one count per ticket, whoever won
        assert set(done) <= {"halted", "approval_expired"}
    final = second_desk(orb)
    assert {r["status"] for r in final.db.execute("SELECT status FROM tickets")} <= {"rejected", "expired"}
    assert sum(counted(orb).values()) == rounds


def test_a_new_desk_and_repeated_reads_after_the_race_do_not_recount(orb, clock, tmp_path):
    pending_ticket(orb, clock)
    go = tmp_path / "go"
    procs = [spawn(orb, "expire", "2026-12-01T09:45:00+05:30", go) for _ in range(2)]
    go.write_text("go")
    finish(procs)
    for _ in range(3):
        fresh = second_desk(orb)
        fresh.now = lambda: datetime.fromisoformat("2026-12-01T09:50:00+05:30")
        assert funnel(fresh)["signals"]["execution_blocks"] == {"approval_expired": 1}
        fresh.tickets()
    assert counted(orb) == {"approval_expired": 1}


# ---- Fix 2 under real concurrency: a fill exists exactly when its ticket is 'filled'

def rows(desk, sql):
    return [dict(r) for r in second_desk(desk).db.execute(sql)]


def test_concurrent_fill_attempts_on_one_ticket_create_exactly_one_position(orb, clock, tmp_path):
    ticket = pending_ticket(orb, clock)
    go = tmp_path / "go"
    # "open" skips approve()'s file lock, so only the database guard separates these processes from a duplicate
    procs = [spawn(orb, "open", "2026-12-01T09:33:00+05:30", go, ticket) for _ in range(5)]
    go.write_text("go")
    results = finish(procs)
    assert sum(r["ok"] for r in results) == 1, results  # one winner
    assert all(r["ok"] or any(x in r["error"] for x in ("TicketAlreadyDecided", "already holding", "Reject")) for r in results)
    positions = rows(orb, "SELECT id FROM positions")
    (t,) = rows(orb, "SELECT status, result FROM tickets")
    assert len(positions) == 1 and t["status"] == "filled"
    assert json.loads(t["result"])["position_id"] == positions[0]["id"]


def test_approve_racing_timeout_never_leaves_a_fill_without_a_filled_ticket(orb, clock, tmp_path):
    """Fresh isolated database per round; no halt, so approval can genuinely win. Whoever wins, positions == filled."""
    wins = {"filled": 0, "expired": 0}
    for n in range(5):
        desk = Desk(tmp_path / f"round{n}", copy.deepcopy(orb.cfg), clock)
        store(desk, clock)
        clock.now = clock.now.replace(hour=9, minute=31)
        ticket = pending_ticket(desk, clock)
        go = tmp_path / f"go{n}"
        approve = spawn(desk, "approve", "2026-12-01T09:33:00+05:30", go, ticket)
        expire = spawn(desk, "expire", "2026-12-01T09:45:00+05:30", go)
        go.write_text("go")
        a, e = finish([approve, expire])
        assert e["ok"] and (a["ok"] or "already" in a["error"]), (a, e)
        positions = rows(desk, "SELECT id FROM positions")
        (t,) = rows(desk, "SELECT status, result FROM tickets")
        assert t["status"] in ("filled", "expired"), t
        assert len(positions) == (1 if t["status"] == "filled" else 0), (t, positions)  # fill iff filled
        if t["status"] == "filled":
            assert json.loads(t["result"])["position_id"] == positions[0]["id"]
        else:
            assert t["result"] == "approval window passed"
        wins[t["status"]] += 1
        assert counted(desk) == ({"approval_expired": 1} if t["status"] == "expired" else {})
    print("race winners:", wins)  # visible with -s: shows the race is genuinely contested
    assert sum(wins.values()) == 5


# ---- diagnostics are observations: a failing counter can stop a runner cycle before it acts, never undo a fill

def test_a_failing_observation_counter_aborts_the_cycle_before_any_order_action(orb, clock, monkeypatch):
    auto_cycle(orb)
    break_quote(orb, clock)
    monkeypatch.setattr(orb, "count_signal", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    with pytest.raises(RuntimeError):
        auto_cycle(orb)
    assert not orb.db.in_transaction
    other = second_desk(orb)
    assert other.db.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 0
    assert other.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0  # nothing was submitted
    monkeypatch.undo()
    assert auto_cycle(orb)["submitted"][0]["status"] == "filled"  # the next cycle simply proceeds
    assert second_desk(orb).db.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 1


def test_expiring_tickets_does_not_depend_on_any_counter_write(orb, clock, monkeypatch):
    pending_ticket(orb, clock)
    clone_pending(orb, 2)
    clock.now = clock.now.replace(minute=45)
    monkeypatch.setattr(orb, "count_signal", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    orb._expire_old()
    monkeypatch.undo()
    assert fresh_status(orb) == ["expired"] * 3 and counted(orb) == {"approval_expired": 3}


def fresh_status(desk):
    return [r["status"] for r in second_desk(desk).db.execute("SELECT status FROM tickets ORDER BY id")]
