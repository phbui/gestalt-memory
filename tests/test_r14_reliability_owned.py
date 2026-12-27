"""Round 14 reliability lane, the changes to lib and bin (vet/r14-fix/RELIABILITY.md). Hermetic: stub tmux, stub tools,
temp HOME, no live bus, seat or unit.

- EDGE-105: the reaper answers the "Background work is running" exit dialog with Stay and never kills that seat.
- AGU-030: bin/fleet-mqtt-purge-sessions puts the old db back and prints the rollback line when the broker stays down.
- FIX-063 and EDGE-140: the fleet-sync daemon logs a failed, timed-out or unstartable sync at WARN, each sync with its own
  run id; failure lines that were INFO are WARN.
- DEPLOY-002: no pipefail script pipes a long producer into grep -q.
- EDGE-139: Claude Code's "shell" status reads idle.
- REL-006: a spooled event kicks the replay at once (rate-limited), and two replays never run a pass at the same time.
- FIX-036: fleet-check's node/clock row fails when the clock is not NTP synchronized.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BIN = REPO / "tools" / "fleet" / "bin"
LIB = REPO / "tools" / "fleet" / "lib"
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "tests" / "fleet_stubs"))


# ---------------------------------------------------------------- EDGE-105

BG_DIALOG = ("❯ /exit\n\n Background work is running\n 1 background shell is still running.\n\n"
             "  ❯ 1. Exit and stop tasks\n    2. Move to background and exit\n    3. Stay\n")


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_reaper_keeps_a_seat_whose_exit_opens_the_background_work_dialog(tmp_path):
    """Edge A8: with a background shell running, /exit opens the dialog, the helper exits 6 and the grace kill used to
    end the seat and its background task. Now the reaper answers Stay (option 3) and keeps the seat."""
    import test_r6a_a2_seats as seats
    tm = seats.Tmux(tmp_path)
    seats._idle_seat(tmp_path, tm, "claude-GitHub-1", 4242)
    (tm.state / "dialog.txt").write_text(BG_DIALOG)
    tm.on_enter("claude-GitHub-1", 'cp "$S/dialog.txt" "$S/capture.claude-GitHub-1"')
    r = seats._run([seats.REAP], seats._env(tmp_path, tm, FLEET_REAP_GRACE_S="0", FLEET_REAP_IDLE_H="4"))
    kills = [l for l in tm.log() if l.startswith(("kill-pane", "kill-session"))]
    assert kills == [], (kills, r.stderr)
    sent = [l.split(" ", 3)[-1] for l in tm.log() if l.startswith("send-keys")]
    assert sent[-1] == "3", sent   # the Stay option, by its number on screen
    assert "keep claude-GitHub-1: background work is running" in r.stderr, r.stderr


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_reaper_still_kills_a_survivor_without_the_dialog(tmp_path):
    """The fix touches only the dialog case: a seat whose box keeps the text after /exit (exit 6, no dialog) is still
    closed by the grace kill, by pane id."""
    import test_r6a_a2_seats as seats
    tm = seats.Tmux(tmp_path)
    seats._idle_seat(tmp_path, tm, "claude-GitHub-1", 4242)
    tm.on_enter("claude-GitHub-1", 'printf "\\u276f /exit\\n" > "$S/capture.claude-GitHub-1"')
    r = seats._run([seats.REAP], seats._env(tmp_path, tm, FLEET_REAP_GRACE_S="0", FLEET_REAP_IDLE_H="4"))
    assert [l for l in tm.log() if l.startswith("kill")] == ["kill-pane %1"], (tm.log(), r.stderr)


# ---------------------------------------------------------------- AGU-030 (the bin twin)

@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@pytest.mark.skipif(not all(shutil.which(b) for b in ("mosquitto_sub", "mosquitto_pub", "xxd")), reason="needs mosquitto clients and xxd")
def test_bin_purge_puts_the_old_db_back_and_prints_the_rollback_line(tmp_path):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    db = tmp_path / "mosquitto.db"
    db.write_text("old sessions")
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLEET_")}
    env.update(HOME=str(tmp_path), FLEET_DIR=str(tmp_path / ".fleet"), FLEET_MQTT_URL=f"mqtt://127.0.0.1:{port}",
               HUB_MAINTENANCE="1", FLEET_PURGE_STOP="true", FLEET_PURGE_START="true", FLEET_PURGE_DB=str(db),
               FLEET_PURGE_SUDO="", FLEET_PURGE_LOG=str(tmp_path / "maint.log"), FLEET_PURGE_UP_TRIES="1",
               FLEET_LIB_DIR=str(LIB))
    r = subprocess.run(["bash", str(BIN / "fleet-mqtt-purge-sessions"), "--yes", "--no-retained"], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 5, (r.returncode, r.stdout, r.stderr)
    assert db.read_text() == "old sessions", sorted(p.name for p in tmp_path.iterdir())
    assert not list(tmp_path.glob("mosquitto.db.pre-purge-*"))
    assert "rollback:" in r.stderr and str(db) in r.stderr, r.stderr
    assert "old db restored" in (tmp_path / "maint.log").read_text()


# ---------------------------------------------------------------- FIX-063, EDGE-140

def _daemon_run(src: str):
    """The daemon's per-repo worker, cut out of fleet-sync's heredoc: everything between `locks = {}` and on_connect."""
    body = next(b.split("\nPY\n", 1)[0] for b in src.split("<<'PY'\n")[1:] if "def run(repo)" in b.split("\nPY\n", 1)[0])
    worker = body.split("locks = {}\n", 1)[1].split("def on_connect", 1)[0]
    return worker


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@pytest.mark.parametrize("mode,want", [("timeout", "timed out after 1 s"), ("rc", "exited 3"), ("missing", "could not run")])
def test_the_sync_daemon_logs_every_failure_at_warn(tmp_path, monkeypatch, capfd, mode, want):
    """FIX-063 (edge E8): the daemon swallowed a failed sync, its 900 s timeout included, with no log line, so how often it
    times out could not be learned (EDGE-140). Each sync also inherited the daemon's one FLEET_RUN_ID."""
    src = os.environ.get("FLEET_SYNC_UNDER_TEST") or str(BIN / "fleet-sync")
    calls = tmp_path / "calls"
    tool = tmp_path / "fleet-sync-stub"
    tool.write_text("#!/bin/sh\nprintf '%s|%s\\n' \"$*\" \"${FLEET_RUN_ID:-}\" >> " + str(calls) + "\n"
                    "case \"$1\" in sync) [ \"$MODE\" = timeout ] && exec sleep 5; [ \"$MODE\" = rc ] && exit 3; exit 0;; esac\n")
    tool.chmod(0o755)
    monkeypatch.setenv("MODE", mode)
    monkeypatch.setenv("FLEET_SYNC_DAEMON_TIMEOUT_S", "1")
    monkeypatch.setenv("FLEET_RUN_ID", "daemonrun")
    import threading
    g = {"__name__": "daemon_worker", "json": json, "os": os, "subprocess": subprocess, "sys": sys, "time": time,
         "threading": threading, "tool": str(tool) if mode != "missing" else str(tmp_path / "no-such-tool"), "locks": {}}
    exec(_daemon_run(Path(src).read_text()), g)
    g["run"]("gestalt")
    lines = calls.read_text().splitlines() if calls.exists() else []
    if mode == "missing":   # neither the sync nor the log write can start: the line goes to the unit's journal
        err = capfd.readouterr().err
        assert want in err, err
        return
    warns = [l for l in lines if l.startswith("_warn ")]
    assert any(want in l for l in warns), lines
    syncs = [l for l in lines if l.startswith("sync ")]
    assert syncs and all(not l.endswith("|daemonrun") for l in syncs), syncs   # a fresh run id per sync


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_warn_subcommand_writes_one_warn_line(tmp_path):
    from test_fleet_sync_gate_lock import Node
    n = Node(tmp_path, "leaf1")
    r = n.run("_warn", "daemon: sync gestalt timed out after 900 s and was killed")
    assert r.returncode == 0, r.stderr
    line = [l for l in n.log().splitlines() if "timed out after 900 s" in l]
    assert line and "level=WARN" in line[0], n.log()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_failure_lines_of_fleet_sync_are_warn():
    """Edge E8: 386 'merge failed' and 542 'publish failed' lines sat at INFO on the hub, so a WARN-keyed alert saw none."""
    src = (BIN / "fleet-sync").read_text()
    for needle in ('"publish failed: $1"', '"$n: fetch $remote failed (', '"$n: push failed (', '"gestalt: could not refresh $name"',
                   '"gestalt: index builder failed on hub after pull"'):
        lines = [l for l in src.splitlines() if needle in l]
        assert lines and all(re.search(r"\bwarn " + re.escape(needle[:1]), l) for l in lines), (needle, lines)


# ---------------------------------------------------------------- DEPLOY-002

LONG_PRODUCER = re.compile(r"\b(docker logs|journalctl|git\b[^|]*\b(log|stash list|rev-list|ls-files|diff)\b|cat [^|]*\.log)[^|]*\|\s*grep\s+-[A-Za-z]*q")


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_no_pipefail_script_pipes_a_long_producer_into_grep_q():
    """DEPLOY-002: under pipefail, grep -q exits at its first match, the producer dies on SIGPIPE (141) and the whole
    test reads false although it matched. deploy-hub.sh's D7 stash check failed that way; ollama-watchdog's Graphiti
    check had the same shape with `docker logs`."""
    hits = []
    for f in sorted((REPO / "tools" / "fleet").rglob("*")):
        if not f.is_file() or f.suffix in (".py", ".md", ".json", ".ps1", ".service", ".timer", ".plist", ".conf", ".diff"):
            continue
        try:
            text = f.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        if "pipefail" not in text or not text.startswith("#!") or "sh" not in text.splitlines()[0]:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if not line.lstrip().startswith("#") and LONG_PRODUCER.search(line):
                hits.append("%s:%d: %s" % (f.relative_to(REPO), i, line.strip()[:120]))
    assert hits == [], "\n".join(hits)


def test_the_trap_is_real():
    """The mechanism the lint guards: a match early in a long stream makes the pipe fail under pipefail."""
    # R15M-037: `yes` never ends, so it always writes after grep -q has exited and always dies of SIGPIPE: 141, never 0.
    r = subprocess.run(["bash", "-c", "set -o pipefail; yes needle | grep -q needle; echo rc=$?"],
                       capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == "rc=141", r.stdout
    r = subprocess.run(["bash", "-c", "set -o pipefail; grep -q needle < <(yes needle | head -c 2000000); echo rc=$?"],
                       capture_output=True, text=True, timeout=30)
    assert "rc=0" in r.stdout, r.stdout


# ---------------------------------------------------------------- EDGE-139

@pytest.fixture
def agent(tmp_path, monkeypatch):
    pytest.importorskip("psutil")
    from helpers import make_env
    path = os.environ.get("FLEET_AGENT_UNDER_TEST") or str(BIN / "fleet-agent")
    env = make_env(tmp_path)
    for k in [k for k in os.environ if k.startswith(("TMUX", "CLAUDE", "FLEET"))]:
        monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    loader = importlib.machinery.SourceFileLoader("fleet_agent_r14o", path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("fleet_agent_r14o", loader))
    loader.exec_module(mod)
    return mod


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_shell_status_reads_idle(agent):
    """Edge D4, question 5: "shell" is a turn that ended at the prompt with a background shell, agent or Monitor still
    running. With no hook record it used to read "unknown"."""
    row = agent._session_row("mobile", "e139" + "0" * 32, {"status": "shell", "cwd": "/w/gestalt"}, {})
    assert row["state"] == "idle", row["state"]


# ---------------------------------------------------------------- REL-006

@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_SPOOL", str(tmp_path / "spool" / "events.jsonl"))
    monkeypatch.setenv("FLEET_DIR", str(tmp_path / "fleet"))
    marker = tmp_path / "kicked"
    stub = tmp_path / "replay-stub"
    stub.write_text("#!/bin/sh\necho kick >> %s\n" % marker)
    stub.chmod(0o755)
    monkeypatch.setenv("FLEET_SPOOL_REPLAY", str(stub))
    sys.path.insert(0, str(LIB))
    import fleet_lib
    monkeypatch.setattr(fleet_lib, "publish", lambda *a, **k: False)
    real = fleet_lib.subprocess.Popen

    class Kick(real):  # every kick is counted as it starts, so "no second kick" needs no wait
        def __init__(self, argv, *a, **k):
            started.extend([1] if argv == [str(stub)] else [])
            super().__init__(argv, *a, **k)
    started: list = []
    monkeypatch.setattr(fleet_lib.subprocess, "Popen", Kick)
    fleet_lib_kicks = lambda: len(started)  # noqa: E731
    return fleet_lib, marker, fleet_lib_kicks


def _wait_for(p: Path, n: int, t: float = 60.0) -> int:
    end = time.time() + t
    while time.time() < end:
        got = len(p.read_text().splitlines()) if p.exists() else 0
        if got >= n:
            return got
        time.sleep(0.05)
    return len(p.read_text().splitlines()) if p.exists() else 0


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_spooled_event_kicks_the_replay_once_per_gap(lib):
    """REL-006 (r2 N14): after one failed publish every event waited for the 60 s replay timer."""
    fleet_lib, marker, kicks = lib
    fleet_lib.fleet_event("log", "one")
    assert _wait_for(marker, 1) == 1
    fleet_lib.fleet_event("log", "two")        # inside the 10 s gap: spooled, no second replay
    assert kicks() == 1
    assert len(Path(os.environ["FLEET_SPOOL"]).read_text().splitlines()) == 2
    fleet_lib.spool_kick(now=time.time() + fleet_lib.SPOOL_KICK_GAP_S + 1)
    assert _wait_for(marker, 2) == 2


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_kick_is_off_when_asked(lib, monkeypatch):
    fleet_lib, marker, kicks = lib
    monkeypatch.setenv("FLEET_SPOOL_REPLAY", "off")
    fleet_lib.fleet_event("log", "one")
    assert kicks() == 0 and not marker.exists()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_second_replay_leaves_the_pass_to_the_first(tmp_path):
    import fcntl
    spool = tmp_path / "events.jsonl"
    spool.write_text(json.dumps({"host": "h", "kind": "log", "ts": 1}) + "\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLEET_")}
    env.update(FLEET_SPOOL=str(spool), FLEET_LIB_DIR=str(LIB), FLEET_MQTT_PUB="/bin/false", HOME=str(tmp_path),
               FLEET_SPOOL_REPLAY_WAIT_S="1")  # SB1-6: it waits for the lock this long first
    with open(str(spool) + ".replay.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        r = subprocess.run([sys.executable, str(BIN / "fleet-spool-replay")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "another replay" in r.stdout, (r.returncode, r.stdout, r.stderr)
    assert spool.read_text().count("\n") == 1


# ---------------------------------------------------------------- FIX-036

@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_clock_row_fails_an_unsynchronized_clock(tmp_path):
    from test_fleet_check_rows_health import TOOLS, run, row, stub
    home = tmp_path / "home"
    (home / ".fleet").mkdir(parents=True)
    (home / ".local" / "bin").mkdir(parents=True)
    tb = tmp_path / "toolbin"
    tb.mkdir()
    for t in TOOLS:
        p = shutil.which(t)
        if p:
            (tb / t).symlink_to(p)
    g = tmp_path / "gestalt"
    (g / "tools" / "fleet" / "bin").mkdir(parents=True)
    rig = {"home": home, "tb": tb, "g": g, "tmp": tmp_path}
    stub(rig, "timedatectl", 'echo "$NTP_STATE"')
    bad = run(rig, host="laptop", NTP_STATE="no", FLEET_TIMEDATECTL=str(tb / "timedatectl"))
    assert row(bad.stdout, "node/clock").startswith("FAIL"), bad.stdout
    good = run(rig, host="laptop", NTP_STATE="yes", FLEET_TIMEDATECTL=str(tb / "timedatectl"))
    assert row(good.stdout, "node/clock").startswith("PASS"), good.stdout
