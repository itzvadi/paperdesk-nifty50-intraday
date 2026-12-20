"""The macOS launchd templates and the after-close funnel script. Templates only: nothing here loads a job."""
import os
import plistlib
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHD = ROOT / "docs" / "launchd"
FUNNEL_PLIST = LAUNCHD / "com.paperdesk.funnel.plist"
FUNNEL_SH = ROOT / "scripts" / "paperdesk-funnel.sh"
PLISTS = sorted(LAUNCHD.glob("com.paperdesk.*.plist"))


def load(path):
    return plistlib.loads(path.read_bytes())


def test_there_are_exactly_five_job_templates():
    assert [p.name for p in PLISTS] == [
        "com.paperdesk.auto.plist", "com.paperdesk.collect.plist", "com.paperdesk.funnel.plist",
        "com.paperdesk.history-opening.plist", "com.paperdesk.history.plist"]


@pytest.mark.skipif(shutil.which("plutil") is None, reason="plutil is macOS only")
@pytest.mark.parametrize("plist", PLISTS, ids=lambda p: p.name)
def test_every_template_passes_plutil_lint(plist):
    r = subprocess.run(["plutil", "-lint", str(plist)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_funnel_job_runs_weekdays_at_1540():
    p = load(FUNNEL_PLIST)
    assert p["Label"] == "com.paperdesk.funnel"
    assert sorted((d["Weekday"], d["Hour"], d["Minute"]) for d in p["StartCalendarInterval"]) == [
        (day, 15, 40) for day in range(1, 6)]
    assert p["EnvironmentVariables"]["TZ"] == "Asia/Kolkata"
    assert p["ProgramArguments"] == ["/bin/zsh", "__PAPERDESK_DIR__/scripts/paperdesk-funnel.sh"]
    assert p["WorkingDirectory"] == "__PAPERDESK_DIR__" and p["EnvironmentVariables"]["PAPERDESK_DIR"] == "__PAPERDESK_DIR__"
    assert not {"RunAtLoad", "KeepAlive", "StartInterval"} & p.keys()  # one run a weekday: never at load, never respawned


@pytest.mark.parametrize("plist", PLISTS, ids=lambda p: p.name)
def test_templates_hold_no_machine_specific_path_or_secret(plist):
    text = plist.read_text()
    assert "__PAPERDESK_DIR__" in text
    assert "/Users/" not in text and "token" not in text.lower() and "secret" not in text.lower()


def test_the_funnel_script_only_reads_the_desk_and_places_no_order():
    code = "\n".join(line for line in FUNNEL_SH.read_text().splitlines() if not line.lstrip().startswith("#")).lower()
    assert ".venv/bin/paperdesk funnel" in code
    for word in ("approve", "submit", "decline", "halt", "kite", "order", "paperdesk auto", "paperdesk mark"):
        assert word not in code, word  # the only desk command it runs is `funnel`


def test_every_script_a_template_runs_exists():
    for plist in PLISTS:
        for arg in load(plist)["ProgramArguments"]:
            if "scripts/" in arg:
                assert (ROOT / arg.replace("__PAPERDESK_DIR__/", "")).is_file(), arg


def test_the_install_docs_say_five_jobs_and_name_the_funnel_job():
    text = (ROOT / "docs" / "unattended-paper.md").read_text()
    assert "five launchd templates" in text and "four launchd templates" not in text
    assert "funnel" in text and "15:40" in text and "logs/funnel-" in text


# ---- the script itself, with a fake `date` so the weekday and the date are controlled

@pytest.fixture
def box(tmp_path):
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "python").symlink_to(sys.executable)
    stub = tmp_path / ".venv" / "bin" / "paperdesk"
    stub.write_text('#!/bin/sh\necho \'{"stub": "funnel", "args": "\'"$*"\'"}\'\n')
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "bin").mkdir()
    (tmp_path / "config.toml").write_text('[market]\nholidays = ["2027-01-26"]\n')  # Republic Day, as in the real config
    return tmp_path


def run_script(box, dow, day):
    fake = box / "bin" / "date"
    fake.write_text(f'#!/bin/sh\ncase "$*" in\n  *%u*) echo {dow};;\n  *%Y-%m-%d*) echo {day};;\n  *) /bin/date "$@";;\nesac\n')
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = {**os.environ, "PATH": f"{box / 'bin'}:{os.environ['PATH']}", "PAPERDESK_DIR": str(box)}
    return subprocess.run(["/bin/zsh", str(FUNNEL_SH)], capture_output=True, text=True, env=env, cwd="/")


def test_a_trading_weekday_writes_that_days_funnel_file_by_the_ist_date(box):
    r = run_script(box, dow=3, day="2027-01-27")
    assert r.returncode == 0, r.stderr
    out = (box / "logs" / "funnel-2027-01-27.txt").read_text()
    assert '"stub": "funnel"' in out and "funnel" in out
    assert [p.name for p in (box / "logs").iterdir()] == ["funnel-2027-01-27.txt"]  # no temp file left behind


def test_a_weekend_writes_nothing(box):
    assert run_script(box, dow=6, day="2027-01-30").returncode == 0
    assert not (box / "logs").exists() or not list((box / "logs").iterdir())


def test_an_nse_holiday_says_so_instead_of_reporting_a_missing_watchlist(box):
    r = run_script(box, dow=2, day="2027-01-26")
    assert r.returncode == 0, r.stderr
    text = (box / "logs" / "funnel-2027-01-26.txt").read_text()
    assert "holiday" in text.lower() and "stub" not in text  # the funnel command was not even run


def test_a_failing_funnel_is_recorded_and_the_job_fails_visibly(box):
    (box / ".venv" / "bin" / "paperdesk").write_text("#!/bin/sh\necho 'db is locked' >&2\nexit 3\n")
    r = run_script(box, dow=3, day="2027-01-27")
    assert r.returncode != 0
    text = (box / "logs" / "funnel-2027-01-27.txt").read_text()
    assert "FAILED" in text and "db is locked" in text


def test_the_script_needs_the_checkout_directory(box):
    env = {k: v for k, v in os.environ.items() if k != "PAPERDESK_DIR"}
    r = subprocess.run(["/bin/zsh", str(FUNNEL_SH)], capture_output=True, text=True, env=env, cwd="/")
    assert r.returncode != 0 and "PAPERDESK_DIR" in r.stderr
