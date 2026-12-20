"""The README and operator guide describe the system as it is: 100 names, the INDmoney collector, the minute-by-minute
runner, the 100% coverage policy, and the negative replay verdict with the production gate not passed."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text()
OPS = (ROOT / "docs" / "unattended-paper.md").read_text()


def test_the_readme_no_longer_describes_fifty_names_or_a_ten_minute_loop():
    for stale in ("all 50 stocks", "the 50 names", "Every 10 minutes", "every 10 minutes", "/loop 10m",
                  "once per cycle (about 10 minutes)", "NSE holidays are not listed", "ruff check .         # lint"):
        assert stale not in README, stale


def test_the_operator_guide_no_longer_points_at_the_old_branch():
    for stale in ("fix/unattended-paper-runner", "PR #2", "once PR"):
        assert stale not in OPS, stale
    assert "git checkout main" in OPS


def test_the_readme_describes_the_current_system():
    for fact in ("100 names", "INDmoney collector", "paperdesk auto", "100% coverage", "min_coverage_pct",
                 "one stale quote", "2027", "tentative", "0.05%"):
        assert fact.lower() in README.lower(), fact


def test_the_operator_guide_states_the_coverage_consequence_and_the_holidays():
    for fact in ("100% coverage", "one stale quote", "no watchlist", "2027", "tentative", "builds_detail"):
        assert fact.lower() in OPS.lower(), fact


def test_the_negative_verdict_and_the_unpassed_gate_are_prominent():
    top = README[:README.index("## Contents")]  # before the table of contents, so a reader cannot miss it
    assert "-0.12R" in top and "not passed" in top.lower() and "production gate" in top.lower()
    assert "-0.12R" in README and "has **not** passed its production gate" in README
