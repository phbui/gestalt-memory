"""Lane A5-TEST-SANDBOX guards (vet/FIXES-R6-AUDIT.md decision 7, cracks I-M4 and I-M14 in vet/AUDIT-INCIDENTS.md).

I-M4: no shared fixture kept tests away from live systems. `fleet_lib.load_env()` read the real ~/.fleet/fleet.env, which names
the live broker and ntfy, and a test could reach ssh, systemctl, sudo or the Windows tools. tests/conftest.py now sandboxes every
test, and a test opts out by name with a reason.

I-M14: the duplicate-collapse tests skipped green on a tree without the hook patch, and a skip reason named a retired patch.
The eight patch-gated files now carry the `hook_patch` marker, which conftest turns into xfail(strict=True) while the patch is
not applied, with a reason that names the current patch.
"""
from __future__ import annotations

import os
import pwd
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import conftest

REPO = Path(__file__).resolve().parent.parent
REAL_HOME = pwd.getpwuid(os.getuid()).pw_dir
PATCH_GATED = ["test_hooks_dup_session.py", "test_hooks_dup_collapse_e2e.py", "test_hooks_r3_fixes.py", "test_hooks_r4_access.py",
               "test_hooks_r5.py", "test_hooks_r6.py", "test_watch_run_owner.py", "test_fleet_store_r3.py"]
SHIMMED = ["ssh", "scp", "systemctl", "sudo", "docker", "tailscale", "wsl.exe", "powershell.exe", "pwsh.exe", "schtasks.exe", "cmd.exe"]


def _fleet_lib():
    sys.path.insert(0, str(REPO / "tools" / "fleet" / "lib"))
    try:
        import fleet_lib
    finally:
        sys.path.pop(0)
    return fleet_lib


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_env_is_sandboxed():
    """The audit's guard: fleet_lib.load_env() must not see the live fleet.env. It failed on the hub before the fixture."""
    fleet_lib = _fleet_lib()
    saved = dict(os.environ)
    try:
        fleet_lib.load_env()
        assert os.environ.get("FLEET_NTFY_URL", "") == ""
        assert not fleet_lib.env_value("FLEET_NTFY_URL")
        assert os.environ.get("FLEET_MQTT_URL") == "mqtt://127.0.0.1:9"
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_win_hidden_is_off():
    assert os.environ.get("WIN_HIDDEN_OFF") == "1" and not os.path.exists(os.environ["WIN_HIDDEN_PIPE"])


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_home_and_runtime_dirs_are_not_the_real_ones():
    assert os.path.realpath(os.path.expanduser("~")) != os.path.realpath(REAL_HOME)
    assert not os.environ.get("XDG_RUNTIME_DIR", "").startswith("/run/user/")
    assert "TMUX" not in os.environ and "TMUX_PANE" not in os.environ
    fleet_dir = _fleet_lib().fleet_dir()
    assert not os.path.realpath(fleet_dir).startswith(os.path.realpath(REAL_HOME) + "/")


def test_each_test_gets_a_fresh_home():
    # Check before writing: without the sandbox this test would drop the marker into the real HOME.
    assert os.path.realpath(Path.home()) != os.path.realpath(REAL_HOME)
    marker = Path.home() / "a5-fresh-home-marker"
    assert not marker.exists()
    marker.write_text("x")


def test_each_test_gets_a_fresh_home_again():
    assert not (Path.home() / "a5-fresh-home-marker").exists()


@pytest.mark.parametrize("tool", SHIMMED)
def test_live_tools_are_shimmed_and_logged(tool):
    found = shutil.which(tool)
    assert found and Path(found).parent == Path(os.environ["TEST_SANDBOX_SHIMS"]), found
    r = subprocess.run([tool, "probe-arg"], capture_output=True, text=True)
    assert r.returncode == 99, (r.returncode, r.stderr)
    log = Path(os.environ["TEST_SANDBOX_LOG"]).read_text()
    assert f"{tool} probe-arg" in log


@pytest.mark.live_systems(reason="checks that the opt-out restores the real HOME; it only reads os.environ")
def test_opt_out_by_marker_restores_the_real_environment():
    # conftest.REAL_HOME is the HOME pytest started with. The passwd home differs from it in a fresh-HOME run such as
    # tools/ci/ci-local.sh, so it cannot stand for the real environment here.
    assert os.path.realpath(os.environ["HOME"]) == os.path.realpath(conftest.REAL_HOME)
    assert "TEST_SANDBOX_SHIMS" not in os.environ


def test_opt_out_needs_a_reason():
    with pytest.raises(pytest.UsageError):
        conftest._opt_out_reason(_FakeItem("tests/x.py::t", [pytest.mark.live_systems(reason="").mark]))
    assert conftest._opt_out_reason(_FakeItem("tests/x.py::t", [pytest.mark.live_systems(reason="why").mark])) == "why"
    assert conftest._opt_out_reason(_FakeItem("tests/x.py::t", [])) is None


class _FakeItem:
    def __init__(self, nodeid, marks):
        self.nodeid, self._marks = nodeid, marks

    def iter_markers(self, name=None):
        return [m for m in self._marks if name is None or m.name == name]


# --- I-M14 -------------------------------------------------------------------------------------------------------------------
# The hook patch is committed on main (9eb15e60), so the patch-gated files are plain tests (R12F-010 dropped the flag).

@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@pytest.mark.parametrize("name", PATCH_GATED)
def test_patch_gated_files_never_skip_on_a_missing_hook(name):
    text = (REPO / "tests" / name).read_text()
    # A skip on a missing hook went green on an unpatched tree.
    assert not re.search(r"skipif\([^)]*fleet-dup-session", text), f"{name} still skips on a missing fleet-dup-session.sh"
    assert not re.search(r"hook patch is not applied here", text), f"{name} still skips when the hook patch is missing"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@pytest.mark.parametrize("name", PATCH_GATED)
def test_no_reason_names_a_retired_patch(name):
    text = (REPO / "tests" / name).read_text()
    for m in re.finditer(r"reason\s*=\s*(\"[^\"]*\"|'[^']*')", text):
        assert not re.search(r"r[0-9]+-[a-z-]*hook-patch\.diff", m.group(1)) or any(p in m.group(1) for p in conftest.PENDING_PATCHES + conftest.IN_TREE_PATCHES), (name, m.group(1))


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_dup_collapse_hook_is_committed_and_wired():
    hooks = REPO / "claude-tree" / "hooks"
    assert (hooks / "fleet-dup-session.sh").exists()
    assert "fleet-dup-session.sh" in (REPO / "claude-tree" / "settings.json").read_text()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_patch_gated_file_runs_as_plain_tests():
    """Run one formerly gated file in a child pytest: no xfail and no skip, every test passes."""
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rxXs", str(REPO / "tests" / "test_hooks_r3_fixes.py")],
                       capture_output=True, text=True, cwd=REPO, timeout=600)
    tail = r.stdout[-3000:]
    last = tail.strip().splitlines()[-1]
    assert r.returncode == 0 and "xfail" not in last and "skipped" not in last, tail
