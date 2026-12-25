"""closure-verify.py runs its --command as an argv list, never through a shell, unless --shell is given (AUD-4 finding 12)."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "tools" / "closure-verify.py"
spec = importlib.util.spec_from_file_location("closure_verify_t", SCRIPT)
cv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cv)


def cli(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=30)


def test_a_chained_command_is_one_literal_argv_not_two_commands():
    out, rc, timed_out = cv.run("echo one; echo two", timeout=5)
    assert out.strip() == "one; echo two" and rc == 0 and not timed_out


def test_an_injected_substitution_does_not_run(tmp_path):
    marker = tmp_path / "pwned"
    out, rc, _ = cv.run(f"echo $(touch {marker})", timeout=5)
    assert not marker.exists() and "$(touch" in out


def test_shell_mode_is_the_explicit_opt_in(tmp_path):
    out, rc, _ = cv.run("echo one; echo two | tr a-z A-Z", timeout=5, shell=True)
    assert out.split() == ["one", "TWO"]


def test_a_missing_program_and_a_bad_quote_are_exit_127():
    assert cv.run("no-such-program-xyz", timeout=5)[1] == 127
    assert cv.run("echo 'unterminated", timeout=5)[1] == 127


def test_cli_flag_and_default():
    assert "exit: 0" in cli("--command", "echo hi").stdout
    plain = cli("--command", "echo a | cat")
    assert "a | cat" in plain.stdout
    assert cli("--shell", "--command", "echo a | tr a b").stdout.splitlines()[-2] == "b"


def test_no_datetime_utc_alias_so_python_39_hosts_run_it():
    assert "datetime.UTC" not in SCRIPT.read_text()
