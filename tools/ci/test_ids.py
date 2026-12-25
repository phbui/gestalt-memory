#!/usr/bin/env python3
"""test_ids.py: fail when a test of the base commit is gone, unless tests/removed-tests.txt names it with a reason.

    python3 tools/ci/test_ids.py --ran unit-1.xml unit-2.xml    what the unit parts ran, against the base commit's tests
    python3 tools/ci/test_ids.py --browser --ran ui.xml         what the ui job ran, against the base commit's browser tests
    python3 tools/ci/test_ids.py --base origin/main             this checkout's own collection, against that commit's (by hand)

It counts results per test function, so a parametrized test that loses rows is seen too. On GitHub the base is the newest first-parent
ancestor whose CI run on main ended green, so a loss stays red on every run until it is mended or named, also when the run that first
saw it was cancelled. Elsewhere it is the first parent. This replaced the hand-raised numbers of suite-floor.txt on 2026-12-24:
the file said 8,283 while a run held 8,404, and two branches that added tests both had to edit it.

A row of removed-tests.txt is `tests/test_x.py::test_name  # why`, or `tests/test_x.py  # why` for a whole file. Only a row that the
base commit does not hold counts, so an old row never excuses a later loss.

pytest collects nothing from a file that skips as a whole module (a package or the decrypted notes are missing). The test names in such
a file are read from its source instead, and must stand in the source here. Lost rows of a parametrized test are not seen there.
Exit 0 none is gone, 1 some are, 2 it could not compare.
"""
from __future__ import annotations

import argparse
import ast
import collections
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
REMOVED = "tests/removed-tests.txt"
OUT_VAR = "GESTALT_TEST_IDS_OUT"


def key(nodeid: str) -> str:
    return nodeid.split("[", 1)[0]


# --- the pytest plugin of the child collection (-p test_ids) ---------------------------------------------------------------------
def pytest_collectreport(report):
    if report.failed:
        _broken.append(report.nodeid)


def pytest_collection_finish(session):
    out = os.environ.get(OUT_VAR)
    if not out:
        return
    browser = next((p.is_browser_test for p in session.config.pluginmanager.get_plugins() if hasattr(p, "is_browser_test")), None)
    Path(out).write_text(json.dumps({"tests": collections.Counter(key(i.nodeid) for i in session.items), "broken": _broken,
                                     "browser": sorted({key(i.nodeid) for i in session.items if browser(i)}) if browser else None}))


_broken: list[str] = []


def collect(tree: Path) -> dict:
    """The tests that pytest collects in a tree. A file that does not import is listed under `broken`."""
    with tempfile.TemporaryDirectory(prefix="test-ids.") as tmp:
        out = Path(tmp) / "ids.json"
        env = {**os.environ, OUT_VAR: str(out), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(HERE)}
        r = subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q", "--collect-only", "--continue-on-collection-errors",
                            "-p", "no:cacheprovider", "-p", "test_ids"], cwd=tree, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if not out.is_file():
            stop("the collection of %s failed (rc %d)\n%s" % (tree, r.returncode, (r.stdout + r.stderr)[-3000:]))
        return json.loads(out.read_text())


def ran(junits: list[str]) -> collections.Counter:
    """Results per test function in junit files. A module that skipped as a whole has no classname and holds no test."""
    got: collections.Counter = collections.Counter()
    for path in junits:
        for case in ET.parse(path).iter("testcase"):
            m = re.fullmatch(r"(tests(?:\.[a-z0-9_]\w*)+)((?:\.[A-Z_]\w*)*)", case.get("classname", ""))  # a class starts with a capital
            if m:
                got[key(m[1].replace(".", "/") + ".py" + m[2].replace(".", "::") + "::" + case.get("name", ""))] += 1
    return got


def rows(text: str) -> dict[str, str]:
    """name -> the whole row. A row without a reason is refused."""
    out = {}
    for ln in text.splitlines():
        if ln.strip() and not ln.startswith("#"):
            name, _, why = ln.partition("#")
            if not why.strip():
                stop("%s: %r gives no reason after a #" % (REMOVED, ln))
            out[name.strip()] = " ".join(ln.split())
    return out


def in_source(tree: Path, rel: str) -> set[str]:
    """The test functions that a file's source defines, named as key() names them. Empty when there is no such file or it does not parse."""
    def walk(node, prefix):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if n.name.startswith("test"):
                    yield prefix + n.name
            elif isinstance(n, ast.ClassDef):
                if n.name.startswith("Test"):
                    yield from walk(n, prefix + n.name + "::")
            else:
                yield from walk(n, prefix)
    try:
        return set(walk(ast.parse((tree / rel).read_bytes()), rel + "::"))
    except (OSError, SyntaxError, ValueError):
        return set()


def uncollected(tree: Path, got: dict) -> set[str]:
    """The tests in the source of the files from which pytest collected nothing. A file that does not import is reported by itself."""
    seen = {t.split("::")[0] for t in [*got["tests"], *got["broken"]]}
    files = {str(p.relative_to(tree)) for pat in ("test_*.py", "*_test.py") for p in (tree / "tests").rglob(pat)}
    return {t for rel in files - seen for t in in_source(tree, rel)}


def gone(base: dict[str, int], head: dict[str, int], excused: set[str]) -> list[str]:
    return ["%s: %d at the base, %d here" % (t, n, head.get(t, 0)) for t, n in sorted(base.items())
            if head.get(t, 0) < n and not {t, t.split("::")[0]} & excused]


# --- the base commit --------------------------------------------------------------------------------------------------------------
def git(repo: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, errors="replace")
    if check and r.returncode:
        stop("git %s failed: %s" % (" ".join(args), r.stderr.strip()[-400:]))
    return r.stdout.strip()


def base_commit(repo: Path) -> str:
    """'' when the commit has no parent. A shallow clone still names the parents in the commit object, so the base can be fetched."""
    parents = re.findall(r"^parent (\w+)$", git(repo, "cat-file", "-p", "HEAD").split("\n\n")[0], re.M)
    if parents and os.environ.get("GITHUB_EVENT_PATH"):
        return last_green(parents[0])
    return parents[0] if parents else ""


def api(path: str):
    for pause in (0, 5, 15):
        time.sleep(pause)
        r = subprocess.run(["gh", "api", "repos/%s/%s" % (os.environ.get("GITHUB_REPOSITORY", ""), path)], capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)
    stop("gh api %s failed: %s" % (path, r.stderr.strip()[-400:]))


def last_green(sha: str) -> str:
    """sha or its newest first-parent ancestor whose CI run on main ended green. The commit before a push is no base: when that push lost
    a test, the next one would compare with the loss and end green (2026-12-24). The history comes from the API, the checkout has none."""
    runs = api("actions/workflows/ci.yaml/runs?branch=main&status=success&per_page=100")["workflow_runs"]
    # A pull request from a fork's own `main` has that branch name too, so the event counts.
    green = {r["head_sha"] for r in runs if r["conclusion"] == "success" and r["event"] in ("push", "workflow_dispatch")}
    parent: dict[str, str] = {}
    at = sha
    for page in range(1, 11):
        parent.update((c["sha"], c["parents"][0]["sha"] if c["parents"] else "") for c in api("commits?sha=%s&per_page=100&page=%d" % (sha, page)))
        while at in parent:
            if at in green:
                return at
            at = parent[at]
        if not at:
            break
    stop("no first-parent ancestor from %s on has a green CI run on main, so there is nothing to compare with" % sha[:8])


def fetch(repo: Path, sha: str) -> None:
    for pause in (0, 5, 15):
        if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode == 0:
            return
        time.sleep(pause)
        git(repo, "fetch", "-q", "--depth=1", "origin", sha, check=False)
    git(repo, "cat-file", "-e", sha + "^{commit}")


def stop(why: str):
    print("test_ids: " + why, file=sys.stderr)
    sys.exit(2)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ran", nargs="+", metavar="JUNIT", help="junit files of the runs that together hold every test")
    ap.add_argument("--browser", action="store_true", help="compare the browser tests alone")
    ap.add_argument("--base", default="", help="the commit to compare with (default: see above)")
    ap.add_argument("--repo", default=str(HERE.parent.parent))
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    sha = a.base or base_commit(repo)
    if not sha:
        # The one-commit checkout of tools/ci/ci_local.py. On GitHub every commit under test has a parent.
        if os.environ.get("GITHUB_EVENT_PATH"):
            stop("the commit under test has no parent, so there is nothing to compare with")
        print("test_ids: this checkout has no base commit, so the comparison is left to GitHub")
        return 0
    if not a.base:
        fetch(repo, sha)
    sha = git(repo, "rev-parse", "--verify", sha + "^{commit}")
    from ci_local import snapshot
    with tempfile.TemporaryDirectory(prefix="test-ids-base.") as tmp:
        snapshot(repo, sha, Path(tmp) / "gestalt")
        base = collect(Path(tmp) / "gestalt")
        unseen = set() if a.browser else uncollected(Path(tmp) / "gestalt", base)  # the coverage job judges these for the ui job too
    want = base["tests"]
    if not want:
        stop("the base commit %s holds no test" % sha[:8])
    if a.browser:
        if base["browser"] is None:
            stop("the base commit's tests/conftest.py has no is_browser_test")
        want = {t: want[t] for t in base["browser"]}
    have = ran(a.ran) if a.ran else collect(repo)["tests"]
    old = set(rows(git(repo, "show", "%s:%s" % (sha, REMOVED), check=False)).values())
    listed = repo / REMOVED
    new = {name for name, row in (rows(listed.read_text()) if listed.is_file() else {}).items() if row not in old}
    lost = gone(want, have, new)
    here = {t for rel in {t.split("::")[0] for t in unseen} for t in in_source(repo, rel)}
    lost += ["%s: in the source at the base, not here (its file collects nothing in this job)" % t for t in sorted(unseen - here) if not {t, t.split("::")[0]} & new]
    # A test file that the base cannot import here hides its tests, so it needs a row as well.
    lost += ["%s: does not import at the base with today's packages, so its tests are unknown" % f for f in base["broken"] if key(f).split("::")[0] not in new]
    print("test_ids: base %s holds %d %stests in %d functions, this run %d" % (sha[:8], sum(want.values()), "browser " * a.browser, len(want), sum(have.values())))
    if unseen:
        print("test_ids: %d more tests are compared by name, because their %d files collect nothing here" % (len(unseen), len({t.split("::")[0] for t in unseen})))
    if lost:
        print("::error::%d test functions are gone or lost rows. Put them back, or name each in %s with a reason:" % (len(lost), REMOVED))
        print("\n".join("  " + ln for ln in lost))
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
