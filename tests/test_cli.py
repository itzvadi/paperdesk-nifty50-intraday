import json

from paperdesk import cli
from tests.test_engine import lose_once


def test_review_appends_the_lesson_to_the_journal(desk, feed, tmp_path, monkeypatch, capsys):
    lose_once(desk, feed, "c1")
    journal = tmp_path / "lessons.md"
    monkeypatch.setattr(cli, "open_desk", lambda: desk)
    monkeypatch.setattr(cli, "JOURNAL", journal)
    assert cli.main(["review", "1", "--outcome", "stopped", "--lesson", "wait for the retest"]) == 0
    assert "#1 breakout" in journal.read_text() and "wait for the retest" in journal.read_text()
    assert json.loads(capsys.readouterr().out) == {"reviewed": 1}


def test_cli_submit_refuses_a_cycle_without_both_market_verdicts_when_fno_is_on(desk, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "open_desk", lambda: desk)
    f = tmp_path / "d.json"
    f.write_text(json.dumps({"cycle_id": "z", "market_view": "v", "decisions": [], "fno": "no trade"}))
    assert cli.main(["submit", str(f)]) == 2
    assert "equity" in capsys.readouterr().err
    f.write_text(json.dumps({"cycle_id": "z", "market_view": "v", "decisions": [], "fno": "no trade", "equity": "none"}))
    assert cli.main(["submit", str(f)]) == 0
