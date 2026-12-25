"""Every command in the README is listed in readme_commands.yaml, and the listed commands give what the README promises.

The groups run only when UV_FIND_LINKS names the folder with a freshly built package, as in the `readme` job of the public CI. The text that
runs is the text in the README. Two things stand in for the network: UV_FIND_LINKS and PIP_FIND_LINKS offer the fresh build, and git reads this
checkout in place of the repository on GitHub."""
import json
import os
import re
import shutil
import subprocess
import sys

import package_tree
import pytest

yaml = pytest.importorskip("yaml")

README = package_tree.shipped("README.md").read_text(encoding="utf-8")
FENCES = re.findall(r"^```(\w*)\n(.*?)^```$", README, re.M | re.S)
PROGRAMS = ("gestalt-memory", "uv", "uvx", "pip", "pipx", "claude", "git", "bash", "python3")
LIST = yaml.safe_load((package_tree.REPO / "tests" / "readme_commands.yaml").read_text(encoding="utf-8"))
COMMANDS, GROUPS = LIST["commands"], LIST["groups"]
DIST = os.environ.get("UV_FIND_LINKS")


def _readme_commands() -> list[str]:
    """Each line of a shell block without its comment, and each command that stands in a sentence."""
    lines = [ln for kind, text in FENCES if kind in ("", "sh", "bash") for ln in text.splitlines()]
    prose = re.sub(r"^```.*?^```$", "", README, flags=re.M | re.S)
    spans = [s for s in re.findall(r"`([^`\n]+)`", prose) if s.split()[0] in PROGRAMS and " " in s]
    return [c for c in (re.sub(r"\s+# .*$", "", ln).strip() for ln in [*lines, *spans]) if c]


# --- the list --------------------------------------------------------------------------------------

def test_every_command_in_the_readme_is_listed_and_no_other():
    listed, found = [c["run"] for c in COMMANDS], set(_readme_commands())
    assert len(listed) == len(set(listed))
    assert found - set(listed) == set(), "add these README commands to tests/readme_commands.yaml"
    assert set(listed) - found == set(), "the README no longer holds these commands"


def test_every_command_runs_somewhere_or_says_why_not():
    jobs = yaml.safe_load(package_tree.shipped(".github/workflows/ci.yaml").read_text(encoding="utf-8"))["jobs"]
    for c in COMMANDS:
        assert len({"in", "ci_job", "not_in_ci"} & set(c)) == 1, c
        if "in" in c:
            assert c["in"] in GROUPS, c
        elif "ci_job" in c:
            assert any(c["as"] in s.get("run", "") for s in jobs[c["ci_job"]]["steps"]), c
        else:
            assert len(c["not_in_ci"]) > 20, c


def test_the_public_ci_always_runs_the_readme_commands():
    jobs = yaml.safe_load(package_tree.shipped(".github/workflows/ci.yaml").read_text(encoding="utf-8"))["jobs"]
    (step,) = [s for s in jobs["readme"]["steps"] if "test_readme_commands.py" in s.get("run", "")]
    assert "if" not in step and "continue-on-error" not in step
    assert set(step["env"]) == {"UV_FIND_LINKS", "PIP_FIND_LINKS"} and '-m "not gpu"' in step["run"]


def test_the_readme_names_the_registry_entry_and_the_doi_of_the_citation():
    server = json.loads(package_tree.shipped("server.json").read_text(encoding="utf-8"))
    assert README.count(f"<!-- mcp-name: {server['name']} -->") == 1, "the MCP registry reads this line on PyPI"
    cite = yaml.safe_load(package_tree.shipped("CITATION.cff").read_text(encoding="utf-8"))
    assert set(re.findall(r"10\.5281/zenodo\.\d+", README)) == {cite["doi"]}


# --- the commands ----------------------------------------------------------------------------------

def _public_repo(tmp_path):
    """This checkout as a repository with the branch `release` that the marketplace file names. It holds the committed files only."""
    repo = tmp_path / "public"
    subprocess.run(["git", "clone", "-q", f"file://{package_tree.REPO}", str(repo)], check=True, capture_output=True, timeout=120)
    subprocess.run(["git", "branch", "-f", "release"], cwd=repo, check=True, capture_output=True, timeout=30)
    return repo


def _env(tmp_path, home) -> dict[str, str]:
    env = package_tree.clean_env(home, DISABLE_AUTOUPDATER="1", CLAUDE_CONFIG_DIR=str(home / ".claude"), PIP_FIND_LINKS=os.path.abspath(DIST),
                                 UV_FIND_LINKS=os.path.abspath(DIST), GIT_CONFIG_GLOBAL=str(home / ".gitconfig"))
    env = {k: v for k, v in env.items() if k == "CLAUDE_CONFIG_DIR" or not k.startswith(("CLAUDE", "ANTHROPIC", "VIRTUAL_ENV", "UV_TOOL", "PIPX", "XDG_"))}
    env["PATH"] = f"{home}/.local/bin:{env['PATH']}"
    if shutil.which("uv"):  # an empty home folder has no uv cache, so the test lends it this machine's
        env["UV_CACHE_DIR"] = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    if "HF_HOME" in os.environ:
        env["HF_HOME"] = os.environ["HF_HOME"]
    return env


def _run_group(name: str, tmp_path) -> dict[str, str]:
    """{command: its output}. All commands run in one shell, so `cd`, `export` and an activated environment last."""
    missing = [t for t in GROUPS[name]["tools"] if shutil.which(t) is None]
    assert missing == [], "UV_FIND_LINKS asks for the README commands, so their tools must be here"
    home, out = tmp_path / "home", tmp_path / "out"
    env = _env(tmp_path, home)
    out.mkdir()
    shutil.copytree(package_tree.FIXTURE, home / "notes")
    (home / "notes" / "question.md").write_text("# Questions\n\nYour question about the garden has an answer here.\n", encoding="utf-8")
    if "git" in GROUPS[name]["tools"]:
        repo = _public_repo(tmp_path)
        there = ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
        spellings = "".join(f'\tinsteadOf = "{host}phbui/gestalt-memory{end}"\n' for host in there for end in ("", ".git"))
        (home / ".gitconfig").write_text(f'[url "file://{repo}"]\n{spellings}', encoding="utf-8")
    run = [c["run"] for c in COMMANDS if c.get("in") == name]
    script = "".join("{\n%s\n} > '%s/%d' 2>&1 < /dev/null || exit 1\n" % (text, out, i) for i, text in enumerate(run))
    script = script.replace("/path/to/notes", str(home / "notes")).replace("/path/to/gestalt-memory", str(tmp_path / "public"))
    r = subprocess.run(["bash", "-c", script], env=env, cwd=home, capture_output=True, text=True, timeout=1500)
    done = {text: (out / str(i)).read_text(encoding="utf-8") for i, text in enumerate(run) if (out / str(i)).exists()}
    assert r.returncode == 0 and len(done) == len(run), f"{list(done)[-1]}\n{list(done.values())[-1][-3000:]}{r.stderr[-1000:]}"
    for c in COMMANDS:
        if c.get("in") == name and "expect" in c:
            assert re.search(c["expect"], done[c["run"]]), f"{c['run']}\n{done[c['run']][-3000:]}"
    return done


needs_dist = pytest.mark.skipif(not DIST, reason="UV_FIND_LINKS names no folder with a built package")
needs_public_tree = pytest.mark.skipif((package_tree.REPO / "publish").is_dir(), reason="only the public tree can be cloned and installed from")


@needs_dist
@needs_public_tree
def test_the_commands_for_an_installed_package(tmp_path):
    done = _run_group("machine", tmp_path)
    printed = next(text for kind, text in FENCES if kind == "text").splitlines()
    got = done['gestalt-memory search --sample -n 2 "why use ranks instead of scores"'].splitlines()
    assert len(got) == len(printed) and all(g.startswith(p.removesuffix("...")) for g, p in zip(got, printed)), "\n".join(got)

    home = tmp_path / "home"
    options = json.loads((home / ".claude" / "settings.json").read_text())["pluginConfigs"]["gestalt-memory@phbui"]["options"]
    assert options == {"notes_dir": str(home / "notes")}
    env = _env(tmp_path, home)
    version = subprocess.run(["gestalt-memory", "--version"], env=env, capture_output=True, text=True, timeout=60).stdout.split()[-1]
    assert [f for f in os.listdir(DIST) if f.startswith(f"gestalt_memory-{version}-")], f"{version} is not the version in {DIST}"

    (settings,) = [json.loads(text) for kind, text in FENCES if kind == "json"]
    ((hook,),) = [group["hooks"] for group in settings["hooks"]["UserPromptSubmit"]]
    event = json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "zebra crossing"})
    r = subprocess.run(["sh", "-c", hook["command"]], input=event, env=env, cwd=home, capture_output=True, text=True, timeout=60)
    answer = json.loads(r.stdout)["hookSpecificOutput"]
    assert (r.returncode, answer["hookEventName"]) == (0, "UserPromptSubmit")
    assert "birds/zebra-finch.md" in answer["additionalContext"] and len(answer["additionalContext"]) <= 1500


@needs_dist
@needs_public_tree
def test_the_install_with_pipx(tmp_path):
    _run_group("pipx", tmp_path)


@needs_dist
@needs_public_tree
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason=GROUPS["clone"]["linux_only"])
def test_the_commands_for_a_clone(tmp_path):
    _run_group("clone", tmp_path)


@needs_dist
@needs_public_tree
def test_the_links_for_another_project(tmp_path):
    _run_group("links", tmp_path)
    links = tmp_path / "home" / ".claude"
    assert json.loads((links / "settings.json").read_text())["hooks"] and list((links / "skills").glob("*/SKILL.md"))
    assert (links / "hooks").is_dir() and (links / "rules").is_dir()


@pytest.mark.gpu
@needs_dist
def test_the_commands_that_need_a_model(tmp_path):
    _run_group("models", tmp_path)
