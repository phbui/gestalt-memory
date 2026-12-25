"""Round-10 lane INSTALL hook guards (vet/r10-fix/INSTALL.md; the hooks are committed on main since 9eb15e60).

- dataflow 4: fleet-publish.sh's waiting and done pushes go through fleet_alert, so they fall back to the backup ntfy.
- BRIEF-TESTSPEED: statusline.sh caches per user (XDG_RUNTIME_DIR), so a test never touches a live session's cache.
- sessions 6: a row waiting on a permission goes back to working at the PostToolUse that follows the grant.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "fleet_stubs"))
from settle import run_settled  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HOOKS = REPO / "claude-tree" / "hooks"
PUBLISH = HOOKS / "fleet-publish.sh"
SID = "abcdef01-2222-3333-4444-555555555555"



def _home(tmp_path: Path, env_lines: str) -> Path:
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".fleet").mkdir()
    # curl answers 500 for the hub ntfy and 200 for any other URL, and logs its argv. It prints the code only for -w.
    (home / ".local" / "bin" / "curl").write_text(
        '#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" >> "$HOME/.fleet/curl.log"\n'
        'case "$*" in *-w*) case "${@: -1}" in *hub.test*) printf 500 ;; *) printf 200 ;; esac ;; esac\n')
    (home / ".local" / "bin" / "fleet-mqtt-pub").write_text('#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" >> "$HOME/.fleet/pub.log"\n')
    for f in ("curl", "fleet-mqtt-pub"):
        (home / ".local" / "bin" / f).chmod(0o755)
    (home / ".fleet" / "fleet.env").write_text(env_lines)
    return home


def _fire(home: Path, event: dict) -> None:
    env = dict(os.environ, HOME=str(home), PATH=f"{home}/.local/bin:{os.environ['PATH']}", TMUX_PANE="")
    # Round 12: with vet/r12-fixes-hook-patch.diff a caller value wins over fleet.env, even an empty one, so the sandbox's
    # blank channel values go too and the fake node's fleet.env names its channels.
    for k in ("FLEET_MQTT_PUB", "FLEET_DIR", "FLEET_LIB_DIR", "FLEET_MAIL_TO", "FLEET_NTFY_URL", "FLEET_NTFY_TOPIC",
              "FLEET_NTFY_BACKUP_URL", "FLEET_NTFY_BACKUP_TOPIC"):
        env.pop(k, None)
    env["FLEET_ALERT_LOG"] = str(home / ".fleet" / "alert.log")  # fleet_alert logs nothing under pytest without it
    run_settled(["bash", PUBLISH], input=json.dumps({"session_id": SID, **event}), text=True, env=env, check=True, timeout=20)


def _lines(p: Path) -> list[str]:
    """The log's lines. _fire returns once the hook's background processes have ended, so the log is final."""
    return p.read_text().splitlines() if p.exists() else []


def _record(home: Path) -> dict:
    return json.loads((home / ".fleet" / "claude" / (SID + ".json")).read_text())


# ---------- dataflow 4: the push goes through fleet_alert ----------
@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_waiting_push_falls_back_to_the_backup_ntfy_and_never_mails(tmp_path):
    home = _home(tmp_path, "FLEET_NTFY_URL=http://hub.test\nFLEET_NTFY_TOPIC=t\n"
                           "FLEET_NTFY_BACKUP_URL=http://backup.test\nFLEET_NTFY_BACKUP_TOPIC=b\nFLEET_MAIL_TO=phi@example.invalid\n")
    _fire(home, {"hook_event_name": "SessionStart", "cwd": "/x"})
    _fire(home, {"hook_event_name": "Notification", "notification_type": "permission_prompt"})
    calls = _lines(home / ".fleet" / "curl.log")
    urls = [c.rsplit(" ", 1)[1] for c in calls]
    assert urls == ["http://hub.test/t", "http://backup.test/b"], calls
    assert all("Priority: high" in c and "--data-raw waiting_permission" in c for c in calls), calls
    log = _lines(home / ".fleet" / "alert.log")
    assert any("backup http=200" in line for line in log), log
    assert not any(re.search(r"\bmail\b", line) for line in log), "a per-session push never falls back to mail"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_no_ntfy_channel_means_no_push(tmp_path):
    home = _home(tmp_path, "FLEET_HOST=laptop\n")
    _fire(home, {"hook_event_name": "SessionStart", "cwd": "/x"})
    _fire(home, {"hook_event_name": "Notification", "notification_type": "permission_prompt"})
    assert _lines(home / ".fleet" / "curl.log") == []
    assert not (home / ".fleet" / "alert.log").exists()


# ---------- sessions 6: waiting clears after a granted permission ----------
def _waiting(tmp_path) -> Path:
    home = _home(tmp_path, "FLEET_HOST=laptop\n")
    _fire(home, {"hook_event_name": "SessionStart", "cwd": "/x"})
    _fire(home, {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
    _fire(home, {"hook_event_name": "Notification", "notification_type": "permission_prompt"})
    assert _record(home)["fleet_state"] == "waiting"
    return home


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@pytest.mark.parametrize("ev", ["PostToolUse", "PostToolUseFailure"])
def test_the_tool_call_after_a_granted_permission_clears_waiting(tmp_path, ev):
    home = _waiting(tmp_path)
    _fire(home, {"hook_event_name": ev, "tool_name": "Bash", "tool_use_id": "t1"})
    rec = _record(home)
    assert rec["fleet_state"] == "working" and rec["state"] == "busy" and rec["notification"] is None, rec


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_subagent_tool_call_does_not_clear_the_main_sessions_wait(tmp_path):
    home = _waiting(tmp_path)
    _fire(home, {"hook_event_name": "PostToolUse", "tool_name": "Read", "agent_id": "a1"})
    assert _record(home)["fleet_state"] == "waiting"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_tool_call_outside_a_permission_wait_takes_the_fast_path(tmp_path):
    home = _home(tmp_path, "FLEET_HOST=laptop\n")
    _fire(home, {"hook_event_name": "SessionStart", "cwd": "/x"})
    _fire(home, {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
    before = _lines(home / ".fleet" / "pub.log")
    rec = (home / ".fleet" / "claude" / (SID + ".json")).read_bytes()
    _fire(home, {"hook_event_name": "PostToolUse", "tool_name": "Bash"})
    assert (home / ".fleet" / "claude" / (SID + ".json")).read_bytes() == rec, "the record is not rewritten"
    assert _lines(home / ".fleet" / "pub.log") == before, "nothing is published"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_settings_run_fleet_publish_on_post_tool_use_and_its_failure():
    hooks = json.loads((REPO / "claude-tree" / "settings.json").read_text())["hooks"]
    for ev in ("PostToolUse", "PostToolUseFailure"):
        cmds = [h["command"] for g in hooks.get(ev, []) if not g.get("matcher") for h in g["hooks"]]
        assert any(c.endswith("/.claude/hooks/fleet-publish.sh") for c in cmds), (ev, cmds)


# ---------- BRIEF-TESTSPEED: the status line cache is per user ----------
def test_statusline_cache_is_per_user_and_under_the_runtime_dir(tmp_path):
    src = (HOOKS / "statusline.sh").read_text()
    assert ":-/tmp/.gestalt-statusline-cache}" not in src, "the cache default is the shared /tmp path"
    run = tmp_path / "run"
    run.mkdir()
    env = dict(os.environ, XDG_RUNTIME_DIR=str(run), GESTALT_DIR=str(REPO), GESTALT_STATE_DIR=str(tmp_path / "state"),
               GESTALT_WORKSPACE=str(tmp_path), GESTALT_HUB_HEALTH_FILE=str(tmp_path / "hh"),
               LETTA_URL="http://127.0.0.1:9/v1", GRAPHITI_URL="http://127.0.0.1:9")
    env.pop("GESTALT_STATUSLINE_CACHE", None)
    (tmp_path / "hh").write_text(f"{int(time.time())} 0 0\n")
    r = subprocess.run(["bash", str(HOOKS / "statusline.sh")], input='{"model": {"display_name": "Sonnet"}, "context_window": {"remaining_percentage": 80}}', text=True,
                       capture_output=True, env=env, timeout=20)
    assert r.returncode == 0, r.stderr
    assert (run / f".gestalt-statusline-cache.{os.getuid()}").is_file(), sorted(p.name for p in run.iterdir())
