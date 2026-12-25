"""The sandbox opt-out works under pytest-xdist (test-speed PLAN.md step 1, PARALLEL.md failures 1 and 2).

Under xdist the controller imports tests/conftest.py first and swaps in the sandbox, and each worker inherits that sandboxed
environment. A worker used to read it as the real one, so `@pytest.mark.live_systems` restored the sandbox, REAL_HOME named a
temp dir, and test_opt_out_by_marker_restores_the_real_environment and test_compose_config_parses failed only in parallel.
The controller now hands the real environment to its own workers through a 0600 file. These tests run a child pytest at -n 2
whose "real" environment is a recognisable fake, and check what its workers see.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

import conftest

REPO = Path(__file__).resolve().parent.parent
HAND_OFF = getattr(conftest, "_REAL_ENV_VAR", "GESTALT_TEST_REAL_ENV")
needs_xdist = pytest.mark.skipif(importlib.util.find_spec("xdist") is None, reason="pytest-xdist is not installed in this interpreter")
PROBE = "tests/test_xdist_real_env.py::test_probe_worker_sees_the_real_environment"


@pytest.mark.live_systems(reason="probe for the parent test below; it only reads os.environ and conftest.REAL_HOME")
def test_probe_worker_sees_the_real_environment():
    want = os.environ.get("XDIST_PROBE_REAL_HOME")
    if not want:
        pytest.skip("runs only as the child of test_an_xdist_worker_restores_the_controllers_real_environment")
    assert os.environ["HOME"] == want, f"opt-out HOME is {os.environ['HOME']}, the controller's real HOME is {want}"
    assert conftest.REAL_HOME == want, f"REAL_HOME is {conftest.REAL_HOME}"
    assert "TEST_SANDBOX_SHIMS" not in os.environ
    assert HAND_OFF not in os.environ, "the hand-off variable leaks into the tests"


def _child_env(tmp_path: Path) -> dict:
    real_home = tmp_path / "real-home"
    real_home.mkdir()
    shims = os.environ.get("TEST_SANDBOX_SHIMS", "")
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p != shims)
    env = {k: v for k, v in os.environ.items() if k not in ("TEST_SANDBOX_SHIMS", "PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT",
                                                             "PYTEST_CURRENT_TEST", HAND_OFF)}
    env.update(HOME=str(real_home), PATH=path, XDIST_PROBE_REAL_HOME=str(real_home))
    return env


@needs_xdist
def test_an_xdist_worker_restores_the_controllers_real_environment(tmp_path):
    # (test_r6a_a5_sandbox's own opt-out test compares HOME with the passwd home, so it cannot take the fake real HOME here.)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "2", "-rs", PROBE],
                       cwd=REPO, env=_child_env(tmp_path), capture_output=True, text=True, timeout=180)
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]


@pytest.mark.parametrize("worker,parent_matches,reads", [(True, True, True), (True, False, False), (False, True, False)])
def test_only_a_worker_of_the_writing_controller_takes_the_hand_off(tmp_path, worker, parent_matches, reads):
    """A test that runs pytest itself inherits PYTEST_XDIST_WORKER, but its child's parent is the worker, not the controller
    named in the variable, so it must not read the file. A process that is no xdist worker never reads it either."""
    env = _child_env(tmp_path)
    if not worker:
        env.pop("PYTEST_XDIST_WORKER", None)
    else:
        env["PYTEST_XDIST_WORKER"] = "gw9"
    handed = tmp_path / "handed.json"
    handed.write_text('{"HOME": "/handed-real-home", "PATH": "/usr/bin:/bin"}')
    pid = os.getpid() if parent_matches else os.getppid()  # the child's parent is this test process
    env[HAND_OFF] = f"{pid}:{handed}"
    code = "import sys; sys.path.insert(0, 'tests'); import conftest; print('REAL_HOME=' + conftest.REAL_HOME)"
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    got = [ln for ln in r.stdout.splitlines() if ln.startswith("REAL_HOME=")][-1].removeprefix("REAL_HOME=")
    assert got == ("/handed-real-home" if reads else env["HOME"]), r.stdout
