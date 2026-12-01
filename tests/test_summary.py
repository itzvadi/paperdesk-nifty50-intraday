from paperdesk import summary
from tests.test_engine import buy_option, submit
from tests.test_equity import put, trade


class Prices:
    def __init__(self, **v):
        self.v = v

    def live(self, stock=None):
        return {"price": self.v.get(stock or "NIFTY"), "error": None}


def test_summary_lists_each_trade_with_kite_pnl_age_and_a_free_estimate_for_equity(desk, clock, feed):
    put(desk, clock)
    submit(desk, trade(), cycle="a") if False else desk.submit({"cycle_id": "a", "market_view": "v", "decisions": [trade()]})
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option(), cycle="b")
    clock.now = clock.now.replace(minute=5)
    text = summary.text(desk, Prices(INFY=1010.0, NIFTY=25900.0))
    lines = text.splitlines()
    assert "NIFTY 25900" in lines[0] and "Day P&L" in lines[0]
    equity = next(line for line in lines if "INFY" in line)
    assert "5m old" in equity and "live est" in equity and "+" in equity.split("live est")[1]
    option = next(line for line in lines if "NIFTY26D" in line)
    assert "live est" not in option          # no free option prices, so no invented figure


def test_summary_when_flat(desk):
    assert "No open trades" in summary.text(desk, Prices())
