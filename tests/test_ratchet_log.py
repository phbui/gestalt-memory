"""retrieval-ratchet-check.sh appends one line per run to ~/.fleet/ratchet.log (roadmap N10) and keeps its exit codes."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "retrieval-ratchet-check.sh"


@pytest.fixture
def rig(tmp_path):
    home = tmp_path / "home"; home.mkdir()
    repo = tmp_path / "repo"; (repo / ".search").mkdir(parents=True)
    bindir = tmp_path / "bin"; bindir.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return {"home": home, "repo": repo, "bin": bindir, "log": home / ".fleet" / "ratchet.log"}


def uv(rig, body: str) -> None:
    p = rig["bin"] / "uv"; p.write_text(f"#!/bin/sh\n{body}\n"); p.chmod(0o755)


def db(rig, vec: bool) -> None:
    c = sqlite3.connect(rig["repo"] / ".search" / "gestalt.db")
    c.execute("create table if not exists sections(a)")
    if vec:
        c.execute("create table sections_vec(a)")
    c.commit(); c.close()


def run(rig):
    env = dict(os.environ, HOME=str(rig["home"]), PATH=f"{rig['bin']}:{os.environ['PATH']}")
    env.pop("RATCHET_LOG", None)
    return subprocess.run(["sh", str(SCRIPT)], cwd=rig["repo"], env=env, capture_output=True, text=True, timeout=30)


def last(rig) -> list[str]:
    return rig["log"].read_text().splitlines()[-1].split()


def test_skip_without_an_index(rig):
    r = run(rig)
    f = last(rig)
    assert r.returncode == 0 and f[3] == "SKIP" and f[4] == "reason=no-index"


def test_skip_without_the_vector_leg(rig):
    db(rig, vec=False)
    assert run(rig).returncode == 0 and last(rig)[3:] == ["SKIP", "reason=no-vector-leg"]


def test_pass_logs_and_exits_zero(rig):
    db(rig, vec=True); uv(rig, "exit 0")
    assert run(rig).returncode == 0 and last(rig)[3] == "PASS" and len(last(rig)) == 4


def test_fail_logs_and_still_blocks_the_push(rig):
    db(rig, vec=True); uv(rig, "echo regression; exit 1")
    r = run(rig)
    assert r.returncode == 1 and last(rig)[3] == "FAIL"


def test_harness_error_is_a_logged_skip_with_exit_zero(rig):
    db(rig, vec=True); uv(rig, "echo Traceback; echo boom; exit 1")
    assert run(rig).returncode == 0 and last(rig)[3:] == ["SKIP", "reason=harness-error"]


def test_one_line_per_run(rig):
    db(rig, vec=True); uv(rig, "exit 0")
    run(rig); run(rig)
    assert len(rig["log"].read_text().splitlines()) == 2


# ---- clamp avoidance and GPU loss on the hub (2026-10-15) -------------------------------------

NO_CUDA = "echo 'hub: cannot run here: no CUDA device: the hub configuration reranks in fp16 on a GPU'"


def test_gpu_duty_and_allocator_defaults_reach_the_runner(rig):
    db(rig, vec=True); uv(rig, 'echo "$GESTALT_GPU_DUTY $PYTORCH_CUDA_ALLOC_CONF" > "$HOME/seen"; exit 0')
    assert run(rig).returncode == 0
    assert (rig["home"] / "seen").read_text().split() == ["0.6", "expandable_segments:True"]


def test_a_caller_can_override_the_duty(rig):
    db(rig, vec=True); uv(rig, 'echo "$GESTALT_GPU_DUTY" > "$HOME/seen"; exit 0')
    env = dict(os.environ, HOME=str(rig["home"]), PATH=f"{rig['bin']}:{os.environ['PATH']}", GESTALT_GPU_DUTY="0.35")
    env.pop("RATCHET_LOG", None)
    subprocess.run(["sh", str(SCRIPT)], cwd=rig["repo"], env=env, capture_output=True, text=True, timeout=30)
    assert (rig["home"] / "seen").read_text().strip() == "0.35"


def test_lost_gpu_checks_the_default_config_and_says_the_hub_config_was_not_checked(rig):
    db(rig, vec=True)
    uv(rig, f'case "$*" in *--allow-missing-hub-config*) exit 0;; *) {NO_CUDA}; exit 1;; esac')
    r = run(rig)
    assert r.returncode == 0 and last(rig)[3:] == ["PASS", "reason=hub-config-unchecked"]
    assert "NOT checked" in r.stderr and "restart WSL" in r.stderr


def test_lost_gpu_still_blocks_a_regression_in_the_default_config(rig):
    db(rig, vec=True)
    uv(rig, f'case "$*" in *--allow-missing-hub-config*) echo "default: r@1 dropped"; exit 1;; *) {NO_CUDA}; exit 1;; esac')
    r = run(rig)
    assert r.returncode == 1 and last(rig)[3] == "FAIL" and "r@1 dropped" in r.stdout


def test_device_restart_during_the_run_is_named_in_the_skip(rig):
    db(rig, vec=True)
    ts = rig["home"] / ".fleet" / "gpu-unclamp" / "last-restart-ts"; ts.parent.mkdir(parents=True)
    uv(rig, f'echo Traceback; echo "RuntimeError: CUDA error"; date +%s > "{ts}"; exit 1')
    r = run(rig)
    assert r.returncode == 0 and last(rig)[3:] == ["SKIP", "reason=gpu-restarted-mid-run"]
    assert "watchdog restarted the device" in r.stdout


def test_an_old_device_restart_does_not_relabel_a_real_harness_error(rig):
    db(rig, vec=True)
    ts = rig["home"] / ".fleet" / "gpu-unclamp" / "last-restart-ts"; ts.parent.mkdir(parents=True); ts.write_text("1000000000\n")
    uv(rig, "echo Traceback; echo boom; exit 1")
    assert run(rig).returncode == 0 and last(rig)[3:] == ["SKIP", "reason=harness-error"]


# ---- a search stalled past GESTALT_EVAL_QUERY_TIMEOUT (2026-12-13) ----------------------------
# A firmware clamp holds the 4090 at 10 W and the watchdog SIGSTOPs its CUDA clients for 60 s, so one reranked search ran past
# 300 s and the runner aborted with exit 4. The script then printed "retrieval golden set regressed", which is false.

STALL = "echo 'retrieval-eval: ABORT search q1 ran 301s, past GESTALT_EVAL_QUERY_TIMEOUT=300s.' >&2; exit 4"


def clamp_line(rig, when: str) -> None:
    d = rig["home"] / ".fleet" / "gpu-unclamp"; d.mkdir(parents=True, exist_ok=True)
    stamp = subprocess.run(["date", "-d", when, "+%Y-%m-%dT%H:%M:%S%:z"], capture_output=True, text=True, check=True).stdout.strip()
    (d / "log").write_text(f"{stamp} clamp detected; load at onset: gpu=[100 %]\n")


def test_stall_during_a_clamp_is_a_logged_skip(rig):
    db(rig, vec=True); uv(rig, STALL); clamp_line(rig, "+5 seconds")
    r = run(rig)
    assert r.returncode == 0 and last(rig)[3:] == ["SKIP", "reason=gpu-clamp-stall"]
    assert "clamp" in r.stdout and "regressed" not in r.stdout + r.stderr


def test_stall_without_a_clamp_blocks_and_names_the_stall(rig):
    db(rig, vec=True); uv(rig, STALL); clamp_line(rig, "-1 hour")
    r = run(rig)
    assert r.returncode == 1 and last(rig)[3:] == ["FAIL", "reason=query-stall"]
    assert "stalled" in r.stderr and "regressed" not in r.stdout + r.stderr


# ---- a search stalled while the heat guard held the reranker on the CPU (r8, 2026-12-14) ------------------------
# The hub-watch heat guard (tools/fleet/lib/heat.py) writes the gpu-hot flag while the 4090 runs hot, and gestalt_rank
# then loads the reranker on the CPU, where one reranked search can run past GESTALT_EVAL_QUERY_TIMEOUT. That stall measures
# the heat, not the golden set: SKIP reason=heat-cpu-stall with the guard's evidence, never PASS. With the guard idle the
# stall still blocks as query-stall.

def heat_run(rig, **extra):
    hh = rig["home"] / ".fleet" / "hub-health.d"; hh.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HOME=str(rig["home"]), PATH=f"{rig['bin']}:{os.environ['PATH']}", HUB_HEALTH_DIR=str(hh),
               GESTALT_HEAT_FILE=str(hh / "gpu-hot"), **extra)
    env.pop("RATCHET_LOG", None)
    return subprocess.run(["sh", str(SCRIPT)], cwd=rig["repo"], env=env, capture_output=True, text=True, timeout=30)


def hh(rig) -> Path:
    d = rig["home"] / ".fleet" / "hub-health.d"; d.mkdir(parents=True, exist_ok=True)
    return d


def test_stall_while_the_heat_flag_is_fresh_is_a_logged_heat_skip(rig):
    db(rig, vec=True); uv(rig, f'printf \'{{"ts": %s, "temp": 81, "why": "hot"}}\\n\' "$(date +%s)" > "{hh(rig)}/gpu-hot"; {STALL}')
    r = heat_run(rig)
    assert r.returncode == 0 and last(rig)[3:5] == ["SKIP", "reason=heat-cpu-stall"], (r.stdout, r.stderr, last(rig))
    assert last(rig)[5].startswith("guard=flag"), last(rig)
    assert "heat guard" in r.stdout and "CPU" in r.stdout and "regressed" not in r.stdout + r.stderr


def test_stall_after_the_guard_went_hot_and_cooled_mid_run_is_a_heat_skip(rig):
    db(rig, vec=True)
    uv(rig, f'echo "$(date "+%Y-%m-%d %H:%M:%S") heat-guard: hot: die 80 C; the reranker moves to the CPU" >> "{hh(rig)}/heal.log"; {STALL}')
    r = heat_run(rig)
    assert r.returncode == 0 and last(rig)[3:5] == ["SKIP", "reason=heat-cpu-stall"], (r.stdout, r.stderr, last(rig))
    assert last(rig)[5].startswith("guard=log"), last(rig)


def test_stall_while_the_state_file_says_hot_is_a_heat_skip(rig):
    db(rig, vec=True); uv(rig, f'echo \'{{"hot": true, "pauses": []}}\' > "{hh(rig)}/heat-guard.json"; {STALL}')
    r = heat_run(rig)
    assert r.returncode == 0 and last(rig)[3:6] == ["SKIP", "reason=heat-cpu-stall", "guard=state"], (r.stdout, r.stderr, last(rig))


def test_a_hot_state_written_a_second_before_the_run_start_still_counts(rig):
    """r12 merge: suite b failed the test above once. The run start is whole seconds from `date +%s`, and the state file's
    time can trail the clock by a kernel tick, so a write just after the start could read as one second before it."""
    db(rig, vec=True); uv(rig, STALL)
    st = hh(rig) / "heat-guard.json"; st.write_text('{"hot": true, "pauses": []}\n')
    t = time.time() - 1; os.utime(st, (t, t))
    r = heat_run(rig)
    assert r.returncode == 0 and last(rig)[3:6] == ["SKIP", "reason=heat-cpu-stall", "guard=state"], (r.stdout, r.stderr, last(rig))


def test_stall_with_the_heat_guard_idle_still_blocks(rig):
    d = hh(rig)
    (d / "gpu-hot").write_text('{"ts": 1000000000, "temp": 81, "why": "hot"}\n')  # a dead sampler's flag
    (d / "heal.log").write_text("2020-01-01 00:00:00 heat-guard: hot: die 80 C; the reranker moves to the CPU\n")
    (d / "heat-guard.json").write_text('{"hot": false, "pauses": []}\n')
    db(rig, vec=True); uv(rig, STALL)
    r = heat_run(rig)
    assert r.returncode == 1 and last(rig)[3:] == ["FAIL", "reason=query-stall"], (r.stdout, r.stderr, last(rig))
    hot_stale = (d / "heat-guard.json"); hot_stale.write_text('{"hot": true}\n'); os.utime(hot_stale, (1000000000, 1000000000))
    r = heat_run(rig)  # a state file no sampler touched during the run proves nothing
    assert r.returncode == 1 and last(rig)[3:] == ["FAIL", "reason=query-stall"], (r.stdout, r.stderr, last(rig))


def test_a_run_that_passes_under_heat_still_logs_pass(rig):
    db(rig, vec=True); uv(rig, f'printf \'{{"ts": %s}}\\n\' "$(date +%s)" > "{hh(rig)}/gpu-hot"; exit 0')
    assert heat_run(rig).returncode == 0 and last(rig)[3] == "PASS"
