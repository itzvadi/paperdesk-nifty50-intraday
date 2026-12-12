"""A pull request needs a Gemini review of the exact commit being proposed."""
import sys

from conftest import ROOT

sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
import pr_gate as g  # noqa: E402


def test_pr_commands_are_recognised():
    for cmd in ("gh -R me/repo pr create", "gh pr create --fill", "git push -u origin x && gh pr create -t a -b b", "gh  pr   new"):
        assert g.opens_pr(cmd), cmd
    for cmd in ("gh pr view 3", "gh pr list", "git log"):
        assert not g.opens_pr(cmd), cmd


def test_blocked_without_a_review_of_this_commit(tmp_path):
    assert "ops/pr_review.py" in g.problem("gh pr create", tmp_path, "abc123")
    (tmp_path / "old999.md").write_text("review")
    assert g.problem("gh pr create", tmp_path, "abc123")


def test_allowed_once_the_commit_is_reviewed_and_other_commands_pass(tmp_path):
    (tmp_path / "abc123.md").write_text("review")
    assert g.problem("gh pr create", tmp_path, "abc123") is None
    assert g.problem("ls", tmp_path, "zzz") is None


def test_a_broken_gate_blocks_the_pr_and_leaves_other_commands_alone(monkeypatch):
    import io
    import json

    def broken(*args):
        raise OSError("no git")
    monkeypatch.setattr(g, "git", broken)
    for command, code in (("gh pr create", 2), ("ls", 0)):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_input": {"command": command}})))
        assert g.main() == code


def test_unreadable_hook_input_blocks_only_a_pr_command(monkeypatch, tmp_path):
    import io

    monkeypatch.setattr(g, "git", lambda *args: str(tmp_path) if "--absolute-git-dir" in args else "unreviewed")

    for raw, code in (("not json: gh pr create", 2), ("not json: ls", 0)):
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
        assert g.main() == code
