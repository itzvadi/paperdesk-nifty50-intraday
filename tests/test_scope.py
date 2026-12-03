"""Equity intraday is the whole scope: F&O cannot be proposed, priced, charged or configured."""
import re

import pytest

from paperdesk import models
from paperdesk.costs import leg_cost
from tests.conftest import INFY, ROOT, equity_quote


@pytest.mark.parametrize("decision", [
    {"structure": "FUT", "symbol": "NFO:NIFTY26DECFUT", "side": "BUY", "stop": 1, "target": 2},
    {"structure": "OPTION", "symbol": "NFO:NIFTY26D0826000CE", "stop": 1, "target": 2},
    {"structure": "SPREAD", "buy": "NFO:A", "sell": "NFO:B"},
])
def test_futures_options_and_spreads_cannot_be_proposed(desk, decision):
    order = {"action": "open", "setup": "s", "rationale": "r", "invalidation": "i", **decision}
    with pytest.raises(ValueError):
        desk.submit({"cycle_id": "x", "market_view": "v", "decisions": [order]})


def test_a_cycle_has_one_equity_verdict_and_no_fno_verdict():
    assert "fno" not in models.Batch.model_fields and "equity" in models.Batch.model_fields
    with pytest.raises(ValueError):
        models.Batch.model_validate({"cycle_id": "x", "market_view": "v", "fno": "NO TRADE", "decisions": []})


def test_only_equity_charges_exist():
    assert leg_cost("EQ", "BUY", 100, 1000) > 0
    for segment in ("OPT", "FUT"):
        with pytest.raises(ValueError):
            leg_cost(segment, "BUY", 1, 1)


def test_ingest_counts_only_quotes_and_candles(desk, clock):
    assert desk.ingest({"data": {INFY: equity_quote(clock, 99, 100)}}) == {"quotes": 1, "candles": 0}


def test_the_config_has_no_fno_settings(cfg):
    assert "scope" not in cfg and "underlyings" not in cfg["universe"]
    assert not {"futures_margin_pct", "max_option_premium_pct", "min_days_to_expiry"} & cfg["risk"].keys()
    assert not {"slippage_pct_futures", "slippage_pct_options"} & cfg["fills"].keys()


def test_no_fno_code_is_left_in_the_package():
    words = re.compile(r"\bFUT\b|\bOPTION\b|\bSPREAD\b|\bNFO\b|(?i:BANKNIFTY|lot_size|expiry|strike|option_chain|futures)")
    files = [*(ROOT / "paperdesk").glob("*.py"), ROOT / ".claude/hooks/capture_market.py", ROOT / "paperdesk/dashboard.html"]
    found = {f.name: sorted({m.group(0) for m in words.finditer(f.read_text())}) for f in files}
    assert {k: v for k, v in found.items() if v} == {}


ORDER_WORDS = re.compile(r"(?i)/orders?\b|place_?order|smart_orders|/gtt|ws-order-updates|modify_?order|cancel_?order")


def test_no_order_endpoints_in_code():
    files = [*(ROOT / "paperdesk").glob("*.py"), *(ROOT / ".claude/hooks").glob("*.py")]
    found = {f.name: sorted({m.group(0) for m in ORDER_WORDS.finditer(f.read_text())}) for f in files}
    assert {k: v for k, v in found.items() if v} == {}


def test_token_endpoint_only_in_auth_module():
    hits = [f.name for f in (ROOT / "paperdesk").glob("*.py") if "generate/token" in f.read_text()]
    assert hits == ["indmoney_auth.py"]


def test_kite_order_tools_stay_denied():
    import json
    deny = json.loads((ROOT / ".claude/settings.json").read_text())["permissions"]["deny"]
    assert {"mcp__claude_ai_Kite_Zerodha__orders", "mcp__claude_ai_Kite_Zerodha__gtt"} <= set(deny)
