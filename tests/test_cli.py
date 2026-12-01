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
