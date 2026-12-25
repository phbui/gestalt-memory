"""G6: the DELEGATION CHECK fires only on a prompt with 2+ asks or over 300 characters, and at most once per 10 prompts in a session."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PI = ROOT / "claude-tree" / "hooks" / "prompt-intelligence.py"
spec = importlib.util.spec_from_file_location("prompt_intelligence", PI)
pi = importlib.util.module_from_spec(spec)
sys.modules["prompt_intelligence"] = pi
spec.loader.exec_module(pi)

TWO_ASKS = "Fix the login bug. Then add a test for the retry path."
LONG = "Please look at this module " + "and tell me what it does " * 15


def test_single_short_ask_stays_quiet(tmp_path):
    assert pi.delegation_reminder("what does fleet-agent do?", "s1", str(tmp_path)) == ""


def test_two_asks_fire(tmp_path):
    assert "DELEGATION CHECK" in pi.delegation_reminder(TWO_ASKS, "s1", str(tmp_path))


def test_long_prompt_fires(tmp_path):
    assert len(LONG) > 300
    assert "DELEGATION CHECK" in pi.delegation_reminder(LONG, "s1", str(tmp_path))


def test_fires_at_most_once_per_ten_prompts(tmp_path):
    fired = [bool(pi.delegation_reminder(TWO_ASKS, "s2", str(tmp_path))) for _ in range(21)]
    assert [i for i, f in enumerate(fired) if f] == [0, 10, 20]


def test_sessions_count_separately(tmp_path):
    assert pi.delegation_reminder(TWO_ASKS, "a", str(tmp_path))
    assert pi.delegation_reminder(TWO_ASKS, "b", str(tmp_path))


def test_hook_with_an_empty_prompt_prints_nothing(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    p = subprocess.run([sys.executable, str(PI), "--gestalt-dir", str(tmp_path), "--state-dir", str(tmp_path / "st")],
                       input=json.dumps({"prompt": "", "session_id": "s9"}), capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0 and p.stdout.strip() == "", p.stdout
