"""The Claude Code plugin: its files agree with the package, its server answers, and its prompt hook stays off until the user turns it on.

The commands run here are the ones that .mcp.json and hooks.json name, with the values that Claude Code puts in place of its variables."""
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib

import package_tree
import pytest

UV, CLAUDE = shutil.which("uv"), shutil.which("claude")
needs_uv = pytest.mark.skipif(UV is None, reason="uv is not installed")
needs_claude = pytest.mark.skipif(CLAUDE is None, reason="the claude command is not installed")


def _json(rel: str) -> dict:
    return json.loads(package_tree.shipped(rel).read_text(encoding="utf-8"))


def _toml(rel: str) -> dict:
    return tomllib.loads(package_tree.shipped(rel).read_text(encoding="utf-8"))


def _run(argv, env, cwd, stdin="", timeout=90) -> subprocess.CompletedProcess:
    return subprocess.run([str(a) for a in argv], env=env, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=timeout)


# --- the files -------------------------------------------------------------------------------------

def test_the_marketplace_the_plugin_and_the_package_agree():
    market, plugin = _json(".claude-plugin/marketplace.json"), _json("plugin/.claude-plugin/plugin.json")
    (entry,) = market["plugins"]
    assert market["name"] == "phbui" and entry["name"] == plugin["name"] == "gestalt-memory"
    assert entry["source"] == {"source": "git-subdir", "url": "https://github.com/phbui/gestalt-memory.git", "path": "plugin", "ref": "release"}
    assert "version" not in entry, "Claude Code reads the version in plugin.json, so a second one could only disagree"
    assert plugin["version"] == package_tree.shipped("VERSION").read_text(encoding="utf-8").strip()


def test_the_options_ask_for_a_folder_and_leave_the_hook_off():
    options = _json("plugin/.claude-plugin/plugin.json")["userConfig"]
    assert set(options) == {"notes_dir", "inject_notes"}
    assert options["notes_dir"]["type"] == "directory" and options["notes_dir"]["required"] is True
    assert options["inject_notes"]["type"] == "boolean" and options["inject_notes"]["default"] is False


def test_the_plugin_pins_the_dependency_of_the_package():
    package, plugin = _toml("pyproject.toml")["project"], _toml("plugin/pyproject.toml")
    assert plugin["project"]["dependencies"] == package["dependencies"] and plugin["project"]["requires-python"] == package["requires-python"]
    assert plugin["tool"]["uv"]["package"] is False, "nothing is built when the server starts"
    lock = _toml("plugin/uv.lock")
    (root,) = [p for p in lock["package"] if p["name"] == plugin["project"]["name"]]
    assert root["metadata"]["requires-dist"] == [{"name": "mcp", "specifier": ">=1.0,<1.30"}], "run `uv lock` in plugin/"
    assert all(p["source"] == {"registry": "https://pypi.org/simple"} for p in lock["package"] if p is not root)


def test_the_copied_code_is_the_code_of_the_package():
    import check_dist

    plugin = package_tree.REPO / "plugin"
    if not plugin.is_dir():
        pytest.skip("the exporter fills plugin/lib, so only the public tree holds it")
    lib = {p.relative_to(plugin / "lib").as_posix(): p.read_bytes() for p in (plugin / "lib").rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    want = check_dist.wheel_files()
    assert sorted(lib) == sorted(want) and [n for n in want if lib[n] != want[n]] == []


def test_the_public_ci_always_checks_the_plugin():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load(package_tree.shipped(".github/workflows/ci.yaml").read_text(encoding="utf-8"))["jobs"]
    (step,) = [s for s in jobs["readme"]["steps"] if "claude plugin validate" in s.get("run", "")]
    assert "if" not in step and "continue-on-error" not in step
    for line in ("claude plugin validate . --strict", "claude plugin validate ./plugin --strict", "pytest -q -rs tests/test_plugin.py"):
        assert line in step["run"], "this job has uv and Claude Code, which the unit job lacks"


# --- the hook --------------------------------------------------------------------------------------

def _hook_command() -> str:
    (group,) = _json("plugin/hooks/hooks.json")["hooks"]["UserPromptSubmit"]
    (hook,) = group["hooks"]
    assert hook["type"] == "command" and "args" not in hook
    return hook["command"]


def _hook(plugin, home, option, stdin="", **env):
    """One prompt event, given to the hook as Claude Code does. `option` is the switch, and None leaves it unset."""
    base = package_tree.clean_env(home, CLAUDE_PLUGIN_ROOT=str(plugin), **env)
    base.pop("CLAUDE_PLUGIN_OPTION_INJECT_NOTES", None)
    if option is not None:
        base["CLAUDE_PLUGIN_OPTION_INJECT_NOTES"] = option
    return _run(["sh", "-c", _hook_command()], base, home, stdin)


@pytest.mark.parametrize("option, starts", [(None, False), ("false", False), ("", False), ("0", False), ("true", True)])
def test_the_hook_starts_python_only_when_it_is_on(tmp_path, option, starts):
    """A stand-in for uv notes that it was started, then fails with code 2, which would make Claude Code drop the prompt."""
    plugin = package_tree.lay_out_plugin(tmp_path / "the plugin")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "uv").write_text(f'#!/bin/sh\ntouch "{tmp_path}/started"\nexit 2\n')
    (tmp_path / "bin" / "uv").chmod(0o755)
    r = _hook(plugin, tmp_path / "home", option, PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    assert (r.returncode, r.stdout) == (0, "")
    assert (tmp_path / "started").exists() is starts


# --- the server and the hook, for real -------------------------------------------------------------

def _uv_env() -> dict[str, str]:
    """An empty home folder has no uv cache and no Python of uv's own, so the tests lend it this machine's."""
    cache = subprocess.run([UV, "cache", "dir"], capture_output=True, text=True, timeout=30).stdout.strip()
    return {"UV_CACHE_DIR": cache, "UV_PYTHON": sys.executable}


def _server(plugin, notes) -> tuple[list[str], dict[str, str]]:
    (server,) = _json("plugin/.mcp.json")["mcpServers"].values()

    def fill(text: str) -> str:
        return text.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin)).replace("${user_config.notes_dir}", str(notes))

    return [fill(a) for a in (server["command"], *server["args"])], {k: fill(v) for k, v in server["env"].items()}


@needs_uv
def test_the_server_answers_and_the_hook_adds_at_most_1500_characters(tmp_path):
    plugin, notes, home = package_tree.lay_out_plugin(tmp_path / "the plugin"), tmp_path / "my notes", tmp_path / "home"
    shutil.copytree(package_tree.FIXTURE, notes)
    (notes / "long.md").write_text("# Zebra\n\n" + "A zebra crossing is painted in stripes. " * 200, encoding="utf-8")
    event = json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "zebra crossing"})
    uv = _uv_env()

    def ask(option):
        return _hook(plugin, home, option, event, CLAUDE_PLUGIN_OPTION_NOTES_DIR=str(notes), **uv)

    before = ask("true")
    assert (before.returncode, before.stdout) == (0, ""), "the hook never builds an index"
    argv, env = _server(plugin, notes)
    session = package_tree.Session(argv, package_tree.clean_env(home, **env, **uv), home)
    try:
        session.start()
        assert sorted(t["name"] for t in session.send("tools/list")["tools"]) == ["gestalt_read", "gestalt_search"]
        assert "birds/zebra-finch.md" in session.call("gestalt_search", query="zebra crossing")
        assert session.close() == 0
    finally:
        session.stop()
    assert ask("false").stdout == "" == ask(None).stdout
    on = ask("true")
    text = json.loads(on.stdout)["hookSpecificOutput"]["additionalContext"]
    assert on.returncode == 0 and "long.md" in text and 1000 < len(text) <= 1500
    assert not (plugin / ".venv").exists() and not (home / ".claude").exists()


# --- Claude Code itself ----------------------------------------------------------------------------

def _claude(home, *args, cwd=None):
    env = {k: v for k, v in package_tree.clean_env(home).items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
    extra = _uv_env() if UV else {}
    return _run([CLAUDE, *args], {**env, **extra, "CLAUDE_CONFIG_DIR": str(home / ".claude"), "DISABLE_AUTOUPDATER": "1"}, cwd or home)


@needs_claude
def test_claude_code_accepts_both_folders(tmp_path):
    tree = tmp_path / "tree"
    shutil.copytree(package_tree.shipped(".claude-plugin"), tree / ".claude-plugin")
    package_tree.lay_out_plugin(tree / "plugin")
    for folder in (tree, tree / "plugin"):
        r = _claude(tmp_path / "home", "plugin", "validate", folder, "--strict")
        assert r.returncode == 0 and "Validation passed" in r.stdout, r.stdout + r.stderr


@needs_uv
@needs_claude
@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_an_install_from_the_release_branch_connects(tmp_path):
    """The marketplace file with one change: its address is a local repository, whose main branch is ahead of `release`."""
    repo, market, home, notes = tmp_path / "repo", tmp_path / "market", tmp_path / "home", tmp_path / "my notes"
    shutil.copytree(package_tree.FIXTURE, notes)
    package_tree.lay_out_plugin(repo / "plugin")

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True, capture_output=True, timeout=60)

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-qm", "released")
    git("branch", "release")
    (repo / "plugin" / "server.py").write_text("raise SystemExit('this is main')\n")
    git("commit", "-qam", "not released yet")
    data = _json(".claude-plugin/marketplace.json")
    data["plugins"][0]["source"]["url"] = f"file://{repo}"
    (market / ".claude-plugin").mkdir(parents=True)
    (market / ".claude-plugin" / "marketplace.json").write_text(json.dumps(data))

    r = _claude(home, "plugin", "install", "gestalt-memory", "--marketplace", market, "--config", f"notes_dir={notes}")
    assert r.returncode == 0, r.stdout + r.stderr
    saved = json.loads((home / ".claude" / "settings.json").read_text())["pluginConfigs"]["gestalt-memory@phbui"]["options"]
    assert saved == {"notes_dir": str(notes)}
    r = _claude(home, "mcp", "list")
    assert re.search(r"gestalt-memory:notes.*Connected", r.stdout), r.stdout + r.stderr
