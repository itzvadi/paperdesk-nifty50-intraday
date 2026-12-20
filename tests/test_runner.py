"""The unattended runner removes operating-chain misses without changing orb15 rules."""
import os
import stat

import pytest

from paperdesk.runner import auto_cycle, funnel
from paperdesk.secrets import EnvFileSecrets, env_name
from tests.conftest import equity_quote
from tests.test_watchlist import store


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    store(desk, clock)
    return desk


def break_quote(desk, clock):
    desk.ingest({"data": {"NSE:INFY": equity_quote(clock, 1004.0, 1004.1)}})


def test_auto_builds_watchlist_waits_for_break_then_fills_once(orb, clock):
    first = auto_cycle(orb)
    assert first["watchlist"] == ["INFY"]
    assert first["submitted"] == []
    assert first["waiting"][0]["reason"] == "opening range not broken"

    break_quote(orb, clock)
    second = auto_cycle(orb)
    assert second["submitted"][0]["status"] == "filled"
    assert second["funnel"]["positions"] == {"open": 1}

    third = auto_cycle(orb)
    assert third["submitted"] == []
    assert third["waiting"][0]["reason"] == "already attempted today"


def test_auto_respects_approval_by_default_and_explicit_paper_approval(orb, clock):
    orb.cfg["approval"] = {"required": True, "timeout_minutes": 5}
    auto_cycle(orb)  # build the watchlist before replacing the quote
    break_quote(orb, clock)
    pending = auto_cycle(orb)
    assert pending["submitted"][0]["status"] == "pending"
    assert pending["funnel"]["tickets"] == {"pending": 1}
    # A later cycle must not create a duplicate ticket while approval is outstanding.
    assert auto_cycle(orb, approve_paper=True)["submitted"] == []


def test_auto_can_approve_a_paper_ticket_when_explicitly_asked(orb, clock):
    orb.cfg["approval"] = {"required": True, "timeout_minutes": 5}
    auto_cycle(orb)  # build the watchlist before replacing the quote
    break_quote(orb, clock)
    out = auto_cycle(orb, approve_paper=True)
    assert out["submitted"][0]["status"] == "filled"
    assert out["funnel"]["tickets"] == {"filled": 1}


def test_funnel_counts_watchlist_rejection_reasons(orb, clock):
    orb.build_watchlist()
    out = funnel(orb)
    assert out["watchlist_built"] is True
    assert out["listed"] == ["INFY"]
    assert out["assessed"] >= 1
    assert isinstance(out["watchlist_rejection_reasons"], dict)


def test_env_secrets_and_private_token_cache(tmp_path):
    service = "paperdesk-indmoney-client-id"
    store_ = EnvFileSecrets(tmp_path, environ={env_name(service): "from-env"})
    assert env_name(service) == "PAPERDESK_SECRET_PAPERDESK_INDMONEY_CLIENT_ID"
    assert store_.get(service) == "from-env"
    store_.set("paperdesk-indmoney-token", "cached")
    assert store_.get("paperdesk-indmoney-token") == "cached"
    assert stat.S_IMODE(os.stat(tmp_path / "secrets.json").st_mode) == 0o600
    store_.delete("paperdesk-indmoney-token")
    assert store_.get("paperdesk-indmoney-token") is None


@pytest.mark.parametrize("reason,label", [
    ("chasing: 2.50 beyond the 1004 break is over 0.25R of the list's stop", "chase_limit"),
    ("charges 1.20 a share are too large against a stop of 4.00", "charges"),
    ("stop 1.40% from the break is outside 0.3-1.0%", "stop_distance"),
    ("reward:risk after charges is below 1.5", "reward_risk_after_charges"),
])
def test_funnel_reason_labels(reason, label):
    from paperdesk.runner import _category
    assert _category(reason) == label


def test_a_rejected_break_is_not_retried_next_minute(orb, clock):
    auto_cycle(orb)  # build watchlist
    # Break has run too far: rejected for chasing.
    orb.ingest({"data": {"NSE:INFY": equity_quote(clock, 1006.4, 1006.5)}})
    first = auto_cycle(orb)
    assert first["submitted"][0]["status"] == "rejected"
    assert "chasing" in first["submitted"][0]["reasons"][0]
    # Price comes back inside the chase limit; still no second attempt today.
    break_quote(orb, clock)
    second = auto_cycle(orb)
    assert second["submitted"] == []
    assert second["waiting"][0]["reason"] == "already attempted today"
    assert second["funnel"]["entry_rejection_reasons"] == {"chase_limit": 1}


def test_funnel_expires_stale_pending_tickets(orb, clock):
    orb.cfg["approval"] = {"required": True, "timeout_minutes": 5}
    auto_cycle(orb)
    break_quote(orb, clock)
    assert auto_cycle(orb)["submitted"][0]["status"] == "pending"
    clock.now = clock.now.replace(minute=45)  # 14 minutes later, past the 5-minute window
    out = funnel(orb)
    assert out["tickets"] == {"expired": 1}


def test_layered_secrets_override_only_set_keys(tmp_path):
    from paperdesk.secrets import LayeredSecrets

    class Fake:
        def __init__(self, values):
            self.values = dict(values)

        def get(self, service):
            return self.values.get(service)

        def set(self, service, value):
            self.values[service] = value

        def delete(self, service):
            self.values.pop(service, None)

    layered = LayeredSecrets(Fake({"a": "env"}), Fake({"a": "keychain", "b": "keychain"}))
    assert layered.get("a") == "env"
    assert layered.get("b") == "keychain"


def test_a_halt_rejection_does_not_use_up_the_days_attempt(orb, clock):
    auto_cycle(orb)  # build watchlist
    break_quote(orb, clock)
    orb.halt("test halt")
    halted = auto_cycle(orb)
    assert halted["submitted"][0]["status"] == "rejected"
    assert "halted" in halted["submitted"][0]["reasons"][0]
    orb.resume()
    retried = auto_cycle(orb)
    assert retried["submitted"][0]["status"] == "filled"


def test_watchlist_build_retries_instead_of_freezing_empty_when_today_missing(orb, clock):
    from tests.test_watchlist import history, store
    # History without today's 09:15 candle (09:00 sync + no collector bars yet).
    bars = [b for b in history(daily_range=32) if not b["ts"].startswith("2026-12-01")]
    store(orb, clock, bars=bars)
    orb.db.execute("DELETE FROM candles WHERE ts LIKE '2026-12-01%'")
    orb.db.commit()
    with pytest.raises(ValueError, match="09:15 candle missing"):
        orb.build_watchlist()
    assert orb.watchlist() is None  # nothing frozen; next cycle can retry
    store(orb, clock)  # opening candle lands
    assert [r["symbol"] for r in orb.build_watchlist()["list"]] == ["INFY"]


def test_opening_candle_built_from_collector_1minute_bars(orb, clock):
    from tests.test_watchlist import NIFTY, history, store
    bars = [b for b in history(daily_range=32) if not b["ts"].startswith("2026-12-01")]
    store(orb, clock, bars=bars)
    # Collector 1-minute bars 09:15-09:29 aggregating to O1000 H1004 L999 C1003, vol 300k.
    rows = []
    for minute in range(15, 30):
        rows.append((408065, "1minute", f"2026-12-01T09:{minute:02d}:00+05:30",
                     1000 if minute == 15 else 1001, 1004 if minute == 20 else 1002,
                     999 if minute == 18 else 1000, 1003 if minute == 29 else 1001, 20_000))
    # NIFTY opening candle from 1-minute bars too.
    nifty_today = [b for b in NIFTY if b["ts"].startswith("2026-12-01")][0]
    for minute in range(15, 30):
        rows.append((256265, "1minute", f"2026-12-01T09:{minute:02d}:00+05:30",
                     nifty_today["open"], nifty_today["high"], nifty_today["low"],
                     nifty_today["close"], 0))
    orb.db.execute("DELETE FROM candles WHERE interval='15minute' AND ts LIKE '2026-12-01%'")
    orb.put_candles(rows)
    assert [r["symbol"] for r in orb.build_watchlist()["list"]] == ["INFY"]


def test_fallback_volume_is_flagged_and_not_filtered(orb, clock):
    from tests.test_watchlist import NIFTY, history, store
    bars = [b for b in history(daily_range=32) if not b["ts"].startswith("2026-12-01")]
    store(orb, clock, bars=bars)
    rows = [(408065, "1minute", f"2026-12-01T09:{m:02d}:00+05:30",
             1000 if m == 15 else 1001, 1004 if m == 20 else 1002,
             999 if m == 18 else 1000, 1003 if m == 29 else 1001, 10_000) for m in range(15, 30)]
    nifty_today = [b for b in NIFTY if b["ts"].startswith("2026-12-01")][0]
    rows += [(256265, "1minute", f"2026-12-01T09:{m:02d}:00+05:30",
              nifty_today["open"], nifty_today["high"], nifty_today["low"], nifty_today["close"], 0)
             for m in range(15, 30)]
    orb.db.execute("DELETE FROM candles WHERE interval='15minute' AND ts LIKE '2026-12-01%'")
    orb.put_candles(rows)
    out = auto_cycle(orb)
    # Fallback-built candle: listed and flagged, traded-value floor still met.
    assert out["watchlist"] == ["INFY"]
    assert out["funnel"]["fallback_1m"] == ["INFY"]


def test_pending_review_block_is_visible_in_auto_and_funnel(orb, clock):
    auto_cycle(orb)
    break_quote(orb, clock)
    assert auto_cycle(orb)["submitted"][0]["status"] == "filled"
    # Close it at target, leaving it unreviewed.
    orb.ingest({"data": {"NSE:INFY": equity_quote(clock, 1021.0, 1021.1)}})
    orb.mark()
    out = auto_cycle(orb)
    assert any("paperdesk review" in str(b) for b in out["blocked"])
    assert out["funnel"]["pending_review"]
    assert "paperdesk review" in out["funnel"]["review_block"]


def test_illiquid_fallback_name_does_not_make_the_list(orb, clock):
    from tests.test_watchlist import NIFTY, history, store
    bars = [b for b in history(daily_range=32) if not b["ts"].startswith("2026-12-01")]
    store(orb, clock, bars=bars)
    # ~1,500 shares in the first 15 minutes: traded value far below the floor.
    rows = [(408065, "1minute", f"2026-12-01T09:{m:02d}:00+05:30",
             1000 if m == 15 else 1001, 1004 if m == 20 else 1002,
             999 if m == 18 else 1000, 1003 if m == 29 else 1001, 100) for m in range(15, 30)]
    nifty_today = [b for b in NIFTY if b["ts"].startswith("2026-12-01")][0]
    rows += [(256265, "1minute", f"2026-12-01T09:{m:02d}:00+05:30",
              nifty_today["open"], nifty_today["high"], nifty_today["low"], nifty_today["close"], 0)
             for m in range(15, 30)]
    orb.db.execute("DELETE FROM candles WHERE interval='15minute' AND ts LIKE '2026-12-01%'")
    orb.put_candles(rows)
    out = auto_cycle(orb)
    assert out["watchlist"] == []
    assert out["funnel"]["watchlist_rejection_reasons"].get("traded_value") == 1


def test_funnel_counts_quote_and_breakout_signals(orb, clock):
    auto_cycle(orb)  # build watchlist; quote is inside the range
    quiet = auto_cycle(orb)["funnel"]["signals"]
    assert quiet["valid_quote"] >= 1 and quiet["breakout"] == 0
    break_quote(orb, clock)
    out = auto_cycle(orb)["funnel"]["signals"]
    assert out["breakout"] == 1
    assert out["by_symbol"]["INFY"]["breakout"] == 1


def test_funnel_counts_stale_quote_blocks(orb, clock):
    auto_cycle(orb)
    clock.now = clock.now.replace(minute=50)  # the stored quote is now older than max_quote_age_seconds
    out = auto_cycle(orb)
    assert out["blocked"]
    signals = out["funnel"]["signals"]
    assert signals["blocked"] == {"stale_quote": 1}
    assert signals["breakout"] == 0
