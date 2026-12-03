from datetime import datetime, timedelta

import pytest

from paperdesk import indmoney
from paperdesk.engine import IST
from paperdesk.indmoney_auth import TokenError

CSV_HEAD = "EXCH,SEGMENT,SECURITY_ID,INSTRUMENT_NAME,EXPIRY_CODE,TRADING_SYMBOL,SERIES\n"


def csv_for(names, start=1000):
    rows = [f"NSE,E,{start + i},EQUITY,0,{n},EQ" for i, n in enumerate(names)]
    rows.append("BSE,E,5,EQUITY,0,INFY,A")  # not NSE EQ: must be ignored
    return CSV_HEAD + "\n".join(rows) + "\n"


class FakeGet:
    def __init__(self, responder):
        self.responder, self.calls = responder, []

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        return self.responder(path, params)


def client(get):
    return indmoney.Client(lambda: "dummy-token", get, sleep=lambda s: None)


def test_ids_map_all_fifty_and_report_missing(tmp_path):
    names = [f"S{i}" for i in range(50)]
    g = FakeGet(lambda p, q: (200, csv_for(names)))
    assert client(g).ids(names, tmp_path) == {n: 1000 + i for i, n in enumerate(names)}
    with pytest.raises(ValueError, match="NOPE"):
        client(FakeGet(lambda p, q: (200, csv_for(names)))).ids(names + ["NOPE"], tmp_path / "x")


def test_ids_are_cached_per_day(tmp_path):
    g = FakeGet(lambda p, q: (200, csv_for(["A"])))
    c = client(g)
    c.ids(["A"], tmp_path)
    c.ids(["A"], tmp_path)
    assert len(g.calls) == 1


def candle_reply(ids, ts_list):
    return 200, {"success": True, "data": {f"NSE_{i}": {"candles": [
        {"ts": t, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10} for t in ts_list]} for i in ids}}


def test_history_batches_five_codes_and_pages_windows():
    g = FakeGet(lambda p, q: candle_reply([int(x.split("_")[1]) for x in q["scrip-codes"].split(",")], [1796204700]))
    end = datetime(2026, 12, 3, 15, 30, tzinfo=IST)
    client(g).history(list(range(12)), "15minute", end - timedelta(days=15), end)
    sizes = [len(q["scrip-codes"].split(",")) for _, q in g.calls]
    assert sorted(set(sizes)) == [2, 5] and sum(sizes) == 12 * 3  # 12 ids, 3 batches; 15 days at a 7-day cap = 3 windows
    assert all((int(q["end_time"]) - int(q["start_time"])) <= 7 * 86400 * 1000 for _, q in g.calls)
    assert all(p == "/market/historical/15minute" for p, _ in g.calls)


def test_history_converts_epoch_seconds_to_ist_iso_and_dedupes():
    g = FakeGet(lambda p, q: candle_reply([7], [1796204700, 1796204700]))
    end = datetime(2026, 12, 3, 15, 30, tzinfo=IST)
    rows = client(g).history([7], "15minute", end - timedelta(days=1), end)
    assert rows == [(7, "15minute", "2026-12-02T15:15:00+05:30", 1, 2, 0.5, 1.5, 10)]


def test_index_uses_nidx_prefix():
    g = FakeGet(lambda p, q: (200, {"success": True, "data": {"NIDX_40000001": {"candles": [
        {"ts": 1796204700, "o": 1, "h": 2, "l": 1, "c": 2, "v": 0}]}}}))
    end = datetime(2026, 12, 3, 15, 30, tzinfo=IST)
    rows = client(g).history([indmoney.INDEX_ID], "15minute", end - timedelta(days=1), end, index=True)
    assert g.calls[0][1]["scrip-codes"] == "NIDX_40000001" and rows[0][0] == indmoney.INDEX_ID


def test_403_raises_token_error_without_retry():
    g = FakeGet(lambda p, q: (403, "forbidden"))
    end = datetime(2026, 12, 3, 15, 30, tzinfo=IST)
    with pytest.raises(TokenError):
        client(g).history([1], "15minute", end - timedelta(days=1), end)
    assert len(g.calls) == 1


def test_5xx_is_retried_once():
    replies = iter([(503, "x"), candle_reply([1], [1796204700])])
    g = FakeGet(lambda p, q: next(replies))
    end = datetime(2026, 12, 3, 15, 30, tzinfo=IST)
    assert len(client(g).history([1], "15minute", end - timedelta(days=1), end)) == 1
    assert len(g.calls) == 2


def test_token_is_sent_only_as_the_authorization_param():
    g = FakeGet(lambda p, q: candle_reply([1], [1796204700]))
    end = datetime(2026, 12, 3, 15, 30, tzinfo=IST)
    client(g).history([1], "15minute", end - timedelta(days=1), end)
    assert g.calls[0][1]["Authorization"] == "dummy-token"
    assert "dummy-token" not in g.calls[0][0]
