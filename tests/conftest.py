"""Shared fixtures.

The real corpus (`knowledge/**`) is git-crypt encrypted, so CI can never read
it — the decryption key is deliberately not a repository secret. Everything
here therefore runs against synthetic fixtures, which also makes the tests
deterministic and independent of whatever happens to be in the knowledge base
on a given day.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
import types
import zlib
from collections import namedtuple
from pathlib import Path

import hashlib

import pytest

sys.path.append(str(Path(__file__).resolve().parent / "fleet_stubs"))  # helpers.py and settle.py, for every test file

# The suite's ranking and prefix expectations were written against the nomic pipeline (RRF at K=60, the bge reranker, the search_
# prefixes). The shipped default profile is stella-400m since 2026-10-11, so the session names nomic here, before any test module
# imports gestalt_embed_config, and every test about the shipped default deletes the variable itself (test_rank_default_profile,
# test_embed_profiles' fresh_config, test_harness_fidelity's _shipped_config, the public-docs and release-gate tests read results).
os.environ.setdefault("GESTALT_EMBED_PROFILE", "nomic")
# The old dashboard's self-heal loop outlived the app_module fixture's fake HOME. Its "index" repair then ran the real
# ~/.local/bin/fleet-sync index-fetch with this suite's nomic profile and rebuilt the hub's live gestalt.db as a 768-d
# index (2026-12-13). Tests never repair anything for real (the old dashboard and that test went at CUT-001, round 13).
os.environ.setdefault("FLEET_SELF_HEAL", "0")

REPO = Path(__file__).resolve().parent.parent

# "<gate>:<path of skip-owners.txt>" (tools/ci/skip_owners.py). Taken out of the environment, so a pytest that a test starts is not judged.
_SKIP_GATE, _, _SKIP_OWNERS = os.environ.pop("GESTALT_SKIP_OWNERS", "").partition(":")
if _SKIP_OWNERS:
    _SKIP_OWNERS = Path(_SKIP_OWNERS).resolve()

# CI-102 (round 14): no test replaces the pytest process. bin/fleet-agent re-execs itself under `uv run --with psutil` when
# psutil is missing, and a test that loaded it in-process under the brief's command (no psutil) turned pytest into the real
# fleet-agent: the run ended mid-file with no summary line. In the pytest process itself an exec now raises, so the test fails
# with its name. A forked child (another pid) still execs as before.
_PYTEST_PID = os.getpid()


def _guard_exec(name: str):
    real = getattr(os, name)

    def guarded(*args, **kwargs):
        if os.getpid() == _PYTEST_PID:
            raise RuntimeError("os.%s%r would replace the pytest process (tests/conftest.py CI-102): load the module so it "
                               "cannot exec, or skip without its dependency" % (name, tuple(str(a) for a in args[:2])))
        return real(*args, **kwargs)

    guarded.__wrapped__ = real
    return guarded


for _name in ("execv", "execve", "execvp", "execvpe", "execl", "execle", "execlp", "execlpe"):
    setattr(os, _name, _guard_exec(_name))

# The MCP server relays semantic searches to the fleet hub and keeps the embedding model off laptops
# (sample-mesh ^hub-semantic-relay, 2026-09-02). Tests are synthetic and hermetic: no hub, local legs on.
# Individual tests opt back in with monkeypatch when they exercise the relay or the leaf policy.
os.environ.setdefault("GESTALT_HUB_MCP_URL", "")
os.environ.setdefault("GESTALT_BENCH_ALLOW_CPU", "1")  # the fake encoders live on the CPU; beir_bench.refuse_cpu is tested on its own
os.environ.setdefault("GESTALT_LEAF_LOCAL_MODEL", "1")
# The reranker defaults to auto, which turns on at the hub with CUDA. Tests stub the model and must never load a real one.
os.environ.setdefault("GESTALT_RERANK", "off")
# The server appends a row per search to ~/.claude/gestalt/retrieval-hits.jsonl. Fixture slugs reached the live log that way
# (2026-11-09). A test that exercises the log sets its own tmp path with monkeypatch.setenv("GESTALT_HITS_LOG", ...).
os.environ.setdefault("GESTALT_HITS_LOG", "off")
# The hub sampler writes ~/.fleet/hub-health.d/gpu-hot while the 4090 runs hot, and gestalt_rank then moves the reranker to the CPU.
# Tests must not see the live flag, so the default points nowhere; a heat test sets its own path.
os.environ.setdefault("GESTALT_HEAT_FILE", "/nonexistent/gestalt-heat-flag")


def _load(name: str, relpath: str):
    """Import a hyphenated script (not importable via normal import syntax)."""
    spec = importlib.util.spec_from_file_location(name, REPO / relpath)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        pytest.skip(f"cannot load {relpath}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    except SystemExit as exc:
        # Scripts like render-doc.py sys.exit() at import when an optional package is
        # absent; that is an environment gap, not a failure of the code under test.
        sys.modules.pop(name, None)
        pytest.skip(f"{relpath} not importable here: {exc}")
    return mod


@pytest.fixture(autouse=True)
def _config_module_is_restored():
    """The shared config module is put back after each test: the same object under its name in sys.modules, with the attributes it
    had. Tests pop it and re-import it under another environment (test_precision_knobs) or reload it (test_embed_profiles), and
    whichever test imported it next cached that environment's profile for every later test (2026-10-12: the zoo parity and the
    builder meta tests saw a stella config beside a nomic builder, in the full suite only)."""
    name = "gestalt_embed_config"
    mod = sys.modules.get(name)
    state = dict(vars(mod)) if mod is not None else None
    yield
    if mod is None:
        sys.modules.pop(name, None)
    else:
        sys.modules[name] = mod
        if dict(vars(mod)) != state:
            mod.__dict__.clear()
            mod.__dict__.update(state)


# Git exports GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE into a hook's environment when a push starts from a linked worktree. A test
# that then runs `git -C <tmp repo> ...` writes into the real repository instead of its fixture (2026-11-22: a pre-push run from a
# side worktree set core.bare = true and user.email = t@example.com in the checkout's .git/config). Drop them before any test runs.
for _k in [k for k in os.environ if k.startswith("GIT_") and k not in ("GIT_EDITOR", "GIT_TERMINAL_PROMPT", "GIT_SSH_COMMAND", "GIT_ASKPASS")]:
    del os.environ[_k]


# --- Live-system sandbox (vet/FIXES-R6-AUDIT.md decision 7, crack I-M4) ----------------------------------------------------------
# Tests never reach live systems. On 2026-12-13 a dry test on Windows ran the old gpu-unclamp-restart.ps1 and WSL stopped, and
# fleet_lib.load_env() read the real ~/.fleet/fleet.env, which names the live broker and ntfy. So every test runs with:
#   - HOME, XDG_RUNTIME_DIR and TMUX_TMPDIR in a fresh temp dir per test, TMUX and the XDG config/data/state dirs unset;
#   - CLAUDECODE dropped, so a suite run by an agent behaves as one run by Phi at a terminal. fleet-seat-keys refuses
#     callers inside a Claude session (SECURITY S2), and since round 9 it finds the session in its process ancestry too
#     (r8 SONNET-BLIND 1), so a test that stands for Phi or a unit runs the helper detached (run_detached), and a test of
#     the refusal sets CLAUDECODE or runs under a fake Claude process;
#   - every FLEET_* variable dropped (except the test-control ones below), so FLEET_DIR follows the temp HOME,
#     FLEET_MQTT_URL=mqtt://127.0.0.1:9 (the discard port) and the ntfy URLs empty;
#   - shims first on PATH for ssh, scp, systemctl, sudo, docker, tailscale and the Windows tools, and win-hidden switched off. A shim logs its call to $TEST_SANDBOX_LOG and
#     exits 99. WIN_SYS32 and WIN_TAILSCALE_EXE, which the scripts read before an absolute /mnt/c path, point at /nonexistent.
#     So does FLEET_GPU_SMI, because a stalled GPU driver holds a real nvidia-smi past a test's timeout.
# The sandbox starts at import, so a module-level Path.home() during collection is sandboxed too. A test that must see the real
# machine opts out by name: @pytest.mark.live_systems(reason="...") or an entry in SANDBOX_OPT_OUT, and the reason is required.
# uv, npm and git keep working: UV_CACHE_DIR, UV_PYTHON_INSTALL_DIR and npm_config_cache point at the real caches (reads of a
# package cache, not of live state), and each temp HOME gets a .gitconfig holding only the real user.name, user.email and
# init.defaultBranch.
import atexit
import json
import shutil
import subprocess
import tempfile

SANDBOX_SHIMMED = ("ssh", "scp", "systemctl", "sudo", "loginctl", "docker", "tailscale", "tailscale.exe", "wsl.exe", "wslconfig.exe",
                   "nvidia-smi", "nvidia-smi.exe", "powershell.exe", "pwsh.exe", "pwsh", "schtasks.exe", "cmd.exe", "taskkill.exe", "reg.exe", "shutdown.exe")
# FLEET_* variables that only steer the test run (which binary or tree is under test, opt-in suites). They name no live endpoint.
_FLEET_PASSTHROUGH = ("FLEET_SELF_HEAL", "FLEET_STORE_BIN", "FLEET_STORE_DAEMON", "FLEET_CONTRACT", "FLEET_REVAMP_DIR", "FLEET_UI_TESTS")
_FLEET_PASSTHROUGH_PREFIX = ("FLEET_E2E_", "FLEET_TEST_")
# nodeid prefix -> reason. A test listed here runs with the real environment. Keep the list short and say why.
SANDBOX_OPT_OUT: dict[str, str] = {
    "tests/test_compose_parse.py::": "`docker compose config` only parses the compose file; it never talks to the daemon or a container",
}

# Under pytest-xdist the controller imports this file first and swaps in the sandbox, and every worker is spawned with that
# sandboxed environment. A worker that read os.environ here would take the sandbox for the real machine, so an opt-out test
# stayed sandboxed and REAL_HOME named a temp dir (test-speed PARALLEL.md, 2026-12-14). So the controller writes the real
# environment to a 0600 file just before it starts the workers (pytest_xdist_setupnodes below) and names it in
# GESTALT_TEST_REAL_ENV, with its own pid. A worker reads it only when it is an xdist worker whose parent is that controller,
# so a pytest started by a test never takes it for its own. A missing or unreadable file fails safe: the sandbox stays on.
_REAL_ENV_VAR = "GESTALT_TEST_REAL_ENV"


def _inherited_real_env():
    """The controller's real environment in an xdist worker, else None. The variable is dropped either way."""
    spec = os.environ.pop(_REAL_ENV_VAR, "")
    if not spec or not os.environ.get("PYTEST_XDIST_WORKER"):
        return None
    pid, _, path = spec.partition(":")
    if pid != str(os.getppid()):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            env = json.load(f)
    except (OSError, ValueError):
        return None
    return env if isinstance(env, dict) and all(isinstance(v, str) for v in env.values()) else None


SANDBOX_HOST_PATHS = ("NOTHINK_NVSMI", "GPU_TEMP_NVSMI", "HEAT_GUARD_NVSMI", "OLLAMA_WATCHDOG_SMI", "GPU_UNCLAMP_NVSMI", "GPU_UNCLAMP_NVSMI_WIN",
                      "HUB_HEALTH_WIN_DIR", "FLEET_WIN_TEMPS", "HUB_HEALTH_RESTART_LOG", "HUB_HEALTH_STREAM_LOG", "OLLAMA_WATCHDOG_GAMING",
                      "OLLAMA_WATCHDOG_HOLD", "WAVE_WATCH_HOLD", "BENCH_RESUME_WINLOG", "FG_LOG", "GPU_UNCLAMP_WIN_FLEET_DIR")
_REAL_ENV = _inherited_real_env() or dict(os.environ)
_REAL_HOME = _REAL_ENV.get("HOME") or os.path.expanduser("~")
REAL_HOME = _REAL_HOME  # the real home, for a test that reads a document outside the repo (never live state)
_SANDBOX_ROOT = tempfile.mkdtemp(prefix="gsbx-", dir="/tmp" if os.path.isdir("/tmp") else None)  # short: tmux sockets live here
atexit.register(shutil.rmtree, _SANDBOX_ROOT, True)
_SANDBOX_SHIMS = os.path.join(_SANDBOX_ROOT, "shims")
os.makedirs(_SANDBOX_SHIMS)
for _name in SANDBOX_SHIMMED:
    _p = os.path.join(_SANDBOX_SHIMS, _name)
    with open(_p, "w") as _f:
        _f.write('#!/bin/sh\n# tests/conftest.py live-system sandbox (I-M4): this tool never runs from a test.\n'
                 'printf "%s %s\\n" "$(basename "$0")" "$*" >> "${TEST_SANDBOX_LOG:-/dev/null}"\n'
                 'echo "test sandbox: $(basename "$0") is blocked in tests (tests/conftest.py, I-M4)" >&2\nexit 99\n')
    os.chmod(_p, 0o755)


def _real_git_identity() -> str:
    lines = []
    for sect, key in (("user", "name"), ("user", "email"), ("init", "defaultBranch")):
        try:
            v = subprocess.run(["git", "config", "--global", "--get", f"{sect}.{key}"], capture_output=True, text=True, timeout=10,
                               env={**_REAL_ENV, "GIT_CONFIG_NOSYSTEM": "1"}).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            v = ""
        if v:
            lines.append(f"[{sect}]\n\t{key} = {v}\n")
    return "".join(lines) or "[user]\n\tname = gestalt tests\n\temail = tests@example.invalid\n"


_GITCONFIG = _real_git_identity()


def _sandbox_env(base: dict, root: str) -> dict:
    """The sandboxed form of `base`: no FLEET_* endpoint, no TMUX, a temp HOME under `root`, the shims first on PATH."""
    env = {k: v for k, v in base.items()
           if not (k.startswith("FLEET_") and k not in _FLEET_PASSTHROUGH and not k.startswith(_FLEET_PASSTHROUGH_PREFIX)
                   and not k.endswith("_UNDER_TEST"))
           and k not in ("TMUX", "TMUX_PANE", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "CLAUDECODE")
           # Round 14 (r8-fix KEYS, SEC-011): every CLAUDE_CODE_* variable of the session that runs the tests stays out.
           # CLAUDE_CODE_MESSAGING_SOCKET names that seat's real inbox, and CLAUDE_CODE_SESSION_ID marks a run as inside
           # Claude for fleet_lib.in_claude_session and the keys helper. A test that needs one sets it itself.
           and not k.startswith("CLAUDE_CODE_")}
    if base.get("FLEET_MQTT_PUB") == "/bin/true":
        env["FLEET_MQTT_PUB"] = "/bin/true"
    real_cache = base.get("XDG_CACHE_HOME") or os.path.join(_REAL_HOME, ".cache")
    for var, path in (("UV_CACHE_DIR", os.path.join(real_cache, "uv")),
                      ("UV_PYTHON_INSTALL_DIR", os.path.join(_REAL_HOME, ".local", "share", "uv", "python")),
                      ("npm_config_cache", os.path.join(_REAL_HOME, ".npm"))):
        if var not in env and os.path.isdir(path):
            env[var] = path
    env.update(FLEET_MQTT_URL="mqtt://127.0.0.1:9", FLEET_NTFY_URL="", FLEET_NTFY_BACKUP_URL="", FLEET_NTFY_BACKUP_TOPIC="",
               FLEET_INDEPENDENT_NTFY_URL="", TEST_SANDBOX_SHIMS=_SANDBOX_SHIMS,
               # REL-006: a spooled event starts a detached fleet-spool-replay. A test that monkeypatches publish must never
               # have a real replay publish its spool in another process, so the kick is off unless a test turns it on.
               FLEET_SPOOL_REPLAY="off",
               # win-hidden runs its command directly (and so through the shims) instead of the Windows hidden-pipe.exe.
               WIN_HIDDEN_OFF="1", WIN_HIDDEN_PIPE="/nonexistent/hidden-pipe.exe",
               # Scripts reach schtasks, reg, sc, powershell and the Windows tailscale by absolute path, which a PATH shim
               # cannot catch. They read $WIN_SYS32 and $WIN_TAILSCALE_EXE first, so tests see a node without Windows.
               WIN_SYS32="/nonexistent/System32", WIN_TAILSCALE_EXE="/nonexistent/tailscale.exe",
               # Round 20 gates: the real GPU driver stalled for 4 to 21 s at a time and three tests timed out on it. The
               # GPU readers take $FLEET_GPU_SMI before any path, so tests see a node without a GPU.
               FLEET_GPU_SMI="/nonexistent/nvidia-smi",
               # Round 21: the other GPU readers and the readers of Windows files have a variable of their own. The guard
               # tests/test_r21_test_hygiene.py finds each one in the tools and fails when it is missing here.
               **{k: "/nonexistent/" + k.lower() for k in SANDBOX_HOST_PATHS},
               PATH=_SANDBOX_SHIMS + os.pathsep + base.get("PATH", os.defpath))
    env.update(_home_dirs(root))
    return env


def _home_dirs(root: str) -> dict:
    """Create a fresh HOME, runtime dir and tmux dir under `root` and return the variables that point at them."""
    home = os.path.join(root, "home")
    for d in ("home/.fleet", "home/.config", "home/.local/share", "home/.local/state", "run", "tmux"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    os.chmod(os.path.join(root, "run"), 0o700)
    with open(os.path.join(home, ".gitconfig"), "w") as f:
        f.write(_GITCONFIG)
    # FLEET_DIR and the XDG config, data and state dirs stay unset, so they follow HOME: a test that sets its own HOME gets its
    # own ~/.fleet, as the tools compute it. XDG_RUNTIME_DIR is set, because it is where the real inbox sockets live.
    return dict(HOME=home, XDG_RUNTIME_DIR=os.path.join(root, "run"), TMUX_TMPDIR=os.path.join(root, "tmux"),
                TEST_SANDBOX_LOG=os.path.join(root, "shim-calls.log"))


def _swap_env(new: dict) -> None:
    os.environ.clear()
    os.environ.update(new)


_swap_env(_sandbox_env(_REAL_ENV, os.path.join(_SANDBOX_ROOT, "session")))
_SESSION_ENV = dict(os.environ)
_sandbox_seq = 0


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_setupnodes(config, specs):
    """The xdist controller, just before it spawns the workers: hand them the real environment (see _inherited_real_env)."""
    path = os.path.join(_SANDBOX_ROOT, "real-env.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(_REAL_ENV, f)
    os.environ[_REAL_ENV_VAR] = f"{os.getpid()}:{path}"


# Packages the CI unit job installs (tests/requirements-ci.txt) and a plain python3 often lacks. A test that imports one inside its
# body, or through a helper, skips where the package is absent, as a file with a module-level importorskip does (READ-3 5).
# A gate that installs them all sets GESTALT_ALL_PACKAGES=1, and there a missing one is a failure: the unit job would have lost
# those tests and stayed green (round 22, TESTS 7).
_OPTIONAL_PACKAGES = ("fastapi", "starlette", "httpx", "uvicorn", "websockets", "paho")


def _skip_on_a_missing_package(outcome):
    exc = outcome.excinfo[1] if outcome.excinfo else None
    if os.environ.get("GESTALT_ALL_PACKAGES") == "1":
        return
    if isinstance(exc, ModuleNotFoundError) and str(exc.name).split(".")[0] in _OPTIONAL_PACKAGES:
        name = exc.name.split(".")[0]
        if importlib.util.find_spec(name) is None:  # an installed package that fails to import stays a failure
            outcome.force_exception(pytest.skip.Exception(f"could not import {name!r}: it is not installed"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    outcome = yield
    _skip_on_a_missing_package(outcome)
    _browser_test_outside_the_ui_job(item, outcome)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    _skip_on_a_missing_package((yield))


def _opt_out_reason(item):
    """The reason a test runs outside the sandbox, or None. A marker or SANDBOX_OPT_OUT entry without a reason is a usage error."""
    marks = list(item.iter_markers(name="live_systems"))
    if marks:
        reason = marks[0].kwargs.get("reason") or (marks[0].args[0] if marks[0].args else "")
        if not str(reason).strip():
            raise pytest.UsageError(f"{item.nodeid}: @pytest.mark.live_systems needs reason=... saying why it must see the real machine")
        return str(reason)
    for prefix, reason in SANDBOX_OPT_OUT.items():
        if item.nodeid.startswith(prefix):
            if not reason.strip():
                raise pytest.UsageError(f"SANDBOX_OPT_OUT[{prefix!r}] needs a reason")
            return reason
    return None


@pytest.fixture(autouse=True)
def _live_systems_sandboxed(request):
    """A fresh HOME per test (I-M4), and the environment as it was before the test afterwards, so nothing a test sets leaks on.

    A variable that a module or session fixture already pointed elsewhere (its own HOME or FLEET_DIR) keeps that value: only the
    ones still at the session sandbox's value move to this test's fresh dirs.
    """
    global _sandbox_seq
    before = dict(os.environ)
    if _opt_out_reason(request.node) is not None:
        _swap_env(_REAL_ENV)
        try:
            yield
        finally:
            _swap_env(before)
        return
    _sandbox_seq += 1
    root = os.path.join(_SANDBOX_ROOT, f"t{_sandbox_seq}")
    for k, v in _home_dirs(root).items():
        if os.environ.get(k) == _SESSION_ENV.get(k):
            os.environ[k] = v
    try:
        yield
    finally:
        _swap_env(before)
        shutil.rmtree(root, ignore_errors=True)


# --- Hook-patch markers ---------------------------------------------------------------------------------------------------------------
_HOOKS_DIR = REPO / "claude-tree" / "hooks"


def _hook_has(name: str, needle: str) -> bool:
    try:
        return needle in (_HOOKS_DIR / name).read_text(encoding="utf-8")
    except OSError:
        return False


# Main committed the round-7 to round-10 hooks at 9eb15e60, so their five flags (hook_patch, audit_patch, r8_patch, r9_patch,
# r10_patch) went in round 14 (R12F-010), with the markers. A hook patch that is still a file under vet/ is tested with
# @pytest.mark.pending_hook_patch("<hook file>", "<needle the patch adds>", "<patch>"): xfail(strict=True) while the hook
# lacks the needle, a plain test once it has it. A skipif there let an unpatched tree go green, and the runner counts a skip
# toward its floor. PENDING_PATCHES is the chain still under vet/, in apply order. IN_TREE_PATCHES is the chain the tree
# holds: the round-15 merge committed all eleven into claude-tree/hooks (decision 5, chain=in-tree), so a marker that names
# one is a plain test, and a revert of that hook fails plainly. A marker that names a patch in neither tuple fails the
# collection (vet r12 L12-2: the tuple was never read, so a renamed or retired patch went unnoticed).
PENDING_PATCHES: tuple = ()
IN_TREE_PATCHES = ("vet/r11-hook-patch.diff", "vet/r12-features-hook-patch.diff", "vet/r12-fixes-hook-patch.diff",
                   "vet/r13-hook-patch.diff", "vet/r13-cutover-hook-patch.diff", "vet/r14-fixes-hook-patch.diff",
                   "vet/r14-security-hook-patch.diff", "vet/r14-store-auth-hook-patch.diff", "vet/r14-merge-hook-patch.diff",
                   "vet/r15-close-hook-patch.diff", "vet/r15-security-hook-patch.diff")


def pytest_configure(config):
    config.addinivalue_line("markers", "pending_hook_patch(hook, needle, patch): tests a hook patch; xfail(strict=True) while a PENDING_PATCHES patch is missing, a plain test for an IN_TREE_PATCHES one")
    config.addinivalue_line("markers", "live_systems(reason): opt out of the live-system sandbox in tests/conftest.py; reason required")


@pytest.fixture(autouse=True)
def _gestalt_env_is_restored():
    """Every GESTALT_* variable is put back after each test. The code under test writes some without monkeypatch (beir_bench exports
    --embed-profile, --fusion and --alpha into os.environ, as it must when run as __main__), and a leaked profile made three later test
    files compare a stella config with a nomic one (2026-10-12, found when the default profile flipped)."""
    before = {k: v for k, v in os.environ.items() if k.startswith("GESTALT_")}
    yield
    for k in [k for k in os.environ if k.startswith("GESTALT_")]:
        if k not in before:
            del os.environ[k]
    os.environ.update(before)


@pytest.fixture(scope="session")
def indexer():
    """The index builder, imported without executing its CLI."""
    return _load("gestalt_index_builder", "tools/gestalt-index-builder.py")


@pytest.fixture
def write_entry(tmp_path, monkeypatch, indexer):
    """Write a synthetic knowledge entry and parse it through the real chunker."""

    def _write(body: str, slug: str = "fixture"):
        path = tmp_path / f"{slug}.md"
        path.write_text(body, encoding="utf-8")
        monkeypatch.setattr(indexer, "GESTALT_DIR", tmp_path, raising=False)
        return indexer.parse_entry(path)

    return _write


def pytest_collection_modifyitems(config, items):
    """Tag capability-gated tests with the `local` marker (registered in pytest.ini).

    These are tests that already carry a `skipif` decorator conditioned on local
    capability (corpus decrypted, a binary present, hostname, an opt-in env flag) —
    they self-skip in CI and exercise real behavior only where the capability exists.
    This only labels them for selection (`pytest -m local`); it does not change any
    skip condition. The tiers are described in pytest.ini.
    """
    for item in items:
        if any(marker.name == "skipif" for marker in item.own_markers):
            item.add_marker(pytest.mark.local)
        pend = item.get_closest_marker("pending_hook_patch")
        if pend is not None and pend.args[2] not in PENDING_PATCHES + IN_TREE_PATCHES:
            raise pytest.UsageError("%s: pending_hook_patch names %s, which is in neither PENDING_PATCHES nor IN_TREE_PATCHES of tests/conftest.py" % (item.nodeid, pend.args[2]))
        if pend is not None and pend.args[2] in PENDING_PATCHES and not _hook_has(pend.args[0], pend.args[1]):
            item.add_marker(pytest.mark.xfail(strict=True, reason="%s is not applied (%s lacks %r)" % (pend.args[2], pend.args[0], pend.args[1])))
        _opt_out_reason(item)  # a reasonless opt-out fails the collection, not the test


# Live-index guard (2026-09-06, Phi's item 4): the tier must never touch the checkout's own
# MANIFEST.md / GRAPH.md. Every rebuild in tests/ targets a tmp GESTALT_DIR or a clone (swept
# 2026-09-06: test_auto_promote, test_graph_dataflow, test_manifest_*, test_tools), so a change
# during a test is either a new test that forgot the override or another process (a hook, a
# session) rebuilding the live index while the tier ran. Either way, say which test saw it.
_LIVE_INDEX = [Path(__file__).resolve().parent.parent / n for n in ("MANIFEST.md", "GRAPH.md")]


def _live_index_sig() -> tuple:
    """A content hash per file, so a rewrite with identical bytes (the post-merge hook after a pull) is not a change."""
    return tuple(hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in _LIVE_INDEX)


@pytest.fixture(autouse=True)
def _live_index_untouched(request):
    before = _live_index_sig()
    yield
    after = _live_index_sig()
    assert after == before, (
        f"{request.node.nodeid}: the live MANIFEST.md/GRAPH.md changed during this test "
        f"({before} -> {after}); tests rebuild only under a tmp GESTALT_DIR, so either this test "
        f"is missing the override or another process rebuilt the live index while the tier ran"
    )


# --- shared stub encoders and a fake ir_datasets -------------------------------------------------
# Tests never load a real model. These stand in for SentenceTransformer. crc32 is unsalted, so vectors are the
# same in every process. The builtin hash() is salted per process and must not be used for this.

def _full_dim() -> int:
    tools = str(REPO / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import gestalt_embed_config

    return gestalt_embed_config.FULL_DIM


class HashEncoder:
    """Bag-of-words crc32 encoder. Shared words give near vectors. A bare string returns a 1D vector, a list a 2D stack.

    `dim` defaults to the embed config's FULL_DIM. `normalize` (default True, settable per subclass) makes rows unit length, and zero rows stay zero.
    `seen` collects every text encoded, in call order.
    """

    device = "cpu"
    max_seq_length = 512

    normalize = True

    def __init__(self, dim: int | None = None, *, normalize: bool | None = None):
        self.dim = _full_dim() if dim is None else dim
        if normalize is not None:
            self.normalize = normalize
        self.seen: list[str] = []

    def encode(self, texts, batch_size=64, convert_to_numpy=True, show_progress_bar=False, output_value=None, **_kw):
        import numpy as np

        if output_value not in (None, "sentence_embedding"):
            raise NotImplementedError("HashEncoder has no token-level output")
        one = isinstance(texts, str)
        items = [texts] if one else list(texts)
        self.seen.extend(items)
        out = np.zeros((len(items), self.dim), dtype="float32")
        for i, t in enumerate(items):
            for w in t.lower().split():
                out[i, zlib.crc32(w.encode()) % self.dim] += 1.0
        if self.normalize:
            norms = np.linalg.norm(out, axis=1, keepdims=True)
            out = np.divide(out, norms, out=out, where=norms > 0)
        return out[0] if one else out


class ConstEncoder:
    """Every text maps to the same unit vector 1/sqrt(dim). For tests that only care what was encoded, recorded in `seen`."""

    device = "cpu"
    max_seq_length = 512

    def __init__(self, dim: int = 768):
        self.dim = dim
        self.seen: list[str] = []

    def encode(self, inputs, **_kw):
        import numpy as np

        texts = [inputs] if isinstance(inputs, str) else list(inputs)
        self.seen.extend(texts)
        v = (np.ones((len(texts), self.dim)) / np.sqrt(self.dim)).astype(np.float32)
        return v[0] if isinstance(inputs, str) else v


class ConstSentenceTransformer:
    """Stands in for the SentenceTransformer class. Subclass it per test file so `dim` and `last` stay file-local.

    `last` is the most recent instance, and `name` and `kw` are the constructor arguments. Attribute access falls
    through to a ConstEncoder of width `dim`.
    """

    dim = 768
    last = None

    def __init__(self, name=None, **kw):
        self.name, self.kw = name, kw
        type(self).last = self
        self._m = ConstEncoder(type(self).dim)

    def __getattr__(self, attr):
        return getattr(self._m, attr)


@pytest.fixture
def hash_encoder():
    """Factory `hash_encoder(dim=None, *, normalize=None) -> HashEncoder`."""
    return HashEncoder


@pytest.fixture
def const_encoder():
    """Factory `const_encoder(dim=768) -> ConstEncoder`."""
    return ConstEncoder


FakeDoc = namedtuple("FakeDoc", "doc_id title text")
FakeQuery = namedtuple("FakeQuery", "query_id text")
FakeQrel = namedtuple("FakeQrel", "query_id doc_id relevance")


def make_fake_ir_datasets(docs, queries, qrels, loaded: list | None = None):
    """A module object shaped like `ir_datasets`: `load(name)` returns a dataset serving the given rows.

    Rows may be namedtuples or plain tuples of (doc_id, title, text), (query_id, text) and (query_id, doc_id, relevance).
    Each `load` appends the dataset name to `loaded` when given.
    """
    docs = [d if hasattr(d, "doc_id") else FakeDoc(*d) for d in docs]
    queries = [q if hasattr(q, "query_id") else FakeQuery(*q) for q in queries]
    qrels = [r if hasattr(r, "relevance") else FakeQrel(*r) for r in qrels]

    class Dataset:
        def __init__(self, name):
            if loaded is not None:
                loaded.append(name)

        def docs_iter(self):
            return iter(docs)

        def queries_iter(self):
            return iter(queries)

        def qrels_iter(self):
            return iter(qrels)

    mod = types.ModuleType("ir_datasets")
    mod.load = Dataset
    return mod


@pytest.fixture
def fake_ir_datasets():
    """Factory `fake_ir_datasets(docs, queries, qrels, loaded=None) -> module`. Install it with monkeypatch.setitem(sys.modules, "ir_datasets", mod)."""
    return make_fake_ir_datasets


# Decision 6 (round 14; AGU-018, INC-011, R12F-002): the UI browser tests run in ci.yaml's `ui` job, which sets FLEET_UI_TESTS=1.
# There a test that skips for want of node, a browser or playwright is a failure, so the job can never go green on skips.
# Everywhere else those skips stay skips. The rule reads the skip's reason and not the file's name: 53 browser tests sat in files
# with other names, and no gate said so (round 22, TESTS 2).
_UI_SKIP = re.compile(r"node|chromium|firefox|playwright", re.I)
_BROWSER_REASON = re.compile(r"chromium|firefox|playwright", re.I)
_BROWSER_FIXTURES = {"browser", "engines", "pw"}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if os.environ.get("FLEET_UI_TESTS") != "1" or not rep.skipped:
        return
    reason = rep.longrepr[2] if isinstance(rep.longrepr, tuple) and len(rep.longrepr) == 3 else str(rep.longrepr)
    if _UI_SKIP.search(reason):
        rep.outcome = "failed"
        rep.longrepr = "FLEET_UI_TESTS=1: a UI browser test may not skip here (%s)" % reason


def is_browser_test(item) -> bool:
    """A collected test that drives a real browser: it takes a browser fixture, or a skip mark names a browser."""
    return bool(_BROWSER_FIXTURES & set(getattr(item, "fixturenames", ()))) or any(
        _BROWSER_REASON.search(str(m.kwargs.get("reason", ""))) for m in item.iter_markers("skipif"))


def _tool(name):
    """A script of tools/ci as a module, or None in a tree without it (the public export)."""
    path = REPO / "tools" / "ci" / (name + ".py")
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("ci_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


UI_FILES = _tool("ui_test_files")
_UI_LIST = set(UI_FILES.ui_test_files()) if UI_FILES else set()


def _browser_test_outside_the_ui_job(item, outcome):
    """A browser test skips everywhere but in the ui job, so one in a file that the job does not run would run nowhere."""
    file = os.path.relpath(str(item.fspath), REPO)
    if _UI_LIST and file.startswith("tests/") and file not in _UI_LIST and is_browser_test(item):  # the public tree has no UI tests
        outcome.force_exception(pytest.fail.Exception("a browser test in no CI job: tools/ci/ui_test_files.py does not list " + file, pytrace=False))


# --- Every skip has an owner (2026-12-24) ----------------------------------------------------------------------------------------
_unowned: list[str] = []


def pytest_sessionfinish(session):
    """The controller sees every skip of the run, those of a whole module too. Runs before the terminal summary is written."""
    terminal = session.config.pluginmanager.get_plugin("terminalreporter")
    if not _SKIP_OWNERS or os.environ.get("PYTEST_XDIST_WORKER") or terminal is None:
        return
    skips = [(r.nodeid.split("::")[0], (r.longrepr[2] if isinstance(r.longrepr, tuple) else str(r.longrepr)).removeprefix("Skipped: "))
             for r in terminal.stats.get("skipped", [])]
    # The tool sits beside the list, in the private tree. The exported suite is judged from there.
    spec = importlib.util.spec_from_file_location("ci_skip_owners", _SKIP_OWNERS.parent.parent / "tools" / "ci" / "skip_owners.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    _unowned.extend(tool.unowned(_SKIP_GATE, skips, _SKIP_OWNERS.read_text(encoding="utf-8")))
    if _unowned and session.exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    if _unowned:
        terminalreporter.section("skips without an owner")
        for ln in _unowned:
            terminalreporter.write_line("SKIP WITHOUT OWNER " + ln)
        terminalreporter.write_line("Name the gate that runs each one in tests/skip-owners.txt, or run it here.")
