"""The watchlist is only frozen when enough of the configured universe was actually assessed."""
import pytest

from paperdesk.runner import auto_cycle
from tests.test_watchlist import NIFTY, TODAY, history, store

NAMES = ["INFY", "TCS", "SBIN", "ITC", "WIPRO"]
PAST = [b for b in history(daily_range=32) if not b["ts"].startswith(TODAY.isoformat())]


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15", "min_coverage_pct": 100}
    desk.cfg["universe"]["equities"] = list(NAMES)
    clock.now = clock.now.replace(hour=9, minute=31)
    return desk


def load(desk, clock, names=NAMES, skip=(), no_today=(), short=()):
    """Store history for each name; ``skip`` has a quote but no candles, ``no_today`` lacks today's candle."""
    for i, name in enumerate(names):
        token = 5000 + i
        bars = history(daily_range=32)
        if name in no_today:
            bars = PAST
        if name in short:
            bars = [b for b in bars if b["ts"][:10] in {d.isoformat() for d in _days(5)} or b["ts"].startswith(TODAY.isoformat())]
        store(desk, clock, symbol=f"NSE:{name}", token=token, bars=[] if name in skip else bars)
        if name in skip:
            desk.db.execute("DELETE FROM candles WHERE token=? AND interval='15minute'", (token,))
    desk.db.commit()


def _days(n):
    from tests.test_watchlist import days_before
    return days_before(n)


def test_complete_universe_is_frozen_with_full_coverage(orb, clock):
    load(orb, clock)
    cov = orb.build_watchlist()["coverage"]
    assert (cov["expected"], cov["assessed"], cov["missing"], cov["coverage_pct"]) == (5, 5, [], 100.0)
    assert (cov["gaps"], cov["usable"]) == (0, 5)
    assert cov["enforced"] is True and cov["min_coverage_pct"] == 100


def test_missing_history_blocks_a_partial_list_and_names_the_symbols(orb, clock):
    load(orb, clock, skip=["TCS"])
    with pytest.raises(ValueError, match=r"coverage 80.0% is below 100%.*TCS.*no_candles"):
        orb.build_watchlist()
    assert orb.watchlist() is None  # nothing frozen, so the runner retries next cycle


def test_missing_todays_candle_is_reported_as_such_not_as_a_rejection(orb, clock):
    load(orb, clock, no_today=["SBIN", "ITC"])
    with pytest.raises(ValueError, match=r"missing_today_candle"):
        orb.build_watchlist()
    assert orb.watchlist() is None


def test_never_quoted_symbol_counts_against_coverage(orb, clock):
    load(orb, clock, names=NAMES[:4])  # WIPRO has no quote or token at all
    with pytest.raises(ValueError, match=r"WIPRO.*no_quote_or_token"):
        orb.build_watchlist()


def test_partial_history_is_excluded_and_counted(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 75
    load(orb, clock, short=["ITC"])
    cov = orb.build_watchlist()["coverage"]
    assert cov["by_reason"] == {"short_history": 1} and cov["coverage_pct"] == 80.0
    assert [m["symbol"] for m in cov["missing"]] == ["ITC"]


def test_a_lower_policy_is_the_explicit_way_to_accept_gaps(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 75
    load(orb, clock, skip=["TCS"])
    cov = orb.build_watchlist()["coverage"]
    assert cov["missing"] == [{"symbol": "TCS", "reason": "no_candles"}] and cov["assessed"] == 4


def test_missing_nifty_opening_candle_blocks_even_when_every_equity_is_available(orb, clock):
    load(orb, clock)
    orb.db.execute("DELETE FROM candles WHERE token=256265 AND ts LIKE '2026-12-01%'")
    orb.db.commit()
    for policy in (100, 0):  # the index check does not depend on the equity coverage policy
        orb.cfg["selection"]["min_coverage_pct"] = policy
        with pytest.raises(ValueError, match="09:15 candle missing"):
            orb.build_watchlist()
    assert orb.watchlist() is None
    assert NIFTY  # fixture import used


def test_missing_nifty_history_entirely_blocks_too(orb, clock):
    load(orb, clock)
    orb.db.execute("DELETE FROM candles WHERE token=256265")
    orb.db.commit()
    with pytest.raises(ValueError, match="09:15 candle missing"):
        orb.build_watchlist()
    assert orb.watchlist() is None


def test_nifty_returning_lets_the_build_succeed(orb, clock):
    load(orb, clock)
    orb.db.execute("DELETE FROM candles WHERE token=256265 AND ts LIKE '2026-12-01%'")
    orb.db.commit()
    with pytest.raises(ValueError):
        orb.build_watchlist()
    load(orb, clock)  # NIFTY's candle arrives with the next history sync
    assert orb.build_watchlist()["coverage"]["coverage_pct"] == 100.0


def test_retry_succeeds_once_history_arrives(orb, clock):
    load(orb, clock, skip=["TCS"])
    first = auto_cycle(orb)
    assert first["watchlist"] == [] and any("coverage" in str(x) for x in first["blocked"])
    assert first["funnel"]["watchlist_built"] is False
    load(orb, clock)  # the history sync lands
    second = auto_cycle(orb)
    assert second["funnel"]["watchlist_built"] is True
    assert second["funnel"]["coverage"]["coverage_pct"] == 100.0


def test_existing_behaviour_without_a_policy_is_unchanged_but_reported(orb, clock):
    orb.cfg["selection"] = {"only_setup": "orb15"}  # no min_coverage_pct: legacy check only
    load(orb, clock, names=["INFY"])
    cov = orb.build_watchlist()["coverage"]
    assert cov["enforced"] is False and cov["assessed"] == 1
    assert {m["reason"] for m in cov["missing"]} == {"no_quote_or_token"} and cov["expected"] == 5


def test_coverage_arithmetic_is_expected_minus_gaps(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 40
    load(orb, clock, skip=["TCS"], no_today=["ITC"], short=["WIPRO"])
    cov = orb.build_watchlist()["coverage"]
    assert cov["expected"] == 5 == len(orb.cfg["universe"]["equities"])
    assert cov["usable"] == cov["expected"] - len(cov["missing"]) == 2
    assert cov["coverage_pct"] == 40.0
    assert cov["by_reason"] == {"missing_today_candle": 1, "no_candles": 1, "short_history": 1}
    assert cov["assessed"] == 4  # ITC and WIPRO ran through assess() and were refused; TCS never could


def test_a_gap_symbol_can_never_be_on_the_tradable_list_even_with_a_low_policy(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 0  # the explicit way to accept any gaps
    load(orb, clock, skip=["TCS"], no_today=["ITC"], short=["WIPRO"])
    watch = orb.build_watchlist()
    gaps = {m["symbol"] for m in watch["coverage"]["missing"]}
    assert gaps == {"TCS", "ITC", "WIPRO"}
    assert gaps.isdisjoint(x["symbol"] for x in watch["list"])
    assert {x["symbol"] for x in watch["list"]} == {"INFY", "SBIN"}  # the two complete names all qualify


def test_the_checked_in_config_enforces_the_policy():
    import tomllib

    from tests.conftest import ROOT
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    assert cfg["selection"]["min_coverage_pct"] == 100 and cfg["selection"]["only_setup"] == "orb15"
    names = cfg["universe"]["equities"]
    assert len(names) == len(set(names)) == 100  # expected-universe size is not distorted by duplicates


def hundred(desk, clock, skip=()):
    names = [f"S{i:03d}" for i in range(100)]
    desk.cfg["universe"]["equities"] = names
    load(desk, clock, names=names, skip=skip)
    return names


def test_a_complete_hundred_name_universe_builds(orb, clock):
    hundred(orb, clock)
    cov = orb.build_watchlist()["coverage"]
    assert (cov["expected"], cov["usable"], cov["gaps"], cov["coverage_pct"]) == (100, 100, 0, 100.0)


def test_99_of_100_cannot_create_a_tradable_watchlist(orb, clock):
    names = hundred(orb, clock, skip=["S042"])
    with pytest.raises(ValueError, match=r"coverage 99.0% is below 100%.*S042: no_candles"):
        orb.build_watchlist()
    assert orb.watchlist() is None  # nothing frozen, so nothing can be traded from it
    out = auto_cycle(orb)
    assert out["watchlist"] == [] and out["submitted"] == [] and out["funnel"]["watchlist_built"] is False
    assert any("S042" in str(b) for b in out["blocked"])  # the gap is visible in the runner output
    assert len(names) == 100


def test_the_boundary_is_exact_not_a_float_comparison(orb, clock):
    """199 of 200 usable is 99.5%: blocked at 100, blocked at 99.6, allowed at 99.5, and never displayed as 100%."""
    names = [f"S{i:03d}" for i in range(200)]
    orb.cfg["universe"]["equities"] = names
    load(orb, clock, names=names, skip=["S007"])
    with pytest.raises(ValueError, match=r"coverage 99\.5% is below 100%"):
        orb.build_watchlist()
    orb.cfg["selection"]["min_coverage_pct"] = 99.6
    with pytest.raises(ValueError, match=r"coverage 99\.5% is below 99\.6%"):
        orb.build_watchlist()
    orb.cfg["selection"]["min_coverage_pct"] = 99.5
    cov = orb.build_watchlist()["coverage"]
    assert (cov["expected"], cov["usable"], cov["gaps"], cov["coverage_pct"]) == (200, 199, 1, 99.5)


def test_duplicate_symbols_cannot_inflate_coverage(orb, clock):
    orb.cfg["universe"]["equities"] = NAMES + NAMES  # the same five symbols listed twice
    load(orb, clock, skip=["TCS"])
    with pytest.raises(ValueError, match=r"coverage 80.0% is below 100%"):
        orb.build_watchlist()  # 4 of 5 distinct symbols, not 8 of 10 or 9 of 10
    orb.cfg["selection"]["min_coverage_pct"] = 0
    cov = orb.build_watchlist()["coverage"]
    assert (cov["expected"], cov["gaps"], cov["usable"]) == (5, 1, 4)


def test_every_category_is_counted_once_and_the_arithmetic_is_consistent(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 0
    load(orb, clock, names=NAMES[:4], skip=["TCS"], no_today=["SBIN"], short=["ITC"])  # WIPRO was never quoted
    cov = orb.build_watchlist()["coverage"]
    assert cov["by_reason"] == {"missing_today_candle": 1, "no_candles": 1, "no_quote_or_token": 1, "short_history": 1}
    assert sum(cov["by_reason"].values()) == cov["gaps"] == len(cov["missing"]) == 4
    assert cov["usable"] == cov["expected"] - cov["gaps"] == 1
    assert cov["coverage_pct"] == round(cov["usable"] / cov["expected"] * 100, 1) == 20.0
    assert len({m["symbol"] for m in cov["missing"]}) == len(cov["missing"])  # nobody counted in two categories


def test_assessed_is_not_the_coverage_figure(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 0
    load(orb, clock, no_today=["SBIN", "ITC"])
    cov = orb.build_watchlist()["coverage"]
    assert cov["assessed"] == 5 and cov["usable"] == 3  # two names ran through assess() but have no candle to judge


# ---- a stale quote is a coverage gap, distinct from every other reason

def refresh(desk, clock, names, skip=()):
    """Re-ingest a fresh quote (same token) for each name except ``skip``; the skipped names keep their old quote."""
    from tests.conftest import equity_quote
    for i, name in enumerate(names):
        if name in skip:
            continue
        q = equity_quote(clock, 1002.9, 1003.1)
        q["instrument_token"] = 5000 + i
        desk.ingest({"data": {f"NSE:{name}": q}})


def go_stale(desk, clock, names, stale_names, minute=35):
    """Four minutes later (the quote limit is 180 s): everything but ``stale_names`` gets a fresh quote."""
    clock.now = clock.now.replace(minute=minute)
    refresh(desk, clock, names, skip=stale_names)


def test_one_stale_quote_among_a_complete_hundred_blocks_the_build(orb, clock):
    names = hundred(orb, clock)
    go_stale(orb, clock, names, ["S042"])
    with pytest.raises(ValueError, match=r"coverage 99\.0% is below 100%.*S042: stale_quote"):
        orb.build_watchlist()
    assert orb.watchlist() is None
    out = auto_cycle(orb)
    assert out["watchlist"] == [] and out["submitted"] == [] and any("S042" in str(b) for b in out["blocked"])


def test_the_diagnostics_name_the_stale_symbol_and_it_never_counts_as_usable(orb, clock):
    names = hundred(orb, clock)
    go_stale(orb, clock, names, ["S042"])
    orb.cfg["selection"]["min_coverage_pct"] = 99  # the explicit way to accept one gap
    watch = orb.build_watchlist()
    cov = watch["coverage"]
    assert cov["missing"] == [{"symbol": "S042", "reason": "stale_quote"}] and cov["by_reason"] == {"stale_quote": 1}
    assert (cov["expected"], cov["gaps"], cov["usable"], cov["coverage_pct"]) == (100, 1, 99, 99.0)
    assert "S042" not in [x["symbol"] for x in watch["list"]]  # and it can never be listed


def test_refreshing_the_stale_quote_allows_the_build(orb, clock):
    names = hundred(orb, clock)
    go_stale(orb, clock, names, ["S042"])
    with pytest.raises(ValueError, match="S042: stale_quote"):
        orb.build_watchlist()
    refresh(orb, clock, names, skip=[n for n in names if n != "S042"])  # only S042 gets a fresh quote
    cov = orb.build_watchlist()["coverage"]
    assert (cov["usable"], cov["gaps"], cov["coverage_pct"], cov["missing"]) == (100, 0, 100.0, [])


def test_a_fresh_last_price_quote_is_not_stale_or_missing(orb, clock):
    """Collector quotes with no order book yet carry book='last'; what matters is only that they are recent."""
    import json
    names = hundred(orb, clock)
    go_stale(orb, clock, names, [])
    row = orb.db.execute("SELECT data FROM quotes WHERE symbol='NSE:S007'").fetchone()
    data = {**json.loads(row["data"]), "book": "last"}
    orb.db.execute("UPDATE quotes SET data=? WHERE symbol='NSE:S007'", (json.dumps(data),))
    orb.db.commit()
    watch = orb.build_watchlist()
    assert watch["coverage"]["coverage_pct"] == 100.0 and watch["coverage"]["missing"] == []
    checks = [c["name"] for c in watch["rvol"]["rows"]["S007"]["checks"]]
    assert "spread_pct" not in checks  # no order book yet: the spread is the engine's job at entry, not a gap


def test_a_last_price_quote_that_is_old_is_stale(orb, clock):
    import json
    names = hundred(orb, clock)
    go_stale(orb, clock, names, ["S007"])
    row = orb.db.execute("SELECT data FROM quotes WHERE symbol='NSE:S007'").fetchone()
    orb.db.execute("UPDATE quotes SET data=? WHERE symbol='NSE:S007'", (json.dumps({**json.loads(row["data"]), "book": "last"}),))
    orb.db.commit()
    with pytest.raises(ValueError, match="S007: stale_quote"):
        orb.build_watchlist()


def test_stale_is_a_distinct_reason_and_the_arithmetic_holds_with_all_five(orb, clock):
    names = [f"Q{i}" for i in range(8)]
    orb.cfg["universe"]["equities"] = names + names[:3]  # duplicates on purpose
    orb.cfg["selection"]["min_coverage_pct"] = 0
    load(orb, clock, names=names[:7], skip=["Q0"], no_today=["Q1"], short=["Q2"])  # Q7 is never loaded at all
    go_stale(orb, clock, names[:7], ["Q3"])  # Q3: its quote is now stale; everyone else is refreshed
    orb.db.execute("DELETE FROM quotes WHERE symbol='NSE:Q4'")  # Q4: no quote at all (after the refresh, which re-adds it)
    orb.db.commit()
    cov = orb.build_watchlist()["coverage"]
    assert cov["by_reason"] == {"missing_today_candle": 1, "no_candles": 1, "no_quote_or_token": 2,
                                "short_history": 1, "stale_quote": 1}
    reasons = {m["symbol"]: m["reason"] for m in cov["missing"]}
    assert reasons["Q3"] == "stale_quote" and reasons["Q0"] == "no_candles" and reasons["Q1"] == "missing_today_candle"
    assert reasons["Q2"] == "short_history" and reasons["Q4"] == "no_quote_or_token" and reasons["Q7"] == "no_quote_or_token"
    assert cov["expected"] == 8 and cov["gaps"] == len(reasons) == sum(cov["by_reason"].values())
    assert cov["usable"] == cov["expected"] - cov["gaps"]


def test_a_name_with_two_problems_is_counted_once_under_the_earlier_reason(orb, clock):
    orb.cfg["selection"]["min_coverage_pct"] = 0
    load(orb, clock, short=["ITC"])
    go_stale(orb, clock, NAMES, ["ITC"])  # ITC is both short-history and stale: one gap, reason short_history
    cov = orb.build_watchlist()["coverage"]
    assert cov["missing"] == [{"symbol": "ITC", "reason": "short_history"}] and cov["gaps"] == 1 and cov["usable"] == 4
