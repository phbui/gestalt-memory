"""Nothing is published by accident: the locks of the release workflow, and the gate in front of it.

The first check of release.yaml is run here as the script it is, with stand-ins for gh, git and curl."""
import json
import os
import re
import subprocess

import package_tree
import pytest

yaml = pytest.importorskip("yaml")


def _load(name: str) -> dict:
    return yaml.safe_load(package_tree.shipped(f".github/workflows/{name}").read_text(encoding="utf-8"))


RELEASE, CI = _load("release.yaml"), _load("ci.yaml")
JOBS = RELEASE["jobs"]
VERSION = "9.8.7"  # made up, because the version in the repository may be one that can never be released
STUBS = {  # gh writes down every call that changes something
    "gh": '''#!/bin/sh
case "$*" in
  *--jq*visibility*) echo "$VISIBILITY" ;;
  "release view"*) exit "$NOT_RELEASED" ;;
  *) echo "$*" >> calls ;;
esac
''',
    "git": '#!/bin/sh\n[ "$1" = ls-remote ] && exit "$NO_TAG"\nexit "$NOT_ON_MAIN"\n',
    "curl": '#!/bin/sh\nprintf %s "$PYPI_CODE"\n',
}


ALL_JOBS = {**CI["jobs"], **JOBS}


def _script(job: str) -> str:
    """The script of the job that this file tests: the one that makes the tag, else the first check."""
    return next(s["run"] for s in ALL_JOBS[job]["steps"] if ("git/refs" if job == "tag" else "RELEASE_MODE") in s.get("run", ""))


def _run(job: str, tmp_path, version=VERSION, script=None, **env):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, text in STUBS.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (tmp_path / "VERSION").write_text(version + "\n")
    out = tmp_path / "output"
    out.write_text("")
    base = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "0" * 40, "GITHUB_RUN_NUMBER": "7", "GITHUB_OUTPUT": str(out),
            "GITHUB_REF": f"refs/tags/v{version}", "VISIBILITY": "public", "NOT_ON_MAIN": "0", "NOT_RELEASED": "1", "NO_TAG": "2", "PYPI_CODE": "404", "MODE": "pypi", "INDEX": "pypi", "HAS_TOKEN": "true"}
    r = subprocess.run(["bash", "-c", script or _script(job)], env={**base, **env}, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout, dict(ln.split("=", 1) for ln in out.read_text().splitlines())


@pytest.mark.parametrize("env, message", [
    ({"VISIBILITY": "private"}, "The repo is private."),
    ({"VISIBILITY": "private", "INDEX": "testpypi", "MODE": "testpypi"}, "The repo is private."),
    ({"MODE": ""}, "RELEASE_MODE is '', not 'pypi'."),
    ({"MODE": "testpypi"}, "RELEASE_MODE is 'testpypi', not 'pypi'."),
    ({"MODE": "", "INDEX": "testpypi"}, "RELEASE_MODE is '', not 'testpypi'."),
    ({"HAS_TOKEN": "false"}, "The API token for pypi is not set."),
    ({"GITHUB_REF": "refs/heads/main"}, f"Run this on the tag v{VERSION}."),
    ({"NOT_ON_MAIN": "1"}, "is not on main"),
    ({"PYPI_CODE": "503"}, "PyPI answered 503."),
])
def test_the_first_job_stops_a_release_that_is_not_allowed(tmp_path, env, message):
    code, out, result = _run("preflight", tmp_path, **env)
    assert code != 0 and message in out and result == {}


@pytest.mark.parametrize("env, version, on_index", [
    ({}, VERSION, "false"),
    ({"PYPI_CODE": "200"}, VERSION, "true"),
    ({"INDEX": "testpypi", "MODE": "testpypi", "GITHUB_REF": "refs/heads/main"}, f"{VERSION}.dev7", "false"),
    ({"INDEX": "none", "MODE": "", "VISIBILITY": "private", "HAS_TOKEN": "false", "GITHUB_REF": "refs/heads/main"}, f"{VERSION}.dev7", "false"),
])
def test_the_first_job_lets_an_allowed_run_through(tmp_path, env, version, on_index):
    assert _run("preflight", tmp_path, **env)[::2] == (0, {"version": version, "on_index": on_index})


def _makers() -> list[str]:
    """Every job of both workflows that can make something public: it may write to the repository, sign in elsewhere, or upload."""
    return [n for n, j in ALL_JOBS.items() if "write" in json.dumps(j.get("permissions", {})) or "gh-action-pypi-publish" in json.dumps(j)]


def test_the_jobs_that_make_something_public_are_known():
    assert set(_makers()) - {"tag"} == {"publish", "github-release", "mcp-registry"}
    assert "tag" not in CI["jobs"] or "tag" in _makers()


@pytest.mark.parametrize("job", _makers())
def test_each_of_them_checks_both_locks_before_anything_else(tmp_path, job):
    """A rerun of one job skips the first job and replays the old event, so each job asks GitHub itself, in its first step."""
    first = ALL_JOBS[job]["steps"][0]
    assert first.get("name", "").startswith("Check both locks again"), "the first step must be the check"
    assert "github.event" not in json.dumps(first) and "gh api" in first["run"], "the event is a copy from the first attempt"
    assert first["env"]["MODE"] == "${{ vars.RELEASE_MODE }}" and first["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert first["env"]["INDEX"] in ("pypi", "${{ inputs.index }}") and not {"if", "continue-on-error"} & set(first)
    cases = [({}, 0), ({"VISIBILITY": "private"}, 1), ({"VISIBILITY": ""}, 1), ({"MODE": ""}, 1), ({"MODE": "testpypi"}, 1)]
    for env, code in cases:
        assert _run(job, tmp_path, script=first["run"], **env)[0] == code, env


TAG = pytest.mark.skipif("tag" not in CI["jobs"], reason="the public ci.yaml has no tag job yet")


@pytest.mark.parametrize("version", ["0.0.9", "0.1.0", "0.1.1"])
def test_a_version_before_the_first_package_is_never_released(tmp_path, version):
    """0.1.0 was a source release that has a permanent archive, and its tag is gone. The first package is 0.2.0."""
    code, out, result = _run("preflight", tmp_path, version)
    assert code != 0 and "The first version that can be released is 0.2.0" in out and result == {}
    assert _run("preflight", tmp_path, version, INDEX="none")[0] == 0, "a build without a release still works"


def test_the_first_package_and_later_ones_can_be_released(tmp_path):
    for version in ("0.2.0", "0.10.0", "1.0.0"):
        assert _run("preflight", tmp_path, version)[::2] == (0, {"version": version, "on_index": "false"})


def _tag(tmp_path, version=VERSION, **env):
    code, out, _ = _run("tag", tmp_path, version, **env)
    calls = tmp_path / "calls"
    return code, out, calls.read_text().splitlines() if calls.exists() else []


@TAG
def test_the_tag_job_leaves_a_version_before_the_first_package_alone(tmp_path):
    for version in ("0.0.9", "0.1.0", "0.1.1"):
        code, out, calls = _tag(tmp_path, version)
        assert (code, calls) == (0, []) and "The first version that can be released is 0.2.0" in out


@TAG
def test_the_tag_job_tags_a_new_version_and_starts_its_release(tmp_path):
    start = "workflow run release.yaml --ref v0.2.0 -f index=pypi"
    assert _tag(tmp_path, "0.2.0")[::2] == (0, [f"api -X POST repos/o/r/git/refs -f ref=refs/tags/v0.2.0 -f sha={'0' * 40}", start])
    (tmp_path / "calls").unlink()
    assert _tag(tmp_path, "0.2.0", NO_TAG="0")[::2] == (0, [start]), "a tag without a release is picked up again"
    (tmp_path / "calls").unlink()
    assert _tag(tmp_path, "0.2.0", NOT_RELEASED="0")[::2] == (0, [])


def test_only_the_publish_job_can_upload_and_it_waits_for_the_locks():
    text = {name: json.dumps(job) for name, job in JOBS.items()}
    assert [n for n, t in text.items() if "gh-action-pypi-publish" in t or "twine upload" in t or "uv publish" in t] == ["publish"]
    assert [n for n, t in text.items() if "PYPI_API_TOKEN }}" in t] == ["publish"], "only one job receives a token"
    job = JOBS["publish"]
    assert set(job["needs"]) == {"preflight", "build"}
    for part in ("inputs.index != 'none'", "vars.RELEASE_MODE == inputs.index", "github.event.repository.visibility == 'public'"):
        assert part in job["if"]
    assert "id-token" not in job["permissions"], "the upload uses a token and no trusted publisher"


def test_each_index_gets_its_own_token_and_never_the_other_one():
    uploads = [s for s in JOBS["publish"]["steps"] if s.get("uses", "").startswith("pypa/gh-action-pypi-publish@")]
    assert [(s.get("if"), s["with"]["repository-url"], s["with"]["password"]) for s in uploads] == [
        ("inputs.index == 'testpypi'", "https://test.pypi.org/legacy/", "${{ secrets.TESTPYPI_API_TOKEN }}"),
        ("inputs.index == 'pypi'", "https://upload.pypi.org/legacy/", "${{ secrets.PYPI_API_TOKEN }}"),
    ]


def test_a_public_record_is_made_only_after_the_package_was_installed_back():
    assert "inputs.index == 'pypi'" in JOBS["github-release"]["if"] and "needs.check-install.result == 'success'" in JOBS["github-release"]["if"]
    assert "needs.github-release.result == 'success'" in JOBS["mcp-registry"]["if"]
    writers = {n for n, j in JOBS.items() if "write" in json.dumps(j["permissions"])}
    assert writers == {"github-release", "mcp-registry"} and RELEASE["permissions"] == {}


def test_no_step_of_a_release_waits_for_a_person():
    """A job that names an environment waits for that environment's reviewers and may read its secrets, so no job names one. The tokens are
    secrets of the repository, which the first job can see."""
    assert [n for n, j in ALL_JOBS.items() if "environment" in j] == []
    seen = json.dumps(JOBS["preflight"])
    assert "secrets.PYPI_API_TOKEN != ''" in seen and "secrets.TESTPYPI_API_TOKEN != ''" in seen
    text = package_tree.shipped(".github/workflows/release.yaml").read_text(encoding="utf-8")
    assert "GitHub release makes Zenodo archive a permanent copy" in text, "whoever turns releases on must read that a release cannot be taken back"


def test_only_a_dispatch_starts_the_release_and_it_builds_only_by_default():
    trigger = RELEASE[True]  # YAML reads the key `on` as true
    assert list(trigger) == ["workflow_dispatch"]
    assert trigger["workflow_dispatch"]["inputs"]["index"]["default"] == "none"


def test_every_action_of_the_release_is_pinned_to_a_commit():
    uses = [s["uses"] for job in JOBS.values() for s in job["steps"] if "uses" in s]
    assert uses and all(re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", u) for u in uses), uses


def test_a_failed_job_of_the_public_ci_stops_the_tag():
    """GitHub skips a job when one it needs has failed, so `tag` must need every other job."""
    jobs = CI["jobs"]
    if "tag" not in jobs:
        pytest.skip("the public ci.yaml has no tag job yet")
    assert set(jobs["tag"]["needs"]) == set(jobs) - {"tag"}
    for part in ("github.event_name != 'pull_request'", "github.ref == 'refs/heads/main'", "vars.RELEASE_MODE == 'pypi'", "github.event.repository.visibility == 'public'"):
        assert part in jobs["tag"]["if"]
    assert "always()" not in jobs["tag"]["if"] and "cancelled()" not in jobs["tag"]["if"], "either would run the job after a failure"


def test_only_the_tag_job_starts_the_release():
    folder = package_tree.shipped(".github/workflows/release.yaml").parent
    starters = [(p.name, name) for p in sorted(folder.glob("*.y*ml")) for name, job in yaml.safe_load(p.read_text(encoding="utf-8"))["jobs"].items()
                if "release.yaml" in json.dumps(job)]
    assert starters in ([], [("ci.yaml", "tag")])
