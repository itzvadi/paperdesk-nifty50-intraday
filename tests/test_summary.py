from paperdesk import summary
from tests.test_equity import put, trade


class Prices:
    def __init__(self, **v):
        self.v = v

    def live(self, stock=None):
        return {"price": self.v.get(stock or "NIFTY"), "error": None}


def test_summary_lists_each_trade_with_kite_pnl_age_and_a_free_estimate(desk, clock):
    put(desk, clock)
    put(desk, clock, symbol="NSE:TCS")
    desk.submit({"cycle_id": "a", "market_view": "v", "decisions": [trade(), trade(symbol="NSE:TCS", side="SELL", stop=1010, target=970)]})
    clock.now = clock.now.replace(minute=5)
    text = summary.text(desk, Prices(INFY=1010.0, TCS=990.0, NIFTY=25900.0))
    lines = text.splitlines()
    assert "NIFTY 25900" in lines[0] and "Day P&L" in lines[0]
    infy = next(line for line in lines if "INFY" in line)
    assert "5m old" in infy and "live est" in infy and "+" in infy.split("live est")[1]
    assert any("TCS" in line and "live est" in line for line in lines)


def test_summary_when_flat(desk):
    assert "No open trades" in summary.text(desk, Prices())


def test_a_heartbeat_written_this_second_counts_as_the_watcher_being_on(desk, clock):
    (desk.dir / "watcher.json").write_text('{"ts": "%s"}' % clock.now.isoformat())
    assert "watcher on" in summary.text(desk, Prices()).splitlines()[0]
