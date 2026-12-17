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
