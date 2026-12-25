"""tools/ci/suite-parallel.sh, the round runner (test-speed PLAN.md step 2): its red paths and its green path.

Each test builds a tiny tree with its own tests/ and runs the real runner on it with --lane none and two workers. The runner
must turn a planted fault red: a process a test leaves behind, a real ssh run, a missing package that drops the result count
below the floor, and an unknown failure. A clean tree is green, and a listed failure is KNOWN, never GREEN.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "tools" / "ci" / "suite-parallel.sh"


def _userns_ok() -> bool:
    try:
        return subprocess.run(["unshare", "-rmn", "--pid", "--fork", "--mount-proc", "true"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


pytestmark = [pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not on PATH"),
              pytest.mark.skipif(not _userns_ok(), reason="no unprivileged user, pid and network namespaces here")]

PASS = "def test_ok():\n    assert True\n"


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    src = tmp_path / "src"
    (src / "tests").mkdir(parents=True)
    (src / "tools" / "ci").mkdir(parents=True)
    (src / "knowledge").mkdir()
    (src / "knowledge" / "sample-mesh.md").write_text("---\ntitle: plaintext\n---\n")
    for rel, body in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "init", "-q", str(src)], check=True, env=env)
    subprocess.run(["git", "-C", str(src), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(src), "commit", "-qm", "t"], check=True, env=env)
    return src


def _run(tmp_path: Path, src: Path, *extra: str, cwd: Path | None = None):
    out = tmp_path / "out"
    r = subprocess.run(["bash", str(RUNNER), "a", "--src", str(src), "--out", str(out), "--lane", "none", "--workers", "2",
                        "--start-load", "1000", "--max-load", "1000", *extra],
                       capture_output=True, text=True, timeout=600, cwd=cwd)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("SUITE ")]
    assert line, r.stdout[-2000:] + r.stderr[-2000:]
    return r.returncode, line[-1], out


def test_a_clean_tree_is_green_and_reports_its_count(tmp_path):
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "tests/test_b.py": PASS})
    rc, line, _ = _run(tmp_path, src, "--floor", "2")
    assert rc == 0 and " GREEN " in line and "total=2 " in line and "survivors=0" in line and "escapes=0" in line, line


def test_a_process_left_behind_is_a_survivor_and_red(tmp_path):
    sleeper = ("import subprocess\n\ndef test_leaves_a_sleeper():\n"
               "    subprocess.Popen(['setsid', 'sleep', '300'], start_new_session=True)\n")
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "tests/test_sleeper.py": sleeper})
    rc, line, out = _run(tmp_path, src, "--floor", "2")
    assert rc == 1 and " RED " in line and "survivors=1" in line, line
    assert "sleep 300" in (out / "survivors.txt").read_text()
    # The namespace ended with the run, so the sleeper is gone.
    left = subprocess.run(["pgrep", "-f", "^sleep 300$"], capture_output=True, text=True).stdout.split()
    assert not [p for p in left if (Path(f"/proc/{p}/cwd").exists() and str(tmp_path) in os.path.realpath(f"/proc/{p}/cwd"))]


def test_a_real_ssh_run_hits_the_tripwire_and_is_red(tmp_path):
    escape = ("import subprocess\n\ndef test_reaches_for_the_hub():\n"
              "    subprocess.run(['/usr/bin/ssh', '-o', 'BatchMode=yes', 'hub', 'true'], env={'PATH': '/usr/bin:/bin'})\n")
    src = _tree(tmp_path, {"tests/test_escape.py": escape})
    rc, line, out = _run(tmp_path, src, "--floor", "1")
    assert rc == 1 and " RED " in line and "escapes=1" in line, line
    log = (out / "tripwire.log").read_text()
    assert "TRIPWIRE ssh -o BatchMode=yes hub true" in log, log


def test_a_missing_package_drops_the_count_below_the_floor_and_is_red(tmp_path):
    missing = "import pytest\n\npytest.importorskip('a_package_the_brief_forgot')\n\n" + PASS.replace("test_ok", "test_one") + PASS.replace("test_ok", "test_two")
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "tests/test_needs_pkg.py": missing})
    rc, line, out = _run(tmp_path, src, "--floor", "3")
    assert rc == 1 and " RED " in line and "count-below-floor(2<3)" in line, line
    # AGU-036, R13V-032: every skip is listed with its reason in run.log (-rs), so a skip is never silent.
    assert "SKIPPED" in (out / "run.log").read_text() and "a_package_the_brief_forgot" in (out / "run.log").read_text()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_lost_test_and_a_skip_without_an_owner_are_red(tmp_path):
    tools = {"tools/ci/%s" % f: (RUNNER.parent / f).read_text() for f in ("test_ids.py", "ci_local.py", "skip_owners.py")}
    skip = "import pytest\n\ndef test_two():\n    pytest.skip('no moon tonight')\n"
    src = _tree(tmp_path, {**tools, "tests/test_a.py": PASS, "tests/test_b.py": skip, "tests/conftest.py": (REPO / "tests/conftest.py").read_text(),
                           "tests/skip-owners.txt": "by-hand  *  ^no moon  # wait\n"})
    git = ["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "more"], check=True)
    rc, line, out = _run(tmp_path, src)
    assert rc == 0 and " GREEN " in line, line + (out / "test-ids.txt").read_text()
    (src / "tests/test_a.py").write_text("")
    (src / "tests/skip-owners.txt").write_text("# nothing\n")
    subprocess.run([*git, "commit", "-qam", "lose one"], check=True)
    rc, line, out = _run(tmp_path, src)
    assert rc == 1 and "tests-gone(test-ids.txt)" in line and "skips-without-owner=1(run.log)" in line, line
    assert "tests/test_a.py::test_ok: 1 at the base, 0 here" in (out / "test-ids.txt").read_text()


def test_a_listed_failure_is_known_and_an_unlisted_one_is_red(tmp_path):
    fail = "def test_bad():\n    assert False\n"
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "tests/test_bad.py": fail,
                           "tools/ci/suite-known-failures.txt": "tests/test_bad.py::test_bad  # planted\n"})
    rc, line, _ = _run(tmp_path, src, "--floor", "2")
    assert rc == 3 and " KNOWN " in line and "known-failures=1" in line, line
    (src / "tools" / "ci" / "suite-known-failures.txt").write_text("# nothing known\n")
    rc, line, out = _run(tmp_path, src, "--floor", "2")
    assert rc == 1 and " RED " in line and "unknown-failures=1" in line, line
    assert (out / "unknown-failures.txt").read_text().strip() == "tests/test_bad.py::test_bad"


def test_a_locked_tree_is_blocked(tmp_path):
    src = _tree(tmp_path, {"tests/test_a.py": PASS})
    (src / "knowledge" / "sample-mesh.md").write_bytes(b"\x00GITCRYPT\x00rest")
    rc, line, _ = _run(tmp_path, src)
    assert rc == 2 and " BLOCKED " in line and "locked-tree" in line, line


def test_the_network_is_loopback_only(tmp_path):
    probe = ("import socket\n\ndef test_no_route_out():\n"
             "    s = socket.socket(); s.settimeout(3)\n"
             "    assert s.connect_ex(('1.1.1.1', 443)) != 0\n")
    src = _tree(tmp_path, {"tests/test_net.py": probe})
    rc, line, _ = _run(tmp_path, src, "--floor", "1")
    assert rc == 0 and " GREEN " in line and "net=isolated" in line, line


def test_the_light_lane_scope_is_not_visible_inside(tmp_path):
    """The light lane runs the job in a systemd scope (run-*.scope), and fleet-seat-keys refuses callers in a transient
    unit. The runner's cgroup namespace shows the run its own root instead (round 10: 33 helper tests failed in the lane)."""
    probe = ("from pathlib import Path\n\ndef test_cgroup_is_the_root():\n"
             "    assert Path('/proc/self/cgroup').read_text().strip() == '0::/'\n")
    src = _tree(tmp_path, {"tests/test_cg.py": probe})
    rc, line, _ = _run(tmp_path, src, "--floor", "1")
    assert rc == 0 and " GREEN " in line, line


def test_mode_b_applies_the_chain_when_out_sits_inside_another_git_repo(tmp_path):
    """Round 10 merge: with --out under ~/artifacts (itself a git repo) every `git apply` of the chain printed
    "Skipped patch" and returned 0, because a git-format patch applied from a subdirectory of another repo is skipped.
    Mode (b) then ran the unpatched hooks, with the same 233 xfails as (a), and still reported KNOWN."""
    hook_test = ("from pathlib import Path\n\ndef test_the_hook_is_patched():\n"
                 "    assert Path('claude-tree/hooks/h.sh').read_text() == 'new\\n'\n")
    src = _tree(tmp_path, {"tests/test_hook.py": hook_test, "claude-tree/hooks/h.sh": "old\n"})
    revamp = tmp_path / "revamp"
    (revamp / "vet").mkdir(parents=True)
    patch = revamp / "vet" / "p.diff"
    patch.write_text("diff --git a/claude-tree/hooks/h.sh b/claude-tree/hooks/h.sh\n--- a/claude-tree/hooks/h.sh\n"
                     "+++ b/claude-tree/hooks/h.sh\n@@ -1 +1 @@\n-old\n+new\n")
    import hashlib
    sha = hashlib.sha256(patch.read_bytes()).hexdigest()
    (revamp / "ROLLOUT.md").write_text(f"# r\n\n## Hook patch order\n\n1. `vet/p.diff` (sha256 {sha}): the probe.\n\n## Next\n")
    statusline = tmp_path / "statusline.sh"
    statusline.write_text("#!/bin/sh\n")
    outer = tmp_path / "outer"
    outer.mkdir()
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "init", "-q", str(outer)], check=True, env=env)
    (outer / "top").write_text("x\n")
    subprocess.run(["git", "-C", str(outer), "add", "top"], check=True, env=env)
    subprocess.run(["git", "-C", str(outer), "commit", "-qm", "t"], check=True, env=env)
    out = outer / "runs" / "b"
    r = subprocess.run(["bash", str(RUNNER), "b", "--src", str(src), "--out", str(out), "--lane", "none", "--workers", "2",
                        "--start-load", "1000", "--max-load", "1000", "--floor", "1", "--revamp", str(revamp),
                        "--statusline", str(statusline)], capture_output=True, text=True, timeout=600)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("SUITE ")]
    assert line, r.stdout[-2000:] + r.stderr[-2000:]
    chain = (out / "chain.txt").read_text()
    assert "Skipped patch" not in chain, chain
    assert r.returncode == 0 and " GREEN " in line[-1], line[-1] + "\n" + chain


# ---- Round 14 (ci lane) -------------------------------------------------------------------------------------------------

def test_a_passing_known_failure_line_is_stale_and_red(tmp_path):
    """SB10-2, R13V-030: a known-failure line whose test now passes would let a later regression of it read KNOWN."""
    src = _tree(tmp_path, {"tests/test_a.py": PASS,
                           "tools/ci/suite-known-failures.txt": "tests/test_a.py::test_ok  # fixed long ago\n"})
    rc, line, out = _run(tmp_path, src, "--floor", "1")
    assert rc == 1 and " RED " in line and "stale-known=1" in line, line
    assert (out / "stale-known.txt").read_text().strip() == "tests/test_a.py::test_ok"


def test_a_stale_line_for_a_class_test_is_found_from_any_folder(tmp_path):
    """Round 21 (BLIND-2 #3): the module path was looked up in the caller's folder, so from anywhere but a checkout that holds
    the same file a class-based id never matched and its stale line passed."""
    src = _tree(tmp_path, {"tests/test_a.py": "class TestY:\n    def test_ok(self):\n        pass\n",
                           "tools/ci/suite-known-failures.txt": "tests/test_a.py::TestY::test_ok  # fixed long ago\n"})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    rc, line, out = _run(tmp_path, src, "--floor", "1", cwd=elsewhere)
    assert rc == 1 and "stale-known=1" in line, line
    assert (out / "stale-known.txt").read_text().strip() == "tests/test_a.py::TestY::test_ok"


def test_a_second_run_queues_on_the_suite_lock(tmp_path):
    """WF-101: two suite runs never contend. A run holding the lock makes the next one wait, and BLOCKED past --wait-max."""
    import fcntl
    src = _tree(tmp_path, {"tests/test_a.py": PASS})
    lock = tmp_path / "suite.lock"
    with open(lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = tmp_path / "out"
        r = subprocess.run(["bash", str(RUNNER), "a", "--src", str(src), "--out", str(out), "--lane", "none", "--workers", "2",
                            "--start-load", "1000", "--max-load", "1000", "--floor", "1", "--wait-max", "2"],
                           capture_output=True, text=True, timeout=600, env=dict(os.environ, SUITE_LOCK=str(lock)))
    assert r.returncode == 2 and "suite-lock-busy" in r.stdout and "waiting up to 2s" in r.stderr, r.stdout + r.stderr
    r = subprocess.run(["bash", str(RUNNER), "a", "--src", str(src), "--out", str(tmp_path / "out2"), "--lane", "none",
                        "--workers", "2", "--start-load", "1000", "--max-load", "1000", "--floor", "1", "--wait-max", "2"],
                       capture_output=True, text=True, timeout=600, env=dict(os.environ, SUITE_LOCK=str(lock)))
    assert r.returncode == 0 and " GREEN " in r.stdout, r.stdout + r.stderr


def _mode_b(tmp_path, src, patch_body: str, *, sha: str | None = None, runner: Path = RUNNER, out: Path | None = None):
    import hashlib
    revamp = tmp_path / "revamp"
    (revamp / "vet").mkdir(parents=True, exist_ok=True)
    patch = revamp / "vet" / "p.diff"
    patch.write_text(patch_body)
    sha = sha or hashlib.sha256(patch.read_bytes()).hexdigest()
    (revamp / "ROLLOUT.md").write_text(f"# r\n\n## Hook patch order\n\n1. `vet/p.diff` (sha256 {sha}): the probe.\n\n## Next\n")
    statusline = tmp_path / "statusline.sh"
    statusline.write_text("#!/bin/sh\n")
    out = out or tmp_path / "out-b"
    r = subprocess.run(["bash", str(runner), "b", "--src", str(src), "--out", str(out), "--lane", "none", "--workers", "2",
                        "--start-load", "1000", "--max-load", "1000", "--floor", "1", "--revamp", str(revamp),
                        "--statusline", str(statusline)], capture_output=True, text=True, timeout=600)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("SUITE ")]
    assert line, r.stdout[-2000:] + r.stderr[-2000:]
    return r.returncode, line[-1]


_HOOK_PATCH = ("diff --git a/claude-tree/hooks/h.sh b/claude-tree/hooks/h.sh\n--- a/claude-tree/hooks/h.sh\n"
               "+++ b/claude-tree/hooks/h.sh\n@@ -1 +1 @@\n-old\n+new\n")


def test_mode_b_blocks_on_a_patch_whose_sha_differs_from_rollout(tmp_path):
    """ARC-024 (L10-2): the sha check at the chain read."""
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "claude-tree/hooks/h.sh": "old\n"})
    rc, line = _mode_b(tmp_path, src, _HOOK_PATCH, sha="0" * 64)
    assert rc == 2 and " BLOCKED " in line and "patch-sha-mismatch(vet/p.diff" in line, line


def test_mode_b_blocks_on_a_patch_that_does_not_apply(tmp_path):
    """ARC-024 (L10-2): a patch for a path the tree lacks never runs as if applied."""
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "claude-tree/hooks/other.sh": "old\n"})
    rc, line = _mode_b(tmp_path, src, _HOOK_PATCH)
    assert rc == 2 and " BLOCKED " in line and "patch-does-not-apply(vet/p.diff)" in line, line


def test_mode_b_blocks_on_a_skipped_patch(tmp_path):
    """ARC-024 (L10-2): with the scratch `git init` gone and --out inside another repo, git apply prints "Skipped patch" and
    returns 0. The landing proof must turn that into BLOCKED patch-skipped, not a green run of the unpatched hooks."""
    src = _tree(tmp_path, {"tests/test_a.py": PASS, "claude-tree/hooks/h.sh": "old\n"})
    shutil.rmtree(src / ".git")  # no source history, so the runner skips the alternates step that needs the scratch repo
    body = RUNNER.read_text()
    assert '(cd "$OUT/tree" && git init -q) || blocked scratch-git\n' in body
    runner = tmp_path / "runner" / "tools" / "ci" / "suite-parallel.sh"
    runner.parent.mkdir(parents=True)
    runner.write_text(body.replace('(cd "$OUT/tree" && git init -q) || blocked scratch-git\n', ":\n", 1))
    outer = tmp_path / "outer"
    outer.mkdir()
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "init", "-q", str(outer)], check=True, env=env)
    (outer / "top").write_text("x\n")
    subprocess.run(["git", "-C", str(outer), "add", "top"], check=True, env=env)
    subprocess.run(["git", "-C", str(outer), "commit", "-qm", "t"], check=True, env=env)
    rc, line = _mode_b(tmp_path, src, _HOOK_PATCH, runner=runner, out=outer / "runs" / "b")
    assert rc == 2 and " BLOCKED " in line and ("patch-skipped(vet/p.diff)" in line or "patch-not-applied(vet/p.diff)" in line), line
