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
