"""tools/ci/ci-local.sh reproduces .github/workflows/ci.yaml (2026-12-15, after PR #6 merged green locally and red on GitHub).

The guards: the local runner lists the same jobs as ci.yaml, it can run every step ci.yaml has, the unit job installs the one
shared requirements file, and the pre-push gate runs the reproduction."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

REPO = Path(__file__).resolve().parent.parent
CI = REPO / ".github" / "workflows" / "ci.yaml"
DRIVER = REPO / "tools" / "ci" / "ci_local.py"
if not DRIVER.exists():
    pytest.skip("tools/ci/ci_local.py is not in this tree", allow_module_level=True)


def driver(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(DRIVER), *args], capture_output=True, text=True, timeout=60)


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_local_runner_lists_the_same_jobs_as_ci_yaml():
    r = driver("--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == list(yaml.safe_load(CI.read_text())["jobs"])


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_local_runner_can_run_every_step_of_ci_yaml():
    r = driver("--plan")
    assert r.returncode == 0 and "UNSUPPORTED" not in r.stdout, r.stdout
    planned = {ln.split("\t")[0] for ln in r.stdout.splitlines()}
    assert planned == set(yaml.safe_load(CI.read_text())["jobs"])


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_job_the_runner_cannot_reproduce_fails_the_plan(tmp_path):
    wf = yaml.safe_load(CI.read_text())
    wf["jobs"]["docker-only"] = {"runs-on": "ubuntu-latest", "steps": [{"uses": "docker/build-push-action@v6"}]}
    wf["jobs"]["expr"] = {"runs-on": "ubuntu-latest", "steps": [{"run": "echo ${{ github.sha }}"}]}
    f = tmp_path / "ci.yaml"
    f.write_text(yaml.safe_dump(wf, sort_keys=False))
    assert driver("--workflow", str(f), "--list").stdout.split()[-2:] == ["docker-only", "expr"]
    r = driver("--workflow", str(f), "--plan")
    assert r.returncode == 1
    assert "docker-only\tUNSUPPORTED\tuses docker/build-push-action@v6" in r.stdout and "expr\tUNSUPPORTED" in r.stdout


@pytest.mark.parametrize("step,ok", [({"run": "true", "env": {"T": "${{ github.token }}"}}, True), ({"run": "echo ${{ github.token }}"}, False),
                                     ({"run": "true", "env": {"T": "${{ secrets.T }}"}}, False), ({"run": "true", "env": {"T": "x${{ github.token }}"}}, False)])
def test_the_one_step_expression_the_runner_knows(tmp_path, step, ok):
    f = tmp_path / "ci.yaml"
    f.write_text(yaml.safe_dump({"jobs": {"j": {"runs-on": "ubuntu-latest", "steps": [step]}}}))
    r = driver("--workflow", str(f), "--plan")
    assert r.returncode == (0 if ok else 1) and ("UNSUPPORTED" in r.stdout) != ok, r.stdout


@pytest.mark.parametrize("where,key,value", [("step", "if", "failure()"), ("step", "working-directory", "tools"), ("step", "shell", "sh"),
                                             ("step", "continue-on-error", True), ("step", "timeout-minutes", 5), ("job", "if", "always()"),
                                             ("job", "env", {"A": "1"}), ("job", "strategy", {"matrix": {"n": [1, 2]}}), ("workflow", "env", {"A": "1"}),
                                             ("workflow", "defaults", {"run": {"shell": "sh"}})])
def test_a_key_the_runner_ignores_fails_the_plan(tmp_path, where, key, value):
    """Round 21 (BLIND-2 #2): the driver read uses, run, with and env, and passed over every other key as if it were not there."""
    wf = {"jobs": {"j": {"runs-on": "ubuntu-latest", "steps": [{"name": "s", "run": "true"}]}}}
    f = tmp_path / "ci.yaml"
    f.write_text(yaml.safe_dump(wf))
    assert driver("--workflow", str(f), "--plan").returncode == 0
    {"step": wf["jobs"]["j"]["steps"][0], "job": wf["jobs"]["j"], "workflow": wf}[where][key] = value
    f.write_text(yaml.safe_dump(wf))
    r = driver("--workflow", str(f), "--plan")
    assert r.returncode == 1 and "UNSUPPORTED" in r.stdout and key in r.stdout, r.stdout


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_unit_job_installs_the_shared_requirements_file():
    """CI run 49494837465 lacked psutil and fastapi. ci.yaml and the local runner now read one list."""
    jobs = yaml.safe_load(CI.read_text())["jobs"]
    install = [s["run"] for j in ("unit-1", "unit-2", "coverage") for s in jobs[j]["steps"] if "pip install" in s.get("run", "")]
    assert len(install) == 3 and all("-r tests/requirements-ci.txt" in r for r in install), install
    reqs = (REPO / "tests" / "requirements-ci.txt").read_text()
    for pkg in ("pytest", "pytest-cov", "pytest-xdist", "pyyaml", "numpy", "psutil", "fastapi", "httpx"):
        assert any(ln.split(">")[0].split("=")[0].strip() == pkg for ln in reqs.splitlines()), pkg


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_pre_push_runs_the_ci_reproduction():
    text = (REPO / "tools" / "ci" / "pre-push.sh").read_text()
    assert "tools/ci/ci-local.sh $CIL_MODE" in text and "CIL_MODE=\"--fast\"" in text


@pytest.mark.skipif(not (REPO / "tests" / "slow-tier.txt").exists(), reason="the push's fast tier is not part of the public tree")
def test_the_fast_tier_runs_sealed_with_the_unit_jobs_packages_and_stays_out_of_ci_yaml(tmp_path):
    """The push's own jobs are steps this driver knows, and the tests run in a step that gets sealed (no "pip install" in it)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_local_fast_tier", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name, flags in (("fast-tier", ["--fast"]), ("fast-tier-notes", ["--fast", "--with-notes"])):
        assert [k for k, _ in mod.plan({"jobs": mod.LOCAL_JOBS})[name]] == ["checkout", "python", "run", "run"]
        install, tests = [s["run"] for s in mod.LOCAL_JOBS[name]["steps"][2:]]
        assert "-r tests/requirements-ci.txt" in install and "pip install" not in tests and "uv " not in tests
        assert "unit_parts.py %s)" % " ".join(flags) in tests and " -n 4 " in tests and "timeout " in tests
    assert "fast-tier" not in driver("--list").stdout.split()


def test_snapshot_under_a_git_hook_env_never_touches_the_pushing_repo(tmp_path, monkeypatch):
    """2026-12-15: under the pre-push hook GIT_DIR named the pushing repo, so the snapshot's git init set core.bare=true in
    the checkout and its commit landed on the pushed branch. The snapshot must be its own repo whatever GIT_* says."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_local_under_test", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    clean = mod.no_git_env()
    for name in ("src", "pusher"):
        subprocess.run(g + ["init", "-q", str(tmp_path / name)], check=True, env=clean)
        (tmp_path / name / "f.txt").write_text(name)
        subprocess.run(g + ["-C", str(tmp_path / name), "add", "f.txt"], check=True, env=clean)
        subprocess.run(g + ["-C", str(tmp_path / name), "commit", "-qm", name], check=True, env=clean)
    pusher = tmp_path / "pusher"
    head = subprocess.run(["git", "-C", str(pusher), "rev-parse", "HEAD"], capture_output=True, text=True, env=clean).stdout
    monkeypatch.setenv("GIT_DIR", str(pusher / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(pusher / ".git" / "index"))
    mod.snapshot(tmp_path / "src", "HEAD", tmp_path / "snap")
    assert (tmp_path / "snap" / ".git").is_dir() and (tmp_path / "snap" / "f.txt").read_text() == "src"
    after = subprocess.run(["git", "-C", str(pusher), "rev-parse", "HEAD"], capture_output=True, text=True, env=clean).stdout
    bare = subprocess.run(["git", "-C", str(pusher), "config", "core.bare"], capture_output=True, text=True, env=clean).stdout.strip()
    assert after == head and bare == "false"


@pytest.mark.parametrize("passed,verdict", [("a,b", "PASS"), ("a", "FAIL"), ("", "FAIL")])
def test_ci_ok_counts_what_an_earlier_slot_passed_and_nothing_else(tmp_path, passed, verdict):
    """Round 23, TESTS 6: with --passed ignored every test stayed green, and a run in two lane slots would always be red."""
    f = tmp_path / "wf.yaml"
    job = {"runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}
    f.write_text(yaml.safe_dump({"jobs": {"a": job, "b": job, "ci-ok": {"runs-on": "ubuntu-latest", "needs": ["a", "b"], "steps": [{"run": "true"}]}}}))
    r = driver("--workflow", str(f), "--jobs", "ci-ok", "--passed", passed, "--out", str(tmp_path / "out"))
    assert f"CI-LOCAL ci-ok {verdict} " in r.stdout and r.returncode == (0 if verdict == "PASS" else 1), r.stdout + r.stderr
    if passed == "a":
        assert "needed jobs not run or not green: b" in r.stdout


NOT_REUSED = "${{ !cancelled() && needs.same-tree.outputs.reuse != 'true' }}"


@pytest.mark.parametrize("cond,needs,ok", [(NOT_REUSED, ["same-tree"], True), (NOT_REUSED, [], False), ("${{ !cancelled() }}", ["same-tree"], False),
                                           (NOT_REUSED.replace("!=", "=="), ["same-tree"], False)])
def test_the_one_job_condition_the_runner_knows(tmp_path, cond, needs, ok):
    """same-tree finds nothing here, so a job with this exact condition always runs. Any other condition stays UNSUPPORTED."""
    f = tmp_path / "ci.yaml"
    job = {"runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}
    f.write_text(yaml.safe_dump({"jobs": {"same-tree": {**job, "if": "github.event_name == 'push'", "outputs": {"reuse": "x"}}, "j": {**job, "if": cond, "needs": needs}}}))
    r = driver("--workflow", str(f), "--plan")
    assert r.returncode == (0 if ok else 1) and ("j\tUNSUPPORTED\tjob-level if" in r.stdout) != ok, r.stdout


@pytest.mark.parametrize("wrote,verdict", [(True, "PASS"), (False, "FAIL")])
def test_an_artifact_passes_from_one_call_to_the_next(tmp_path, wrote, verdict):
    """The unit parts and the coverage job run in different lane slots, and a missing part must fail instead of shrinking the coverage."""
    up = {"uses": "actions/upload-artifact@v7", "with": {"name": "part-1", "path": "a.cov\nb.xml\n", "if-no-files-found": "error"}}
    down = {"uses": "actions/download-artifact@v8", "with": {"pattern": "part-*", "merge-multiple": True}}
    make = {"run": "echo data > a.cov; echo x > b.xml" if wrote else "echo data > a.cov"}
    f, src = tmp_path / "wf.yaml", tmp_path / "src"
    checkout = {"uses": "actions/checkout@v7"}
    f.write_text(yaml.safe_dump({"jobs": {"part": {"runs-on": "x", "steps": [checkout, make, up]}, "join": {"runs-on": "x", "steps": [checkout, down, {"run": "grep -q data a.cov && test -f b.xml"}]}}}))
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(g + ["init", "-q", str(src)], check=True)
    subprocess.run(g + ["-C", str(src), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    (src / "f").write_text("f")
    subprocess.run(g + ["-C", str(src), "add", "f"], check=True)
    subprocess.run(g + ["-C", str(src), "commit", "-qm", "f"], check=True)
    call = ["--workflow", str(f), "--src", str(src), "--no-seal", "--artifacts", str(tmp_path / "store")]
    one = driver(*call, "--jobs", "part", "--out", str(tmp_path / "o1"))
    assert f"CI-LOCAL part {verdict} " in one.stdout, one.stdout + one.stderr
    if not wrote:
        assert "no file b.xml to upload" in one.stdout
        return
    two = driver(*call, "--jobs", "join", "--out", str(tmp_path / "o2"))
    assert "CI-LOCAL join PASS " in two.stdout, two.stdout + two.stderr
    bare = driver(*call[:-1], str(tmp_path / "empty"), "--jobs", "join", "--out", str(tmp_path / "o3"))
    assert "CI-LOCAL join FAIL " in bare.stdout and "no artifact matches part-*" in bare.stdout, bare.stdout


def test_an_artifact_input_the_runner_ignores_fails_the_plan(tmp_path):
    f = tmp_path / "ci.yaml"
    f.write_text(yaml.safe_dump({"jobs": {"j": {"runs-on": "x", "steps": [{"uses": "actions/upload-artifact@v7", "with": {"name": "n", "path": "p", "overwrite": True}}]}}}))
    r = driver("--workflow", str(f), "--plan")
    assert r.returncode == 1 and "UNSUPPORTED" in r.stdout and "overwrite" in r.stdout, r.stdout


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_every_ci_package_is_pinned_and_every_job_has_a_time_limit():
    """Round 23, TESTS 5 and 7: a run on main could install newer packages than the run on the pull request, and no job had a limit."""
    for name in ("requirements-ci.txt", "requirements-ui.txt", "requirements-export.txt"):
        rows = [ln for ln in (REPO / "tests" / name).read_text().splitlines() if ln.strip() and not ln.startswith("#")]
        assert rows and all(re.fullmatch(r"[a-z][a-z0-9-]*==[0-9][0-9.]*", ln) for ln in rows), rows
    core = CI.with_name("publish-core.yaml")
    overlay = REPO / "publish" / "overlay" / ".github" / "workflows" / "ci.yaml"  # its packages follow their newest releases on purpose
    for wf in [CI, *(f for f in (core, overlay) if f.exists())]:
        for name, job in yaml.safe_load(wf.read_text())["jobs"].items():
            assert 1 <= int(job.get("timeout-minutes", 0)) <= 40, f"{wf.name}: {name}"
            on = job["runs-on"]
            if on == "${{ matrix.os }}":  # the public CI tests the package on each system a user has
                on = str(job["strategy"]["matrix"])
                assert on.strip() and "ubuntu-latest" not in on, f"{wf.name}: {name} runs on {on}. ubuntu-latest moves to a new release by itself"
            else:
                assert on == "ubuntu-26.04", f"{wf.name}: {name} runs on {on}. ubuntu-latest moves to a new release by itself"
        if wf == overlay:
            continue
        for ln in wf.read_text().splitlines():
            if re.search(r"(?<!#)\b(pip install|pnpm@)", ln) and not ln.strip().startswith("#"):
                words = [w.strip('"') for w in ln.split("install", 1)[-1].split() if not w.startswith("-") and not w.startswith("tests/") and "pip install" in ln]
                assert all("==" in w for w in words) and not re.search(r"pnpm@\d+(?!\.\d+\.\d+)\b", ln), f"{wf.name}: {ln.strip()}"


@pytest.mark.parametrize("fetch_ok", [True, False])
def test_a_sealed_step_gets_a_warm_uv_cache_and_tells_uv_it_is_offline(tmp_path, monkeypatch, fetch_ok):
    """2026-12-25: the export job was red on two branches at once, because uv asked the package index inside the seal. It does so once its
    cached lists are about ten minutes old. The job's own uv now fetches them before the seal, and the sealed step runs with UV_OFFLINE=1."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_local_offline", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src, tools, calls = tmp_path / "src", tmp_path / "tools", tmp_path / "calls"
    (src / "tools" / "ci").mkdir(parents=True)
    (src / "tools" / "ci" / "suite-parallel.sh").write_text("PKGS=(pytest numpy)\n")
    tools.mkdir()
    (tools / "uv").write_text('#!/bin/sh\necho "warm offline=${UV_OFFLINE:-no} $*" >> %s\nexit %d\n' % (calls, 0 if fetch_ok else 2))
    (tools / "uv").chmod(0o755)
    monkeypatch.setattr(mod, "snapshot", lambda s, rev, dest: shutil.copytree(s, dest))
    monkeypatch.setattr(mod, "sealed_argv", lambda script, root: ["bash", str(script)])
    monkeypatch.setattr(mod, "WF", {"jobs": {"j": {"steps": [{}, {"run": 'echo "step offline=${UV_OFFLINE:-no} cache=$UV_CACHE_DIR" >> %s' % calls}]}}})
    ok, why = mod.run_job("j", [("checkout", ""), ("run", "x")], src, "HEAD", tmp_path / "out", True, tools, tmp_path / "store")
    seen = calls.read_text().splitlines()
    assert seen[0].startswith("warm offline=no run ") and "--with pytest --with numpy" in seen[0], seen
    if fetch_ok:
        assert ok and len(seen) == 2 and seen[1].startswith("step offline=1 cache=/"), (why, seen)
    else:
        assert not ok and "could not fetch the packages" in why and len(seen) == 1, (why, seen)


@pytest.mark.parametrize("sealed", [True, False])
def test_only_a_step_with_a_network_learns_where_docker_listens(tmp_path, monkeypatch, sealed):
    """2026-12-25: the package step runs a clean container and found no docker, because a job's HOME holds no docker context. A sealed step
    never gets the address, so a test cannot reach the hub's own containers."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_local_docker", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src, tools, seen = tmp_path / "src", tmp_path / "tools", tmp_path / "seen"
    src.mkdir()
    tools.mkdir()
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/some.sock")
    monkeypatch.setattr(mod, "snapshot", lambda s, rev, dest: shutil.copytree(s, dest))
    monkeypatch.setattr(mod, "sealed_argv", lambda script, root: ["bash", str(script)])
    run = 'echo "docker=${DOCKER_HOST:-none}" > %s%s' % (seen, "" if sealed else "  # uv run")
    monkeypatch.setattr(mod, "WF", {"jobs": {"j": {"steps": [{}, {"run": run}]}}})
    ok, why = mod.run_job("j", [("checkout", ""), ("run", "x")], src, "HEAD", tmp_path / "out", True, tools, tmp_path / "store")
    assert ok and seen.read_text().strip() == ("docker=none" if sealed else "docker=unix:///run/some.sock"), why
