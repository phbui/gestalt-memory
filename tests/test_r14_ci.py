"""Round 14, ci lane: guards for the test harness and the CI workflow (vet/R14-QUEUE.md, ci section).

- CI-102: no test may replace the pytest process with an exec (tests/conftest.py exec guard).
- SB10-3: an xfail marker that passes fails the run (pytest.ini xfail_strict).
- SESSION-5, R13V-031, R13V-032, decision 6: ci.yaml triggers, coverage floor, skip reasons and the separate UI job.
- AGU-018, INC-011, R12F-002: under FLEET_UI_TESTS=1 a UI browser test that would skip fails instead.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
CI = REPO / ".github" / "workflows" / "ci.yaml"
CORPUS_ONLY = ["knowledge/**", "personal/**", "MANIFEST.md", "MANIFEST-papers.md", "GRAPH.md"]


def _child_pytest(tmp_path: Path, body: str, name: str = "test_child.py", env: dict | None = None, *extra: str):
    """Run one throwaway test file under the repo's conftest and pytest.ini, in a child pytest."""
    f = tmp_path / name
    f.write_text(body)
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", str(REPO / "pytest.ini"),
                           "--rootdir", str(tmp_path), "-p", "conftest", *extra, str(f)],
                          cwd=tmp_path, capture_output=True, text=True, timeout=300,
                          env={**os.environ, "PYTHONPATH": str(REPO / "tests"), **(env or {})})


def test_an_exec_in_the_pytest_process_fails_its_test_instead_of_replacing_pytest(tmp_path):
    """CI-102: bin/fleet-agent loaded in-process without psutil exec'd `uv run` and pytest became the agent, ending the run
    mid-file with no summary line. The conftest guard turns any exec in the pytest process into a test failure."""
    body = "import os\n\ndef test_execs():\n    os.execvp('true', ['true'])\n\ndef test_after():\n    assert True\n"
    r = _child_pytest(tmp_path, body)
    assert r.returncode == 1, (r.returncode, r.stdout[-1500:], r.stderr[-1500:])
    assert "would replace the pytest process" in r.stdout and "1 failed, 1 passed" in r.stdout, r.stdout[-1500:]


def test_a_forked_child_may_still_exec(tmp_path):
    body = ("import os\n\ndef test_fork_exec():\n    pid = os.fork()\n    if pid == 0:\n        os.execvp('true', ['true'])\n"
            "    _, st = os.waitpid(pid, 0)\n    assert os.waitstatus_to_exitcode(st) == 0\n")
    r = _child_pytest(tmp_path, body)
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout[-1500:]


def test_a_passing_xfail_marker_fails_the_run(tmp_path):
    """SB10-3: a stale non-strict xfail marker XPASSed in the suite and hid the loss it was written for."""
    body = "import pytest\n\n@pytest.mark.xfail(reason='stale')\ndef test_now_passes():\n    assert True\n"
    r = _child_pytest(tmp_path, body)
    assert r.returncode == 1 and "XPASS(strict)" in r.stdout, r.stdout[-1500:]


def _wf() -> dict:
    return yaml.safe_load(CI.read_text())


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_ci_runs_on_main_pushes_and_main_prs_and_skips_corpus_only_pushes():
    """SESSION-5 (DEPLOY-PLAN "CI sizing", 2026-12-14): sized to GitHub Free. Main pushes only, PRs into main, and no run
    for a push that changes only the corpus or its indices."""
    on = _wf()[True]  # PyYAML reads the bare key `on` as True
    assert on["push"]["branches"] == ["main"] and on["push"]["paths-ignore"] == CORPUS_ONLY
    assert on["pull_request"]["branches"] == ["main"] and on["pull_request"]["paths-ignore"] == CORPUS_ONLY
    assert set(on) == {"push", "pull_request", "workflow_dispatch"}


def _pytest_steps() -> dict:
    return {job: s for job, spec in _wf()["jobs"].items() for s in spec["steps"] if "-m pytest" in s.get("run", "")}


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_coverage_floor_is_judged_on_both_unit_parts_and_is_65():
    """R13V-031: the floor sat at 35 under a measured 63.20%, and at 60 under 66.09% on 2026-12-24."""
    jobs = _wf()["jobs"]
    run = [s["run"] for s in jobs["coverage"]["steps"] if "coverage report" in s.get("run", "")][0]
    assert int(run.split("--fail-under=")[1].split()[0]) >= 65, run
    assert "coverage combine unit-1.cov unit-2.cov" in run and {"unit-1", "unit-2"} <= set(jobs["coverage"]["needs"])
    for n in "12":
        part = _pytest_steps()["unit-" + n]["run"]
        assert "--cov=tools" in part and f"mv .coverage unit-{n}.cov" in part, part


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_logs_name_every_skip_every_failure_and_a_hung_test():
    """R13V-032: -rs names every skip. With it alone the last lines named no failed test, on at least four red runs before 2026-12-24."""
    import configparser
    steps = _pytest_steps()
    assert {"unit-1", "unit-2", "ui"} <= set(steps)
    assert all(" -rsfE " in steps[j]["run"] for j in ("unit-1", "unit-2", "ui")), steps
    ini = configparser.ConfigParser()
    ini.read(REPO / "pytest.ini")
    assert ini["pytest"]["faulthandler_timeout"] == "300"


def test_a_hung_test_is_named_in_the_log(tmp_path):
    r = _child_pytest(tmp_path, "import time\n\ndef test_hangs():\n    time.sleep(3)\n", "test_child.py", None, "-o", "faulthandler_timeout=1")
    assert "in test_hangs" in r.stdout + r.stderr, r.stdout[-1500:] + r.stderr[-1500:]


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_every_download_in_the_workflows_retries():
    import re
    core = CI.with_name("publish-core.yaml")
    lines = [ln for wf in [CI, *([core] if core.exists() else [])] for ln in wf.read_text().splitlines() if not ln.strip().startswith("#")]
    curls, apts = [ln for ln in lines if "curl " in ln], [c for ln in lines for c in re.findall(r"apt-get [^;&]*", ln)]
    assert curls and all("--retry 5 --retry-all-errors" in ln for ln in curls), curls
    assert apts and all("Acquire::Retries=3" in c for c in apts), apts
    assert all("for try in 1 2 3" in ln for ln in lines if "playwright install" in ln)


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_unit_parts_install_a_broker_on_github_and_never_on_a_seat():
    """45 results on purge, access rules and revert skipped on GitHub until 2026-12-24, because the image has no mosquitto."""
    for job in ("unit-1", "unit-2"):
        run = [s["run"] for s in _wf()["jobs"][job]["steps"] if "pip install" in s.get("run", "")][0]
        head, _, _ = run.partition("python -m pip")
        assert 'if [ "${RUNNER_ENVIRONMENT:-}" = github-hosted ] && ! command -v mosquitto' in head and "disable --now mosquitto" in head, run
        assert "install -y -q mosquitto mosquitto-clients xxd" in head, run
        assert all(ln.startswith("  ") for ln in head.splitlines() if "sudo" in ln), "sudo outside the guard: " + run


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_ui_job_runs_the_browser_tests_with_playwright_and_gates_ci_ok():
    """Decision 6 (Phi, 2026-12-15): Playwright and Chromium in a separate UI job; ci-ok needs it."""
    jobs = _wf()["jobs"]
    ui = jobs["ui"]
    runs = [s.get("run", "") for s in ui["steps"]]
    install = [r for r in runs if "pip install" in r]
    assert install and "tests/requirements-ui.txt" in install[0] and "playwright install chromium firefox" in install[0]
    assert "pnpm@9.15.9 install --frozen-lockfile" in install[0]
    test_steps = [s for s in ui["steps"] if "pytest" in s.get("run", "")]
    assert test_steps and test_steps[0]["env"]["FLEET_UI_TESTS"] == "1" and "tools/ci/ui_test_files.py" in test_steps[0]["run"]
    assert "playwright" in (REPO / "tests" / "requirements-ui.txt").read_text()
    assert "ui" in jobs["ci-ok"]["needs"]
    # The unit job and the round runner stay without Playwright (WF-101).
    assert "playwright" not in (REPO / "tests" / "requirements-ci.txt").read_text()


def test_under_fleet_ui_tests_a_browser_skip_fails(tmp_path):
    """AGU-018, INC-011, R12F-002: the UI browser tests skipped in every gate. In the UI job (FLEET_UI_TESTS=1) a skip for
    want of node, Chromium or playwright is a failure; elsewhere it stays a skip."""
    body = ("import pytest\n\n@pytest.mark.skipif(True, reason='node or a Playwright Chromium is missing')\n"
            "def test_browser():\n    pass\n\ndef test_other():\n    pytest.skip('CONTRACT.md not available')\n")
    # The file name does not matter: 53 browser tests sat in files without the test_monitor_ui_ prefix (round 22, TESTS 2).
    r = _child_pytest(tmp_path, body, "test_r99_ui.py", {"FLEET_UI_TESTS": "1"})
    assert r.returncode == 1 and "1 skipped, 1 error" in r.stdout and "may not skip here" in r.stdout, r.stdout[-1500:]
    r = _child_pytest(tmp_path, body, "test_monitor_ui_probe.py", {"FLEET_UI_TESTS": "1"})
    assert r.returncode == 1 and "1 skipped, 1 error" in r.stdout and "may not skip here" in r.stdout, r.stdout[-1500:]
    r = _child_pytest(tmp_path, body, "test_monitor_ui_probe.py", {"FLEET_UI_TESTS": "0"})
    assert r.returncode == 0 and "2 skipped" in r.stdout, r.stdout[-1500:]


USAGE = REPO / "tools" / "ci" / "actions-usage.py"


def _usage(tmp_path: Path, items: list, *args: str):
    f = tmp_path / "usage.json"
    f.write_text(json.dumps({"usageItems": items}))
    return subprocess.run([sys.executable, str(USAGE), "--json", str(f), "--month", "2026-12", *args], capture_output=True, text=True)


def test_actions_usage_flags_a_month_over_the_revisit_line(tmp_path):
    """FIX-071: revisit CI sizing when a month passes 1,600 minutes. Storage items (GigabyteHours) do not count."""
    item = {"product": "actions", "sku": "Actions Linux", "unitType": "Minutes"}
    store = {"product": "actions", "sku": "Actions storage", "unitType": "GigabyteHours", "quantity": 9999}
    r = _usage(tmp_path, [{**item, "quantity": 900}, {**item, "quantity": 650}, store])
    assert r.returncode == 0 and r.stdout.strip() == "ACTIONS-USAGE 2026-12 minutes=1550 line=1600 OK", r.stdout
    r = _usage(tmp_path, [{**item, "quantity": 900}, {**item, "quantity": 701}, store])
    assert r.returncode == 1 and r.stdout.strip() == "ACTIONS-USAGE 2026-12 minutes=1601 line=1600 OVER", r.stdout
    (tmp_path / "bad.json").write_text("{}")
    r = subprocess.run([sys.executable, str(USAGE), "--json", str(tmp_path / "bad.json"), "--month", "2026-12"], capture_output=True, text=True)
    assert r.returncode == 2 and "UNKNOWN" in r.stdout, r.stdout


def test_no_test_names_a_retired_hook_patch():
    """FIX-044: docstrings and skip reasons still named vet/r6..r10 patch files after main committed those hooks (9eb15e60).
    The pending chain (r11 and later, tests/conftest.py PENDING_PATCHES) may be named."""
    import re
    pat = re.compile(r"vet/r(?:[0-9]|10)(?:-[a-z]+)*-hook-patch\.diff")
    hits = [f"{f.name}:{n}" for f in sorted((REPO / "tests").glob("*.py")) if f.name != Path(__file__).name
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if pat.search(line)]
    assert not hits, hits


def test_no_test_runs_a_repo_script_by_a_cwd_relative_path():
    """FIX-027: test_fleet.py ran "tools/fleet/bin/fleet-seat-health" and "tools/fleet/bin/fleet-peer-watch" relative to the
    working directory, so a run from tests/ failed 7 rows. Scripts are named from the repo root (REPO / ...)."""
    import re
    pat = re.compile(r"""\[\s*["'](?:bash|sh|python3?)["'],\s*["'](?:tools|bin|claude-tree)/|^_?[A-Z_]+ = ["']tools/fleet/bin/""")
    hits = [f"{f.name}:{n}" for f in sorted((REPO / "tests").glob("*.py")) if f.name != Path(__file__).name
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if pat.search(line)]
    assert not hits, hits


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_revamp_folder_skips_name_the_folder():
    """AGU-036: tests that read the overhaul artifact folder skip on a host without it. Their reason names the folder, and
    ci.yaml (-rs) and the round runner (-rfEs) print every skip reason, so the skip is never silent."""
    import re
    for name in ("test_r6a_a8_plan_docs.py", "test_r9_runbook.py"):
        text = (REPO / "tests" / name).read_text(encoding="utf-8")
        m = re.search(r"needs_revamp = pytest\.mark\.skipif\(not ROLLOUT\.is_file\(\), reason=f\"([^\"]*)\"\)", text)
        assert m and "{REVAMP}" in m.group(1), name
    assert " -rfEs " in (REPO / "tools" / "ci" / "suite-parallel.sh").read_text()


def _unused_locals(path):
    """F841 in the stdlib: a plain `name = ...` in a function whose name the function never reads (no ruff on runners)."""
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        loads = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Load, ast.Del))}
        scoped = {name for n in ast.walk(fn) if isinstance(n, (ast.Global, ast.Nonlocal)) for name in n.names}
        own, todo = [], list(fn.body)
        while todo:  # statements in fn's own scope: not inside a nested class or function
            n = todo.pop()
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            own.append(n)
            todo.extend(ast.iter_child_nodes(n))
        for n in own:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                v = n.targets[0].id
                if v not in loads and v not in scoped and not v.startswith("_"):
                    out.append("%s:%d %s" % (path.relative_to(REPO), n.lineno, v))
    return out


def test_no_test_keeps_a_local_it_never_reads():
    """ARC-034 (L5-4): the old-dashboard tests and their F841 lines left at the round-13 cutover. The last one,
    test_graphiti_sync_ledger.py:135 `first`, is gone, and no new one comes back."""
    bad = [u for p in sorted((REPO / "tests").glob("*.py")) for u in _unused_locals(p)]
    assert not bad, bad
