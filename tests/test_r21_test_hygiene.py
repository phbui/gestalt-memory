"""Round 21: guards on the tests themselves, for the four classes that made the gates flaky in the week of 2026-12-22.

1. A length of time as proof: a test sleeps, then asserts. tests/fleet_stubs/settle.py holds the waits to use instead.
2. One sqlite connection used by two threads: the monitor harness checks that (tests/monitor_fixtures/harness.py).
3. The real GPU driver or Windows: tests/conftest.py points every tool at a path that does not exist.
4. A clock that counts whole seconds: a test that needs two values must set the clock, never wait for it to turn.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest
import yaml
from helpers import FakeInbox
from settle import run_settled, until

REPO = Path(__file__).resolve().parents[1]
TESTS = REPO / "tests"

# A sleep outside a loop that is right as it stands, by file and function. The time is the subject of the test, or the sleep is
# a lower bound that only makes the test slower on a loaded host. A new one needs its reason here.
STUB = "a stub that is slow on purpose; the test looks at what the caller did meanwhile"
SLEEPS_ALLOWED: dict[tuple[str, str], str] = {
    ("fleet_stubs/fake_claude.py", "main"): STUB,
    ("test_gpu_duty.py", "predict"): STUB,
    ("test_ollama_nothink_proxy.py", "do_POST"): STUB,
    ("test_zoo.py", "encode"): STUB,
    ("test_gpu_lease.py", "test_yield_waits_the_whole_max_wait_from_mid_second"): "it moves the start to the middle of a clock second, and asserts a lower bound",
    ("test_ollama_nothink_proxy.py", "_card"): "a lower bound: the proxy's cached reading is older than its 20 ms life",
    ("test_ollama_nothink_proxy.py", "test_a_cooling_or_hot_die_keeps_the_hold_past_the_plateau_time"): "a lower bound: the plateau window has passed",
    ("test_hooks_dup_collapse_e2e.py", "type"): "types into a real Claude, only with FLEET_E2E_CLAUDE=1",
    ("test_hooks_dup_collapse_e2e.py", "test_the_in_app_resume_picker_collapses"): "waits for a real Claude's redraw, only with FLEET_E2E_CLAUDE=1",
}


def _bare_sleeps(source: str) -> list[tuple[str, int]]:
    """(function, line) of each time.sleep or Playwright wait_for_timeout call outside a loop and outside a stub that a test hands to the code under test."""
    if "sleep" not in source and "wait_for_timeout" not in source:
        return []  # no such call, so no need to parse
    tree, parent, out = ast.parse(source), {}, []
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parent[c] = n
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and n.args and (ast.unparse(n.func) in ("time.sleep", "sleep")
                                                        or ast.unparse(n.func).endswith(".wait_for_timeout"))):
            continue
        p, inner = n, None
        while p in parent:
            p = parent[p]
            if isinstance(p, (ast.While, ast.For, ast.Lambda)):
                break
            if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
                inner = p.name
                break
        if inner:
            out.append((inner, n.lineno))
    return out


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_no_test_uses_a_length_of_time_as_proof():
    bad, seen = [], set()
    for p in sorted(TESTS.rglob("*.py")):
        rel = p.relative_to(TESTS).as_posix()
        if rel in ("fleet_stubs/settle.py", Path(__file__).name):
            continue
        for fn, line in _bare_sleeps(p.read_text(encoding="utf-8")):
            seen.add((rel, fn))
            if (rel, fn) not in SLEEPS_ALLOWED:
                bad.append(f"tests/{rel}:{line} {fn}")
    assert not bad, "a fixed sleep; wait for the effect with tests/fleet_stubs/settle.py, or give the reason in SLEEPS_ALLOWED:\n" + "\n".join(bad)
    if (REPO / "tools" / "publish-public.py").exists():  # the public tree holds fewer test files
        assert not set(SLEEPS_ALLOWED) - seen, "stale rows in SLEEPS_ALLOWED: %s" % sorted(set(SLEEPS_ALLOWED) - seen)


def test_the_guard_sees_a_bare_sleep_and_passes_a_poll():
    assert _bare_sleeps("import time\ndef test_a():\n    go()\n    time.sleep(1)\n    assert x\n") == [("test_a", 4)]
    assert _bare_sleeps("def test_a(page):\n    page.wait_for_timeout(500)\n    assert x\n") == [("test_a", 2)]
    assert _bare_sleeps("import time\ndef test_a():\n    while not x():\n        time.sleep(0.1)\n") == []


def test_no_test_asserts_that_the_host_was_fast():
    """An upper bound of a few seconds on elapsed time fails on a loaded host. Let the slow stub hold until the test releases
    it, so that an answer at all is the proof, or bound the time by the stub's own length."""
    fast = re.compile(r"assert .*(?:time\(\) - \w+|monotonic\(\) - \w+|\belapsed|\btook|\bdt|\bwaited|\bspent|\bfloat\(out\[\d\]\)) *<=? *(\d+(?:\.\d+)?)\b")
    bad = [f"tests/{p.relative_to(TESTS)}:{i}: {ln.strip()[:100]}" for p in sorted(TESTS.rglob("*.py")) if p.name != Path(__file__).name
           for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if (m := fast.search(ln)) and float(m.group(1)) < 30]
    assert not bad, "\n".join(bad)
    # The forms that round 22 found outside the guard (TESTS 5).
    for ln in ("    assert 0.6 <= waited < 5, 'x'", "    assert 2 <= waited < 29, waited", "    assert float(out[1]) < 0.5, 'x'", "    assert took <= 10"):
        assert float(fast.search(ln).group(1)) < 30, ln


GUESSED_INBOX_WAIT = re.compile(r"\.texts\((?:\w+ *= *)?[\d.]")


def test_no_test_gives_the_fake_inbox_a_length_of_time():
    """FakeInbox.texts() returns once the inbox has read all that was sent. A wait of 0.2 s could miss a late message, and one of
    60 s cost eleven tests a minute each (2026-12-24)."""
    bad = [f"tests/{p.relative_to(TESTS)}:{i}: {ln.strip()[:100]}" for p in sorted(TESTS.rglob("*.py")) if p.name != Path(__file__).name
           for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if GUESSED_INBOX_WAIT.search(ln)]
    assert not bad, "call texts() with no wait:\n" + "\n".join(bad)
    assert GUESSED_INBOX_WAIT.search("assert box.texts(0.5) == []") and GUESSED_INBOX_WAIT.search("box.texts(timeout=3)")
    assert not GUESSED_INBOX_WAIT.search("assert box.texts() == []")


def test_final_texts_waits_for_a_detached_sender(tmp_path):
    """run() returns while a detached child may still send. A test of a refusal must see that message (review of 2026-12-24)."""
    env = {**os.environ, "FLEET_INBOX_DIRS": str(tmp_path / "in")}
    inbox = FakeInbox(env, 7)
    late = ("import json, socket, time; time.sleep(1); s = socket.socket(socket.AF_UNIX); s.connect(%r); "
            "s.sendall(json.dumps({'message': {'content': 'late'}}).encode() + b'\\n')" % inbox.path)
    try:
        subprocess.run([sys.executable, "-c", "import subprocess, sys; subprocess.Popen([sys.executable, '-c', %r], start_new_session=True)" % late], env=env, check=True)
        assert inbox.final_texts() == ["late"]
    finally:
        inbox.close()


def test_no_page_wait_gives_up_before_the_default_limit():
    """A wait of a few seconds for a page fails on a loaded host. Playwright's own limit is 30 s, and it only bounds a hang."""
    short = re.compile(r"(?:wait_for\w*|expect_\w+)\(.*\btimeout=(\d+)\)")
    bad = [f"tests/{p.relative_to(TESTS)}:{i}: {ln.strip()[:100]}" for p in sorted(TESTS.rglob("*.py")) if p.name != Path(__file__).name
           for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if (m := short.search(ln)) and 1000 <= int(m.group(1)) < 30000]
    assert not bad, "\n".join(bad)


# What the page draws and takes away by itself: a send's first words, a pulse on a link, the dot of a message, the connection banner.
PASSING = r"DISPATCHED|DELIVERED|CONNECTING|\.tp\b|\.dot\b"


def _passing_waits(text: str) -> list[int]:
    return [i for i, ln in enumerate(text.splitlines(), 1) if re.search(r"\bwait_for\w*\(|\bui_until\(", ln) and re.search(PASSING, ln)]


def _early_frames(text: str) -> list[str]:
    """Test functions that send the page a frame, or swap its store, with no ui_live before it. A frame changes nothing on the server, so
    a page whose stream is not open yet never gets it."""
    out = []
    for fn in [n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]:
        src = ast.get_source_segment(text, fn)
        m = re.search(r"\b_emit\(|/__swap", src)
        if m and "ui_live(page)" not in src[:m.start()]:
            out.append(fn.name)
    return out


def test_no_page_test_waits_for_what_can_pass_or_sends_a_frame_too_early():
    """2026-12-23: a swap before the page's first snapshot is no swap to it, and the Logs test then waited for a reload that never came.
    A word or a pulse that the page takes away by itself can be gone before a slow test looks. settle.ui_watch notes it, and stays."""
    files = [p for p in sorted(TESTS.glob("test_*.py")) if p.name != Path(__file__).name and re.search(r"\bui_|\b_emit\(|wait_for_selector", p.read_text(encoding="utf-8"))]
    waits = [f"tests/{p.name}:{i}" for p in files for i in _passing_waits(p.read_text(encoding="utf-8"))]
    early = [f"tests/{p.name}::{n}" for p in files for n in _early_frames(p.read_text(encoding="utf-8"))]
    assert not waits, "wait with settle.ui_watch and ui_saw: %s" % waits
    assert not early, "call settle.ui_live(page) first: %s" % early


def test_the_guard_tells_a_passing_state_from_one_that_stays():
    assert _passing_waits('page.wait_for_selector(".topolayer .tp.msg")\npage.wait_for_selector(".topolayer .tnode")\nui_saw(page, ".dot")\n') == [1]
    assert _passing_waits("page.wait_for_function(\"n.includes('DISPATCHED')\")\npage.wait_for_function(\"n.includes('VERIFIED')\")\n") == [1]
    assert _early_frames("def test_a(page):\n    _emit(url, 'node', {})\n\ndef test_b(page):\n    ui_live(page)\n    _emit(url, 'node', {})\n") == ["test_a"]


def test_no_test_patches_the_shared_clock_under_a_live_server():
    """`setattr(<module>.time, "time", ...)` changes the clock of every thread. The monitor's modules run beside a server's threads,
    so their tests use settle.own_clock."""
    bad = [f"tests/{p.name}:{i}" for p in sorted(TESTS.glob("*.py")) for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"setattr\((?:auth|signin|confirm|terminal|sessions)\.time, \"time\"", ln)]
    assert not bad, bad


def test_no_test_writes_a_probe_file_into_the_checkout():
    """A read-only checkout fails such a test, and a crash leaves the file behind for the next one."""
    bad = [f"tests/{p.name}:{i}: {ln.strip()[:100]}" for p in sorted(TESTS.glob("*.py")) if p.name != Path(__file__).name
           for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"\b(?:REPO|ROOT|TESTS|FLEET|HERE)\b[^#\n]*probe\w*\.(?:md|py|txt|sh)\"", ln)]
    assert not bad, "\n".join(bad)


def test_a_missing_optional_package_skips_and_a_missing_module_of_ours_fails(monkeypatch):
    import conftest
    monkeypatch.delenv("GESTALT_ALL_PACKAGES", raising=False)  # the unit job sets it
    for name, forced in (("fastapi_not_here", False), ("fastapi", True)):
        got = []
        exc = ModuleNotFoundError("x", name=name)
        conftest_find, conftest.importlib.util.find_spec = conftest.importlib.util.find_spec, lambda n: None
        try:
            conftest._skip_on_a_missing_package(types.SimpleNamespace(excinfo=(type(exc), exc, None), force_exception=got.append))
        finally:
            conftest.importlib.util.find_spec = conftest_find
        assert bool(got) is forced, name


HOST_PATH = r"/(?:mnt/c|usr/lib/wsl)/"


def _host_path_variables(text: str) -> set[str]:
    """The variables a tool reads before it falls back to a path of the GPU driver or of Windows."""
    names = set(re.findall(r"\$\{(\w+)(?::?-)\"?" + HOST_PATH, text))
    names |= set(re.findall(r"environ\.get\(\"(\w+)\"[^\n]*?" + HOST_PATH, text))
    return names | set(re.findall(r"environ\.get\(\"(\w+)\"\)? or next\(\s*\([^\n]*" + HOST_PATH, text))


def test_every_gpu_and_windows_path_of_the_tools_is_out_of_a_tests_reach():
    fleet = REPO / "tools" / "fleet"
    if not fleet.is_dir():
        pytest.skip("tools/fleet is not part of this tree")
    found = {}
    files = subprocess.run(["git", "ls-files", "-z", "--", "tools", "claude-tree/hooks"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    for rel in filter(None, files.split("\0")):
        p = REPO / rel
        if p.is_file() and "/static/" not in rel and not rel.endswith((".md", ".ps1", ".cs")):
            for name in _host_path_variables(p.read_text(encoding="utf-8", errors="replace")):
                found.setdefault(name, rel)
    assert {"NOTHINK_NVSMI", "GPU_UNCLAMP_NVSMI", "WIN_SYS32", "HUB_HEALTH_WIN_DIR"} <= set(found), sorted(found)
    real = {k: v for k, v in found.items() if not os.environ.get(k, "").startswith("/nonexistent")}
    assert not real, "add these to the sandbox in tests/conftest.py (SANDBOX_HOST_PATHS): %s" % real


def test_nvidia_smi_on_path_is_the_sandbox_shim():
    r = subprocess.run(["nvidia-smi"], capture_output=True, text=True)
    assert r.returncode == 99 and "test sandbox" in r.stderr, (r.returncode, r.stderr)


def test_run_settled_waits_for_the_background_shell(tmp_path):
    late = tmp_path / "late"
    r = run_settled(["bash", "-c", '(sleep 1; echo x > "$0") >/dev/null 2>&1 &', late], capture_output=True, text=True)
    assert r.returncode == 0 and late.exists()


def test_until_names_what_never_came():
    with pytest.raises(AssertionError, match="the bus did not hold within 0.1 s"):
        until(lambda: False, "the bus", limit=0.1)


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_gate_with_every_package_fails_on_a_missing_one(monkeypatch):
    """Round 22, TESTS 7: with fastapi gone from requirements-ci.txt the unit job would lose those tests and stay green."""
    import conftest
    got, exc = [], ModuleNotFoundError("No module named 'paho'", name="paho")
    out = types.SimpleNamespace(excinfo=(type(exc), exc, None), force_exception=got.append)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.setenv("GESTALT_ALL_PACKAGES", "1")
    conftest._skip_on_a_missing_package(out)
    assert not got
    monkeypatch.delenv("GESTALT_ALL_PACKAGES")
    conftest._skip_on_a_missing_package(out)
    assert len(got) == 1
    ci, runner = REPO / ".github" / "workflows" / "ci.yaml", REPO / "tools" / "ci" / "suite-parallel.sh"
    if not (REPO / "tools" / "publish-public.py").exists():
        return  # the public tree has another workflow
    steps = {j: s for j, spec in yaml.safe_load(ci.read_text())["jobs"].items() for s in spec["steps"] if "-m pytest" in s.get("run", "")}
    assert all(steps[j]["env"]["GESTALT_ALL_PACKAGES"] == "1" for j in ("unit-1", "unit-2", "ui")) and "GESTALT_ALL_PACKAGES=1" in runner.read_text()
    need = {"fastapi", "httpx", "uvicorn", "websockets", "paho-mqtt"}  # starlette comes with fastapi
    listed = {re.split(r"[>=<\[]", ln)[0].strip() for ln in (TESTS / "requirements-ci.txt").read_text().splitlines()}
    assert need <= listed and need <= set(re.search(r"^PKGS=\((.*)\)$", runner.read_text(), re.M)[1].split())


def test_a_child_whose_environment_is_read_is_waited_for():
    """A stand-in process with an environment of its own is there to be read through /proc, which is empty for a moment after Popen."""
    bad = [f"tests/{p.name}:{i}" for p in sorted(TESTS.glob("test_*.py")) if p.name != Path(__file__).name for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"Popen\(\[\"sleep\"[^\n]*\benv=", ln) and "started(" not in ln]
    assert not bad, "wrap it in settle.started: %s" % bad


def test_a_lock_holder_is_one_process():
    """`flock <file> sleep 300` forks. Killing it leaves the sleep, which the round runner counts as a survivor when the run ends
    within the 300 s, so the run was red or green by its length (2026-12-23)."""
    bad = [f"tests/{p.name}:{i}" for p in sorted(TESTS.glob("test_*.py")) if p.name != Path(__file__).name for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if 'Popen(["flock"' in ln and '"--no-fork"' not in ln]
    assert not bad, bad
