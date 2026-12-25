"""Every update ships: a change to a packaged file raises VERSION, or a commit message says `Release-Skip: <reason>`.

The comparison starts at GESTALT_VERSION_BASE when CI names a commit, else where the branch left origin/main, else at the parent of main's
newest commit. Main is synced to the public repository after each green run, so that point is the last sync. The rule starts with the first
version that was published as a package: 0.1.0 was a source release."""
import os
import re
import subprocess
import tomllib
from pathlib import Path

import package_tree
import pytest

SKIP = re.compile(r"^Release-Skip: \S", re.MULTILINE)
SOURCE_ONLY = "0.1.0"
OVERLAY = "publish/overlay/"


def _git(repo: Path, *args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    return r.stdout.strip() if r.returncode == 0 else None


def packaged_paths(pyproject: str) -> list[str]:
    """The paths in the source tree that the wheel is made of, with the overlay's own copies."""
    data = tomllib.loads(pyproject)
    wheel = data["tool"]["hatch"]["build"]["targets"]["wheel"]
    paths = [*wheel["packages"], *wheel["force-include"], *data["project"]["license-files"], "pyproject.toml", "README.md"]
    return [p for p in paths if p != "README.md"] + [OVERLAY + p for p in paths]


def version_problem(repo: Path, base: str) -> str | None:
    """What is wrong between `base` and HEAD, or None."""
    then, now = (_git(repo, "show", f"{ref}:{OVERLAY}VERSION") for ref in (base, "HEAD"))
    if then in (None, SOURCE_ONLY) or then != now:
        return None
    changed = _git(repo, "diff", "--name-only", base, "HEAD", "--", *packaged_paths(_git(repo, "show", f"HEAD:{OVERLAY}pyproject.toml")))
    if not changed or SKIP.search(_git(repo, "log", "--format=%B", f"{base}..HEAD") or ""):
        return None
    return f"VERSION is still {now}, but these packaged files changed: {', '.join(changed.split())}. Raise {OVERLAY}VERSION, or say `Release-Skip: <reason>` in a commit message."


def base_of(repo: Path) -> str | None:
    named = os.environ.get("GESTALT_VERSION_BASE", "").strip()
    if named:
        assert _git(repo, "cat-file", "-e", f"{named}^{{commit}}") is not None, f"the checkout does not hold {named}; fetch the whole history"
        return named
    fork = _git(repo, "merge-base", "HEAD", "origin/main")
    return _git(repo, "rev-parse", "HEAD^") if fork and fork == _git(repo, "rev-parse", "HEAD") else fork


def test_a_changed_package_raises_the_version():
    if not (package_tree.REPO / "publish").is_dir():
        pytest.skip("the public tree receives one commit per sync, so only the source tree can compare")
    base = base_of(package_tree.REPO)
    if base is None:
        pytest.skip("this checkout has no history to compare with")
    assert version_problem(package_tree.REPO, base) is None


@pytest.fixture
def repo(tmp_path):
    """A small source tree with one released version."""
    r = tmp_path / "repo"
    (r / OVERLAY).mkdir(parents=True)
    (r / "tools" / "gestalt_core").mkdir(parents=True)
    (r / OVERLAY / "pyproject.toml").write_text(package_tree.shipped("pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8")
    _git(tmp_path, "init", "-q", str(r))
    _commit(r, "first", {OVERLAY + "VERSION": "0.2.0\n", "tools/gestalt_core/cli.py": "a = 1\n", "tools/other.py": "a = 1\n"})
    return r


def _commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    assert _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", message) is not None


@pytest.mark.parametrize("files, message, bad", [
    ({"tools/gestalt_core/cli.py": "a = 2\n"}, "change", True),
    ({"tools/gestalt_core/new.py": "a = 2\n"}, "change", True),
    ({OVERLAY + "knowledge/sample-rank-fusion.md": "# x\n"}, "change", True),
    ({"tools/gestalt_core/cli.py": "a = 2\n", OVERLAY + "VERSION": "0.2.1\n"}, "change", False),
    ({"tools/gestalt_core/cli.py": "a = 2\n"}, "change\n\nRelease-Skip: a comment only", False),
    ({"tools/gestalt_core/cli.py": "a = 2\n"}, "change\n\nRelease-Skip:", True),
    ({"tools/other.py": "a = 2\n"}, "change", False),
])
def test_the_rule(repo, files, message, bad):
    _commit(repo, message, files)
    problem = version_problem(repo, "HEAD^")
    assert bool(problem) is bad, problem


def test_the_rule_waits_for_the_first_published_package(repo):
    _commit(repo, "back", {OVERLAY + "VERSION": "0.1.0\n"})
    _commit(repo, "change", {"tools/gestalt_core/cli.py": "a = 3\n"})
    assert version_problem(repo, "HEAD^") is None


def test_a_base_that_is_not_in_the_checkout_is_an_error(repo, monkeypatch):
    monkeypatch.setenv("GESTALT_VERSION_BASE", "1" * 40)
    with pytest.raises(AssertionError, match="whole history"):
        base_of(repo)
