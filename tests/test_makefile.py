"""make setup is idempotent, and make test lints only tracked code so an untracked local folder cannot fail it."""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")


def script(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def box(tmp_path):
    shutil.copy(ROOT / "Makefile", tmp_path / "Makefile")
    (tmp_path / "bin").mkdir()
    log = tmp_path / "uv.log"
    # Behaves like uv 0.10: `uv venv` refuses an existing .venv (exit 2); everything is recorded.
    script(tmp_path / "bin" / "uv", f'''echo "$*" >> "{log}"
if [ "$1" = venv ] && [ -d .venv ]; then echo "error: A virtual environment already exists at .venv. Use --clear" >&2; exit 2; fi
if [ "$1" = venv ]; then mkdir -p .venv/bin; ln -s "{sys.executable}" .venv/bin/python; fi
exit 0
''')
    return tmp_path


def make(box, target):
    env = {**os.environ, "PATH": f"{box / 'bin'}:{os.environ['PATH']}"}
    return subprocess.run(["make", target], cwd=box, capture_output=True, text=True, env=env)


def calls(box):
    log = box / "uv.log"
    return log.read_text().splitlines() if log.exists() else []


def test_setup_creates_the_venv_when_there_is_none(box):
    r = make(box, "setup")
    assert r.returncode == 0, r.stderr
    assert any(c.startswith("venv") for c in calls(box)) and any(c.startswith("pip install") for c in calls(box))


def test_setup_succeeds_when_the_venv_already_exists_and_does_not_recreate_it(box):
    (box / ".venv" / "bin").mkdir(parents=True)
    (box / ".venv" / "bin" / "python").symlink_to(sys.executable)
    r = make(box, "setup")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any(c.startswith("venv") for c in calls(box))  # the existing environment is kept
    assert any(c.startswith("pip install") for c in calls(box))  # but its dependencies are still brought up to date


def test_setup_can_be_run_twice_in_a_row(box):
    assert make(box, "setup").returncode == 0
    assert make(box, "setup").returncode == 0


def lint_box(box, bad_untracked=True):
    (box / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    script(box / ".venv" / "bin" / "pytest", "exit 0\n")
    (box / ".venv" / "bin" / "ruff").symlink_to(Path(sys.executable).parent / "ruff")
    for d in ("paperdesk", "tests", "scripts"):
        (box / d).mkdir()
    (box / "paperdesk" / "ok.py").write_text("x = 1\n")
    if bad_untracked:
        (box / "research-night").mkdir()
        (box / "research-night" / "scratch.py").write_text("import numpy as np\n")  # unused import, local and untracked


@pytest.mark.skipif(not (Path(sys.executable).parent / "ruff").exists(), reason="ruff is not installed in this environment")
def test_an_untracked_local_folder_cannot_fail_make_test(box):
    lint_box(box)
    r = make(box, "test")
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not (Path(sys.executable).parent / "ruff").exists(), reason="ruff is not installed in this environment")
def test_make_test_still_fails_on_a_lint_error_in_tracked_code(box):
    lint_box(box, bad_untracked=False)
    (box / "paperdesk" / "bad.py").write_text("import os\n")
    assert make(box, "test").returncode != 0


def test_the_lint_scope_is_exactly_the_tracked_code_directories():
    text = (ROOT / "Makefile").read_text()
    assert "ruff check paperdesk tests scripts" in text and "ruff check ." not in text
