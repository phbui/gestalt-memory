"""skill-usage-log.sh writes one JSONL line per Skill tool call and per typed slash command, never prompt text."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "claude-tree" / "hooks" / "skill-usage-log.sh"
SETTINGS = json.loads((ROOT / "claude-tree" / "settings.json").read_text())


def fire(payload, d):
    env = {"PATH": os.environ["PATH"], "HOME": str(d), "FLEET_USAGE_DIR": str(d / "usage")}
    p = subprocess.run(["bash", str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert p.returncode == 0 and p.stdout == ""
    f = d / "usage" / "skills.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def test_skill_tool_call_logged(tmp_path):
    rows = fire({"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "investigate", "args": "secret topic"}, "session_id": "s1"}, tmp_path)
    assert len(rows) == 1 and rows[0]["kind"] == "skill_tool" and rows[0]["skill"] == "investigate" and rows[0]["session"] == "s1"
    assert "secret" not in json.dumps(rows)


def test_slash_command_logged_without_arguments(tmp_path):
    rows = fire({"hook_event_name": "UserPromptSubmit", "prompt": "/research private question here", "session_id": "s2"}, tmp_path)
    assert len(rows) == 1 and rows[0]["kind"] == "slash" and rows[0]["skill"] == "research"
    assert "private" not in json.dumps(rows)


def test_plain_prompt_and_other_tools_not_logged(tmp_path):
    assert fire({"hook_event_name": "UserPromptSubmit", "prompt": "is hub up?", "session_id": "s"}, tmp_path) == []
    assert fire({"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}, tmp_path) == []


def test_wired_in_settings():
    post = [g for g in SETTINGS["hooks"]["PostToolUse"] if g.get("matcher") == "Skill"]
    assert post and "skill-usage-log" in post[0]["hooks"][0]["command"]
    ups = [h["command"] for g in SETTINGS["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
    assert any("skill-usage-log" in c for c in ups)
