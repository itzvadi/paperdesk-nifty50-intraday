"""The funnel keeps the 09:31 build's rejection detail after the one permitted 10:30 refresh and shows both builds."""
import pytest

from paperdesk.runner import funnel
from tests.conftest import equity_quote
from tests.test_watchlist import TODAY, history, store

TOKEN = 408065


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    return desk


def refresh_today_bar(desk, volume):
    for b in history(volume_today=volume):
        if b["ts"].startswith(TODAY.isoformat()):
            desk.ingest({"data": [{"date": b["ts"], **{k: b[k] for k in ("open", "high", "low", "close", "volume")}}]},
                        {"mode": "historical", "instrument_token": TOKEN, "interval": "15minute"})


def build_then_refresh(orb, clock):
    store(orb, clock, bars=history(volume_today=120_000, daily_range=32))  # 09:31: too little volume
    orb.build_watchlist()
    refresh_today_bar(orb, 300_000)  # by 10:30 the volume is there, but the spread has widened
    clock.now = clock.now.replace(hour=10, minute=30)
    q = equity_quote(clock, 1002.0, 1004.0)
    q["instrument_token"] = TOKEN
    orb.ingest({"data": {"NSE:INFY": q}})
    return orb.build_watchlist()


def test_after_the_refresh_the_funnel_shows_both_builds_and_their_own_reasons(orb, clock):
    assert build_then_refresh(orb, clock)["builds"] == 2
    f = funnel(orb)
    first, latest = f["builds_detail"]
    assert (first["build"], latest["build"]) == (1, 2)
    assert first["built_at"][11:16] == "09:31" and latest["built_at"][11:16] == "10:30"
    assert first["rejection_reasons"]["relative_volume"] == 1  # the 09:31 detail survives the refresh
    assert "spread" not in first["rejection_reasons"] and "relative_volume" not in latest["rejection_reasons"]
    assert latest["rejection_reasons"]["spread"] == 1
    assert first["missing_history"] == latest["missing_history"] == 99  # the other 99 universe names have no history here
    assert first["assessed"] == latest["assessed"] == 1 and first["listed"] == latest["listed"] == []


def test_the_existing_funnel_fields_still_describe_the_latest_build(orb, clock):
    build_then_refresh(orb, clock)
    f = funnel(orb)
    assert f["watchlist_rejection_reasons"]["spread"] == 1 and "relative_volume" not in f["watchlist_rejection_reasons"]
    assert f["watchlist_builds"] == 2 and f["watchlist_built_at"][11:16] == "10:30"


def test_the_first_build_detail_is_stored_once_and_not_rewritten_by_reading(orb, clock):
    build_then_refresh(orb, clock)
    a = funnel(orb)["builds_detail"][0]
    for _ in range(3):
        funnel(orb)
    assert funnel(orb)["builds_detail"][0] == a
    assert orb.watchlist()["first_build"]["built_at"] == a["built_at"]


def test_a_single_build_shows_one_entry(orb, clock):
    store(orb, clock, bars=history(volume_today=120_000, daily_range=32))
    orb.build_watchlist()
    (only,) = funnel(orb)["builds_detail"]
    assert only["build"] == 1 and only["rejection_reasons"]["relative_volume"] == 1


def test_a_day_with_no_watchlist_has_no_builds(orb):
    assert funnel(orb)["builds_detail"] == []


def test_a_refresh_of_an_older_unrecorded_first_build_says_so_instead_of_inventing_it(orb, clock):
    """Watchlists stored before this field existed have two builds but no first-build detail."""
    build_then_refresh(orb, clock)
    import json
    row = orb.db.execute("SELECT data FROM watchlists").fetchone()
    data = json.loads(row["data"])
    data.pop("first_build")
    orb.db.execute("UPDATE watchlists SET data=?", (json.dumps(data),))
    orb.db.commit()
    first, latest = funnel(orb)["builds_detail"]
    assert first == {"build": 1, "available": False, "note": "first-build detail was not stored by the version that built it"}
    assert latest["build"] == 2 and latest["rejection_reasons"]["spread"] == 1
