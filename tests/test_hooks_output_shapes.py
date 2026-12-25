"""Output-shape guards for the Claude Code hooks, run against fixture stdin in a temporary HOME.

The shapes follow https://code.claude.com/docs/en/hooks: model-visible context is
`hookSpecificOutput.additionalContext` (with `hookEventName`), plain stdout on UserPromptSubmit,
SessionStart and PreCompact, and exit code 2 with a plain stderr message on SubagentStop.
A top-level `additionalContext` key is undocumented and was silently dropped (P0 probe, 2026-12).
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ROOT / "claude-tree" / "hooks"
SETTINGS = json.loads((ROOT / "claude-tree" / "settings.json").read_text())


@pytest.fixture
def env(tmp_path):
    (tmp_path / ".fleet").mkdir()
    (tmp_path / "gestalt").mkdir()
    (tmp_path / ".fleet" / "hub-health").write_text(f"{int(time.time())} 0 0\n")
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GESTALT_DIR": str(tmp_path / "gestalt"),
        "GESTALT_WORKSPACE": str(tmp_path),
        "GESTALT_STATE_DIR": str(tmp_path / "state"),
        "GESTALT_SESSIONS_DIR": str(tmp_path / "sessions"),
        "GESTALT_ONCE_DIR": str(tmp_path / "once"),
        "GESTALT_HUB_HEALTH_FILE": str(tmp_path / ".fleet" / "hub-health"),
        "FLEET_ENV": str(tmp_path / "none.env"),
    }


def run(script, payload, env, args=()):
    cmd = ["python3", str(script)] if str(script).endswith(".py") else ["bash", str(script)]
    return subprocess.run(cmd + list(args), input=json.dumps(payload), capture_output=True, text=True, env=env, cwd=env["HOME"], timeout=60)


def hso(p, event):
    out = json.loads(p.stdout)
    assert list(out) == ["hookSpecificOutput"], out
    assert out["hookSpecificOutput"]["hookEventName"] == event
    assert out["hookSpecificOutput"]["additionalContext"]
    return out["hookSpecificOutput"]["additionalContext"]


def test_prompt_intelligence_uses_hook_specific_output(env, tmp_path):
    prompt = "Fix the login bug. Then add a test for the retry path."
    p = run(HOOKS / "prompt-intelligence.py", {"prompt": prompt, "session_id": "s1"}, env,
            ["--gestalt-dir", env["GESTALT_DIR"], "--state-dir", env["GESTALT_STATE_DIR"]])
    assert p.returncode == 0, p.stderr
    assert "DELEGATION" in hso(p, "UserPromptSubmit").upper()


def test_post_compact_reinject_uses_session_start_shape(env):
    p = run(HOOKS / "post-compact-reinject.sh", {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}, env)
    assert p.returncode == 0, p.stderr
    assert "compaction" in hso(p, "SessionStart")


def sysmsg(p):
    """A Stop hook that only warns the user prints `systemMessage` and nothing that continues the turn (hooks reference, Stop decision control)."""
    out = json.loads(p.stdout)
    assert list(out) == ["systemMessage"], out
    return out["systemMessage"]


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_chat_style_warn_shows_the_user_a_message_once_per_session(env):
    reply = "First point; second point. " + "word " * 10
    payload = {"hook_event_name": "Stop", "session_id": "sA", "last_assistant_message": reply}
    first = run(HOOKS / "chat-style-warn.sh", payload, {**env, "CHAT_STYLE_DRY": "1"})
    assert "chat-replies" in sysmsg(first)
    second = run(HOOKS / "chat-style-warn.sh", payload, {**env, "CHAT_STYLE_DRY": "1"})
    assert second.stdout.strip() == ""
    other = run(HOOKS / "chat-style-warn.sh", {**payload, "session_id": "sB"}, {**env, "CHAT_STYLE_DRY": "1"})
    assert "chat-replies" in sysmsg(other)
    loop = run(HOOKS / "chat-style-warn.sh", {**payload, "session_id": "sC", "stop_hook_active": True}, {**env, "CHAT_STYLE_DRY": "1"})
    assert loop.stdout.strip() == ""


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_chat_style_warn_logs_the_hit_for_the_rate(env, tmp_path):
    payload = {"hook_event_name": "Stop", "session_id": "sL", "last_assistant_message": "One; two. " + "word " * 10}
    run(HOOKS / "chat-style-warn.sh", payload, env)
    rows = [json.loads(x) for x in (tmp_path / ".fleet" / "chat-style.log").read_text().splitlines()]
    assert rows and "semicolon in prose" in rows[-1]["hits"]


def test_diff_before_edit_warn_shows_the_user_a_message_once_per_file_and_logs(env, tmp_path):
    doc = "/home/user/artifacts/topic/draft.md"
    rows = [
        {"type": "user", "sessionId": "sD", "message": {"content": [{"type": "text", "text": "tighten the intro"}]}},
        {"type": "assistant", "sessionId": "sD", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": doc}}]}},
    ]
    tp = tmp_path / "t.jsonl"
    tp.write_text("\n".join(json.dumps(r) for r in rows))
    payload = {"hook_event_name": "Stop", "session_id": "sD", "transcript_path": str(tp)}
    first = run(HOOKS / "diff-before-edit-warn.sh", payload, env)
    assert doc in sysmsg(first)
    assert run(HOOKS / "diff-before-edit-warn.sh", payload, env).stdout.strip() == ""
    assert doc in (tmp_path / ".fleet" / "diff-warn.log").read_text()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_warning_stop_hooks_never_return_additional_context():
    for name in ("chat-style-warn.sh", "diff-before-edit-warn.sh"):
        assert "additionalContext" not in (HOOKS / name).read_text(), name


def test_post_compact_reinject_caps_the_letta_block_at_4000_characters(env, tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "letta-agent-id.txt").write_text("agent-1")
    (tmp_path / ".fleet" / "hub-health").write_text(f"{int(time.time())} 1 0\n")
    stub = tmp_path / "bin"
    stub.mkdir()
    body = json.dumps({"memory": {"blocks": [{"label": "pending_items", "value": "L" * 12000}]}})
    (stub / "curl").write_text("#!/bin/sh\ncat <<'EOF'\n" + body + "\nEOF\n")
    (stub / "curl").chmod(0o755)
    p = run(HOOKS / "post-compact-reinject.sh", {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}, {**env, "PATH": f"{stub}:{env['PATH']}"})
    assert p.returncode == 0, p.stderr
    text = hso(p, "SessionStart")
    assert 0 < text.count("L") <= 4000, text.count("L")


def test_builder_quality_gate_is_wired_to_subagentstop_with_exit_2_plain_stderr(env, tmp_path):
    groups = SETTINGS["hooks"]["SubagentStop"]
    wired = [g for g in groups if g.get("matcher") == "builder" and any("builder-quality-gate" in h["command"] for h in g["hooks"])]
    assert wired, "builder-quality-gate must be a SubagentStop hook with matcher builder"
    assert not any("builder-quality-gate" in h["command"] for g in SETTINGS["hooks"]["Stop"] for h in g["hooks"])
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env={**env, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"})
    g("init", "-q")
    (repo / "a.py").write_text("x = 1\n")
    g("add", "a.py")
    g("commit", "-qm", "init")
    (repo / "a.py").write_text("def f(:\n")  # modified file
    (repo / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ruff").write_text("#!/bin/sh\necho 'a.py:1: E999 SyntaxError'\nexit 1\n")
    (fake / "ruff").chmod(0o755)
    p = subprocess.run(["bash", str(HOOKS / "builder-quality-gate.sh")], input=json.dumps({"hook_event_name": "SubagentStop"}), capture_output=True, text=True, env={**env, "PATH": f"{fake}:{env['PATH']}"}, cwd=str(repo), timeout=60)
    assert p.returncode == 2
    assert not p.stderr.lstrip().startswith("{"), "stderr must be plain text, not JSON"
    assert "Quality gate failed" in p.stderr
    assert p.stdout.strip() == ""


def test_precompact_entry_prints_plain_text_not_json():
    cmds = [h["command"] for g in SETTINGS["hooks"]["PreCompact"] for h in g["hooks"]]
    assert cmds
    out = subprocess.run(["bash", "-c", cmds[0]], capture_output=True, text=True).stdout
    assert out.strip() and not out.lstrip().startswith("{")


def test_session_start_injection_is_capped_and_drops_session_summaries(env, tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    for i in range(3):
        (sessions / f"s{i}.md").write_text("# s\n" + "\n".join(f"decided item {i}-{j} " + "x" * 200 for j in range(8)))
    (tmp_path / ".fleet" / "briefing-latest.json").write_text(json.dumps({"ts": int(time.time()), "mode": "m", "date": "d", "text": "b" * 3900}))
    p = run(HOOKS / "gestalt-session-start.sh", {"hook_event_name": "SessionStart", "source": "startup", "session_id": "s1"}, env)
    assert p.returncode == 0, p.stderr
    m = re.search(r"<gestalt-memory>.*?</gestalt-memory>", p.stdout, re.S)
    assert m, p.stdout[:300]
    assert len(m.group(0)) <= 4100, len(m.group(0))
    assert "Recent Sessions" not in m.group(0)


def test_session_start_keeps_session_summaries_when_they_fit(env, tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "s0.md").write_text("# s\ndecided to keep it short\n")
    p = run(HOOKS / "gestalt-session-start.sh", {"hook_event_name": "SessionStart", "source": "startup", "session_id": "s1"}, env)
    assert "Recent Sessions" in p.stdout
