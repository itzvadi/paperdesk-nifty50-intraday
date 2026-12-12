#!/usr/bin/env python3
"""Have Gemini review the commits a pull request would contain: python3 ops/pr_review.py [base].

Only the diff of committed files is sent. The review is saved under .git/pr-review/<commit>.md,
which .claude/hooks/pr_gate.py requires before `gh pr create`.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ALLOWED_ROOT = Path.home() / "Documents" / "08_Vadi_projects"  # gemini-ask only reads under here
TASK = ("Review diff.patch, the changes of a pull request on a paper-only NSE intraday desk. List real bugs, risks, "
        "leaked secrets and contradictions, most severe first, at most 8, each with file, line and a one-line fix. "
        "Say 'no findings' if there are none. Under 400 words. Do not edit any file.")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "main"
    head = git("rev-parse", "HEAD")
    diff = git("diff", "-D", f"{base}...HEAD")  # -D: deleted files by name, not content
    if not diff:
        print(f"nothing to review against {base}")
        return 1
    with tempfile.TemporaryDirectory(prefix="_gemini-pr.", dir=ALLOWED_ROOT) as folder:
        (Path(folder) / "diff.patch").write_text(diff)
        run = subprocess.run(["gemini-ask", "--dir", folder, TASK], capture_output=True, text=True)
    print(run.stdout or run.stderr)
    if run.returncode or not run.stdout.strip():
        print(f"review failed (gemini-ask exit {run.returncode}); the pull request stays blocked", file=sys.stderr)
        return run.returncode or 1
    out = Path(git("rev-parse", "--absolute-git-dir")) / "pr-review"
    out.mkdir(exist_ok=True)
    (out / f"{head}.md").write_text(run.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
