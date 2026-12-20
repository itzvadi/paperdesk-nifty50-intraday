"""One spread limit: [equity] max_spread_pct in config.toml. The watchlist filter, the orb15 entry gate and the
illiquid check all read it, and the checked-in value (0.05) is the limit the strategy was specified with."""
import tomllib

import pytest

from paperdesk import watchlist as w
from tests.conftest import ROOT, equity_quote
from tests.test_watchlist import NIFTY, TODAY, history, store

TOKEN = 408065


def test_the_checked_in_limit_is_the_specified_five_hundredths_of_a_percent():
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    assert cfg["equity"]["max_spread_pct"] == 0.05


def test_the_library_default_for_config_less_callers_cannot_drift_from_the_config():
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    assert w.RULES["max_spread_pct"] == cfg["equity"]["max_spread_pct"]  # replay and research use the default


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    return desk


def quoted(desk, clock, bid, ask):
    q = equity_quote(clock, bid, ask)
    q["instrument_token"] = TOKEN
    desk.ingest({"data": {"NSE:INFY": q}})


def row(watch):
    return watch["rvol"]["rows"]["INFY"]


def test_assess_uses_the_limit_it_is_given_and_otherwise_the_default():
    quote = {"bid": 1002.8, "ask": 1003.2}  # spread about 0.0399%
    base = w.assess("INFY", history(), NIFTY, quote, TODAY)
    assert base["passes"]  # under the 0.05 default
    tight = w.assess("INFY", history(), NIFTY, quote, TODAY, max_spread_pct=0.03)
    assert not tight["passes"] and any("max 0.03%" in x for x in tight["why_not"])
    loose = w.assess("INFY", history(), NIFTY, {"bid": 1002.4, "ask": 1003.6}, TODAY, max_spread_pct=0.2)
    assert loose["passes"]  # about 0.12%: over the default, inside the limit it was given


def test_the_watchlist_build_reads_the_configured_limit(orb, clock):
    store(orb, clock)
    quoted(orb, clock, 1002.8, 1003.2)  # about 0.04%
    orb.cfg["equity"]["max_spread_pct"] = 0.05
    assert orb.build_watchlist()["list"] and "spread_pct" in [c["name"] for c in row(orb.watchlist())["checks"]]


def test_a_tighter_configured_limit_removes_the_name_from_the_list(orb, clock):
    store(orb, clock)
    quoted(orb, clock, 1002.8, 1003.2)
    orb.cfg["equity"]["max_spread_pct"] = 0.03
    watch = orb.build_watchlist()
    assert watch["list"] == [] and any("max 0.03%" in x for r in watch["rejected"] for x in r["why_not"])


def test_a_looser_configured_limit_is_honoured_not_a_hardcoded_five_hundredths(orb, clock):
    store(orb, clock)
    quoted(orb, clock, 1002.4, 1003.6)  # about 0.12%: the old hardcoded 0.05 would reject this
    orb.cfg["equity"]["max_spread_pct"] = 0.20
    assert [x["symbol"] for x in orb.build_watchlist()["list"]] == ["INFY"]


def break_range(desk, clock, bid, ask):
    clock.now = clock.now.replace(minute=40)
    quoted(desk, clock, bid, ask)


def enter(desk):
    item = desk.watchlist()["list"][0]
    cycle = f"c{desk.db.execute('SELECT COUNT(*) FROM decisions').fetchone()[0] + 1}"  # a fresh id for each submission
    return desk.submit({"cycle_id": cycle, "market_view": "v", "decisions": [
        {"action": "open", "structure": "EQ", "symbol": "NSE:INFY", "side": item["side"], "stop": item["stop"],
         "target": item["target"], "setup": "orb15", "rationale": "r", "invalidation": "i"}]})[0]


def test_the_entry_gate_reads_the_configured_limit_and_names_it(orb, clock):
    store(orb, clock)
    quoted(orb, clock, 1002.9, 1003.1)
    orb.build_watchlist()
    orb.cfg["equity"]["max_spread_pct"] = 0.03
    break_range(orb, clock, 1004.8, 1005.2)  # above the range high, about 0.0398% wide
    r = enter(orb)
    assert r["status"] == "rejected" and "0.03%" in r["reasons"][0], r


def test_the_same_quote_is_accepted_when_the_configured_limit_allows_it(orb, clock):
    store(orb, clock)
    quoted(orb, clock, 1002.9, 1003.1)
    orb.build_watchlist()
    break_range(orb, clock, 1004.8, 1005.2)
    orb.cfg["equity"]["max_spread_pct"] = 0.05
    r = enter(orb)
    assert not any("spread" in x for x in r.get("reasons", [])), r


# ---- every gate measures the spread the same way: (ask - bid) / midpoint

def edge_quote(ask, fraction):
    """A quote whose midpoint spread and ask-based spread straddle 0.05%: fraction 0.0004999 is over the limit by the
    midpoint measure (0.050003%) yet under it by the old ask-based one (0.04999%); 0.0004997 is under by both."""
    return ask * (1 - fraction), ask


OVER, UNDER = 0.0004999, 0.0004997


def test_the_edge_quote_really_separates_the_two_formulas():
    bid, ask = edge_quote(1000.0, OVER)
    assert w.spread_pct({"bid": bid, "ask": ask}) > 0.05 >= (ask - bid) / ask * 100
    bid, ask = edge_quote(1000.0, UNDER)
    assert w.spread_pct({"bid": bid, "ask": ask}) <= 0.05


def test_the_watchlist_filter_uses_the_midpoint_spread():
    bid, ask = edge_quote(1003.0, OVER)
    over = w.assess("INFY", history(), NIFTY, {"bid": bid, "ask": ask}, TODAY)
    assert not over["passes"] and any("spread" in x for x in over["why_not"])
    bid, ask = edge_quote(1003.0, UNDER)
    assert w.assess("INFY", history(), NIFTY, {"bid": bid, "ask": ask}, TODAY)["passes"]


def test_the_illiquid_check_uses_the_midpoint_spread(desk, clock):
    desk.cfg["selection"] = {"only_setup": None}
    bid, ask = edge_quote(1000.0, OVER)
    desk.ingest({"data": {"NSE:INFY": equity_quote(clock, bid, ask)}})
    r = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [
        {"action": "open", "structure": "EQ", "symbol": "NSE:INFY", "side": "BUY", "stop": 990.0, "target": 1030.0,
         "setup": "t", "rationale": "r", "invalidation": "i"}]})[0]
    assert r["status"] == "rejected" and "illiquid" in r["reasons"][0], r


def test_the_illiquid_check_accepts_a_quote_under_the_midpoint_limit(desk, clock):
    desk.cfg["selection"] = {"only_setup": None}
    bid, ask = edge_quote(1000.0, UNDER)
    desk.ingest({"data": {"NSE:INFY": equity_quote(clock, bid, ask)}})
    r = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [
        {"action": "open", "structure": "EQ", "symbol": "NSE:INFY", "side": "BUY", "stop": 990.0, "target": 1030.0,
         "setup": "t", "rationale": "r", "invalidation": "i"}]})[0]
    assert not any("illiquid" in x for x in r.get("reasons", [])), r


def test_the_orb15_gate_uses_the_midpoint_spread_and_all_three_agree(orb, clock):
    store(orb, clock)
    quoted(orb, clock, 1002.9, 1003.1)
    orb.build_watchlist()
    bid, ask = edge_quote(1006.0, OVER)  # above the range high
    break_range(orb, clock, bid, ask)
    r = enter(orb)
    assert r["status"] == "rejected" and "spread" in r["reasons"][0], r
    bid, ask = edge_quote(1006.0, UNDER)
    break_range(orb, clock, bid, ask)
    assert not any("spread" in x or "illiquid" in x for x in enter(orb).get("reasons", []))
