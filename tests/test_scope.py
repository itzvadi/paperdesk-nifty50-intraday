"""F&O is out of scope: it cannot be opened, and the dashboard shows equity only."""
import json
import tomllib

import pytest

from paperdesk import cli, web
from tests.conftest import ROOT
from tests.test_engine import buy_option, spread, submit as submit_fno
from tests.test_equity import put, submit, trade


@pytest.fixture
def equity_only(desk):
    desk.cfg["scope"]["fno"] = False
    return desk


def test_the_live_config_has_fno_switched_off():
    assert tomllib.loads((ROOT / "config.toml").read_text())["scope"]["fno"] is False


@pytest.mark.parametrize("order", [buy_option(), spread()])
def test_new_fno_positions_are_refused(equity_only, feed, order):
    feed(ce1=(99.9, 100.0), ce2=(40.0, 40.05))
    r = submit_fno(equity_only, order)[0]
    assert r["status"] == "rejected" and "out of scope" in r["reasons"][0]


def test_equity_still_trades_and_cli_needs_only_the_equity_verdict(equity_only, clock, tmp_path, monkeypatch):
    put(equity_only, clock)
    assert submit(equity_only, trade())["status"] == "filled"
    monkeypatch.setattr(cli, "open_desk", lambda: equity_only)
    f = tmp_path / "d.json"
    f.write_text(json.dumps({"cycle_id": "z", "market_view": "v", "decisions": [], "equity": "hold"}))
    assert cli.main(["submit", str(f)]) == 0


def test_dashboard_leaves_old_fno_trades_out_but_says_so(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    submit_fno(desk, buy_option())
    clock.now = clock.now.replace(minute=5)
    feed(ce1=(79, 79.1))
    desk.mark()
    desk.review(1, "o", "an option lesson")
    put(desk, clock)
    submit(desk, trade(lessons_applied=["L1: n/a"]), cycle="e2")
    desk.cfg["scope"]["fno"] = False
    s = web.snapshot(desk)
    assert [p["structure"] for p in s["positions"]] == ["EQ"] and s["closed"] == [] and s["lessons"] == []
    assert {r["instrument"] for r in s["book"]} == {"INFY"} and {f["instrument"] for f in s["fills"]} == {"INFY"}
    assert s["day_pnl"] == s["unrealised"] and s["realised"] == 0 and s["days"][0]["net"] == 0
    assert all(a["structure"] == "EQ" for d in s["decisions"] for a in d["actions"])
    assert desk.db.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 2  # nothing deleted
    assert [x["limit"] for x in s["limits"] if x["name"] == "Daily loss"][0] < 30_000  # the old loss still uses headroom


def test_no_fno_wording_or_figures_reach_the_equity_dashboard(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    submit_fno(desk, buy_option())
    clock.now = clock.now.replace(minute=5)
    feed(ce1=(79, 79.1))
    desk.mark()
    desk.submit({"cycle_id": "old", "market_view": "NIFTY is weak. Two F&O trades are taken as system tests. VIX flat.",
                 "equity": "HOLD INFY short. The future is near its stop.", "decisions": [],
                 "levels": [{"price": 1, "label": "exit the bearish F&O"}, {"price": 2, "label": "trend continuing"}]})
    desk.cfg["scope"]["fno"] = False
    s = web.snapshot(desk)
    d = next(x for x in s["decisions"] if x["cycle_id"] == "old")
    assert (d["market_view"], d["equity"]) == ("NIFTY is weak. VIX flat.", "HOLD INFY short.")
    assert [x["label"] for x in s["levels"]] == ["trend continuing"]
    assert "hidden_fno" not in s
    # the loss gate shows equity loss against what is really left, so the headroom is exact
    gate = {x["name"]: x for x in s["limits"]}["Daily loss"]
    lost = -desk.db.execute("SELECT SUM(net) FROM positions").fetchone()[0]
    assert gate["used"] == 0 and gate["limit"] == pytest.approx(30_000 - lost, abs=1)
