#!/usr/bin/env python3
"""PreToolUse hook: refuse `gh pr create` until Gemini has reviewed the current commit (ops/pr_review.py).

It proves a review ran, not that its findings were fixed.
"""
import json
import re
import subprocess
import sys
from pathlib import Path


def opens_pr(command: str) -> bool:
    return bool(re.search(r"\bgh\b[^\n;&|]*?\bpr\s+(create|new)\b", command))


def problem(command: str, reviews: Path, head: str) -> str | None:
    if not opens_pr(command) or (reviews / f"{head}.md").exists():
        return None
    return (f"PR blocked: no Gemini review of commit {head[:7]}. Run `python3 ops/pr_review.py`, "
            "read and act on the findings, then create the PR.")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    raw = sys.stdin.read()
    try:
        command = json.loads(raw).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        command = raw  # unreadable input: block only if it looks like opening a PR
    if not opens_pr(command):
        return 0
    try:
        message = problem(command, Path(git("rev-parse", "--absolute-git-dir")) / "pr-review", git("rev-parse", "HEAD"))
    except Exception as e:  # only exit code 2 blocks: a crash must not let the PR through
        message = f"PR blocked: the review gate itself failed ({type(e).__name__})."
    if message:
        print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
