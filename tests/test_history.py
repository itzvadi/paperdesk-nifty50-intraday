"""Long Kite history replies arrive as saved files (the hook sees nothing); `load-history` reads them into the desk."""
import json

from paperdesk import cli


def reply(days):
    rows = [{"date": f"2026-06-{d:02d}T09:15:00+05:30", "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1000 + d, "oi": 0}
            for d in days]
    return {"data": rows, "meta": {"timezone": "Asia/Kolkata"}}


def test_load_history_stores_candles_from_a_saved_reply(desk, tmp_path, monkeypatch, capsys):
    f = tmp_path / "reply.json"
    f.write_text(json.dumps(reply([1, 2, 3])))
    monkeypatch.setattr(cli, "open_desk", lambda: desk)
    assert cli.main(["load-history", str(f), "--token", "738561", "--interval", "15minute"]) == 0
    assert json.loads(capsys.readouterr().out)["candles"] == 3
    assert [r["volume"] for r in desk._bars(738561)] == [1001, 1002, 1003]


def test_load_history_twice_does_not_duplicate(desk, tmp_path, monkeypatch, capsys):
    f = tmp_path / "reply.json"
    f.write_text(json.dumps(reply([1, 2])))
    monkeypatch.setattr(cli, "open_desk", lambda: desk)
    for _ in range(2):
        cli.main(["load-history", str(f), "--token", "5", "--interval", "15minute"])
    assert len(desk._bars(5)) == 2


def test_load_history_refuses_a_file_with_no_candles(desk, tmp_path, monkeypatch, capsys):
    f = tmp_path / "reply.json"
    f.write_text(json.dumps({"data": []}))
    monkeypatch.setattr(cli, "open_desk", lambda: desk)
    assert cli.main(["load-history", str(f), "--token", "5", "--interval", "15minute"]) == 2
