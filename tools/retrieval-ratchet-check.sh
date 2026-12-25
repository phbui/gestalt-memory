#!/bin/sh
# Retrieval-quality ratchet (gbrain transfer, knowledge/gbrain.md ^transfer-list item 3).
# Called by the pre-push hook. Replays the golden set against the live index and exits 1
# on a regression vs the banked evals/retrieval/baseline.json.
#
# Guarded three ways — an index must exist, it must carry the vector leg, and the harness
# must actually run. A node that cannot run it honestly exits 0 (skip-clean): an FTS-only
# leaf measuring a different pipeline than the banked hybrid baseline would be a false
# regression, and the floors test (tests/test_eval_floors.py) still guards the committed
# baseline everywhere. Lives as a standalone file because macOS bash 3.2 miscounts quotes
# inside $(cat <<heredoc) bodies, which broke the installer when this logic was inline.
set -u
# N10 (2026-10-06): one line per run to ~/.fleet/ratchet.log: time, host, commit, result, reason. A node that
# skips every run used to leave no trace. Logging never changes the exit code and never fails the push.
RATCHET_LOG="${RATCHET_LOG:-$HOME/.fleet/ratchet.log}"
rlog() { # $1 PASS|FAIL|SKIP, $2 reason (optional), $3 evidence (optional, one word such as guard=flag@<time>)
  mkdir -p "$(dirname "$RATCHET_LOG")" 2>/dev/null || return 0
  printf '%s %s %s %s%s%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(hostname -s 2>/dev/null || echo unknown)" "$(git rev-parse --short HEAD 2>/dev/null || echo nogit)" "$1" "${2:+ reason=$2}" "${3:+ $3}" >> "$RATCHET_LOG" 2>/dev/null || true
}
[ -f .search/gestalt.db ] || { rlog SKIP no-index; exit 0; }
# Proper schema check (this file is parsed as a normal script, so the quoting that broke the
# heredoc is fine here). The earlier grep -a shortcut false-positived when corpus TEXT mentioned
# the table name — indexed content lives in the same file as the schema.
python3 -c "import sqlite3,sys; sys.exit(0 if sqlite3.connect('.search/gestalt.db').execute(\"select 1 from sqlite_master where type='table' and name='sections_vec'\").fetchone() else 1)" 2>/dev/null || { rlog SKIP no-vector-leg; exit 0; }

# Leaf guard (2026-10-12): since fleet-sync index-fetch, a laptop carries the hub's vector index but holds no embedding model, and
# the design keeps it that way (<kb-entry>). The same rule as the MCP server's leaf policy: a node that names a
# fleet hub, or has ~/.fleet/fleet.env, and is not that hub, skips clean unless GESTALT_LEAF_LOCAL_MODEL=1. A lone install runs it.
HUB_NAME="${FLEET_HUB_NAME:-}"; [ -z "$HUB_NAME" ] && HUB_NAME="${FLEET_HUB:-}" && HUB_NAME="${HUB_NAME%%.*}"
# Round 12 (vet r11 L11-1): fleet.env through the fleet lib's one reader, so a repeated key takes its last value (this line
# took the first, the AGU-029 bug). Without the lib the file reads as unset.
if [ -z "$HUB_NAME" ] && [ -f "$HOME/.fleet/fleet.env" ]; then
  for _fl in "${FLEET_LIB_DIR:-}" "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")/fleet/lib" "$HOME/.local/lib/fleet"; do
    # shellcheck disable=SC1091
    [ -n "$_fl" ] && [ -f "$_fl/fleet-lib.sh" ] && { . "$_fl/fleet-lib.sh"; HUB_NAME="$(fleet_env_file_value FLEET_HUB_NAME "$HOME/.fleet/fleet.env")"; break; }
  done
  HUB_NAME="${HUB_NAME:-hub}"
fi
if [ -n "$HUB_NAME" ] && [ "$(hostname -s 2>/dev/null | tr 'A-Z' 'a-z')" != "$(printf %s "$HUB_NAME" | tr 'A-Z' 'a-z')" ] && [ "${GESTALT_LEAF_LOCAL_MODEL:-}" != "1" ]; then
  echo "gestalt: retrieval ratchet SKIPPED (fleet leaf: the hub holds the model and runs the ratchet on its own pushes)"
  rlog SKIP leaf-no-model; exit 0
fi
# Clamp avoidance (2026-10-15). The hub configuration embeds with stella and reranks in fp16, and at full duty that load took the
# 4090 into its 10 W firmware clamp inside every other push (ratchet.log: PASS to 10-13 13:02, then FAIL and harness-error). The
# watchdog (gpu-unclamp) then restarts the device, which kills the run's CUDA context and leaves WSL without GPU passthrough until
# WSL is restarted. The hub drivers run at 0.6 with expandable segments (knowledge/<kb-entry>.md), so the ratchet
# does too. A caller can still override either variable.
export GESTALT_GPU_DUTY="${GESTALT_GPU_DUTY:-0.6}"
export PYTORCH_CUDA_ALLOC_CONF="${PYTORCH_CUDA_ALLOC_CONF:-expandable_segments:True}"
RUN_START=$(date +%s)
# The interpreter is the gestalt venv when it exists: the pinned environment the baseline was banked in (transformers 5.15 to 5.16,
# which stella_en_400M_v5's modelling code needs; 5.17 removed the helper it calls, tools/requirements.txt). The old "transformers<5"
# pin here was the nomic era and cannot load the shipped profile. Without the venv, uv builds the same range.
if [ ! -x "$HOME/.claude/gestalt/venv/bin/python3" ]; then
  command -v uv >/dev/null 2>&1 || { echo "gestalt: retrieval ratchet SKIPPED (no gestalt venv and no uv, not a regression)"; rlog SKIP no-uv; exit 0; }
fi
run_ratchet() { # extra runner arguments
  if [ -x "$HOME/.claude/gestalt/venv/bin/python3" ]; then
    "$HOME/.claude/gestalt/venv/bin/python3" evals/retrieval/run_retrieval_evals.py --baseline check "$@" 2>&1
  else
    uv run --quiet --with pyyaml --with sqlite-vec --with sentence-transformers --with einops --with "transformers>=5.5,<5.17" python3 evals/retrieval/run_retrieval_evals.py --baseline check "$@" 2>&1
  fi
}
RETR_OUT=$(run_ratchet)
RETR_RC=$?
[ $RETR_RC -eq 0 ] && { rlog PASS; exit 0; }
# The hub lost its GPU (WSL passthrough gone after a watchdog device restart): the hub configuration cannot run, but the default
# configuration can. Check that one, and say loudly that the other was not checked. A regression in the default one still blocks.
if echo "$RETR_OUT" | grep -q "no CUDA device"; then
  RETR2=$(run_ratchet --allow-missing-hub-config)
  RC2=$?
  if [ $RC2 -eq 0 ]; then
    echo "gestalt: retrieval ratchet PASSED ONLY IN PART: the hub configuration was NOT checked because this machine has no CUDA device." >&2
    echo "gestalt: the hub lost GPU passthrough (WSL NVML blocked after a gpu-unclamp device restart). Recover it per hub-invariants (restart WSL, verify torch.cuda), then push again." >&2
    rlog PASS hub-config-unchecked; exit 0
  fi
  RETR_OUT="$RETR2"; RETR_RC=$RC2
fi
# The runner refuses an index built for another embedding profile (2026-10-10). That is a setup error, not a quality regression,
# and it must not pass silently either: the push is stopped with the runner's own message.
if echo "$RETR_OUT" | grep -q "built for another embedding setup"; then
  echo "$RETR_OUT" | tail -2 >&2
  echo "gestalt: retrieval ratchet cannot run: the index and GESTALT_EMBED_PROFILE disagree. Rebuild the index under the profile, then push." >&2
  rlog FAIL index-profile-mismatch
  exit 1
fi
if echo "$RETR_OUT" | grep -q Traceback; then
  # The watchdog restarted the GPU while the run was in flight: say so, because the traceback alone reads like a code bug.
  RESTART_TS=$(cat "$HOME/.fleet/gpu-unclamp/last-restart-ts" 2>/dev/null || echo 0)
  if [ "$RESTART_TS" -ge "$RUN_START" ] 2>/dev/null; then
    echo "gestalt: retrieval ratchet SKIPPED (the GPU watchdog restarted the device during the run, a clamp; not a regression)."
    echo "gestalt: WSL has lost GPU passthrough. Recover it per hub-invariants (restart WSL, verify torch.cuda), then push again."
    rlog SKIP gpu-restarted-mid-run
    exit 0
  fi
  echo "gestalt: retrieval ratchet SKIPPED (harness error, not a regression):"
  echo "$RETR_OUT" | tail -2
  rlog SKIP harness-error
  exit 0
fi
# A search stalled past GESTALT_EVAL_QUERY_TIMEOUT (runner exit 4, 2026-12-13). The usual cause on the hub is a firmware clamp:
# the 4090 sits at 10 W and the watchdog SIGSTOPs its CUDA clients for 60 s, so one reranked search runs past 300 s. A clamp
# logged by the watchdog since this run started makes it a skip, like the device restart above. Without one, the stall blocks
# under its own name, because "regressed" would send the reader to the golden set for a hang.
if [ $RETR_RC -eq 4 ] && echo "$RETR_OUT" | grep -q "ABORT search"; then
  CLAMP_LINE=$(grep "clamp detected" "$HOME/.fleet/gpu-unclamp/log" 2>/dev/null | tail -1)
  CLAMP_TS=$(date -d "${CLAMP_LINE%% *}" +%s 2>/dev/null || echo 0)
  if [ -n "$CLAMP_LINE" ] && [ "$CLAMP_TS" -ge "$RUN_START" ] 2>/dev/null; then
    echo "gestalt: retrieval ratchet SKIPPED (a search stalled during a GPU clamp the watchdog logged at ${CLAMP_LINE%% *}; not a regression)."
    echo "gestalt: push again once ~/.fleet/gpu-unclamp/log says the clamp cleared, so the hub configuration is checked."
    rlog SKIP gpu-clamp-stall
    exit 0
  fi
  # r8 (2026-12-14): the hub-watch heat guard (tools/fleet/lib/heat.py) writes the gpu-hot flag while the 4090 runs hot,
  # and gestalt_rank then loads the reranker on the CPU, where one reranked search can run past the timeout. That stall measures
  # the heat, not the golden set, so it is a skip that names the guard's evidence and never a PASS. Three signs, each tied to
  # this run: the flag stamped no earlier than 60 s (gestalt_rank's HEAT_STALE_S) before the run started, a "hot:" line the
  # guard logged since the start (it went hot and cooled mid-run), or a state file the sampler rewrote during the run with
  # hot=true. A flag or state file no live sampler touched proves nothing, so the idle-guard stall still blocks below.
  HH_DIR="${HUB_HEALTH_DIR:-$HOME/.fleet/hub-health.d}"
  # The probe is a single-quoted string, not a heredoc inside $(...), which macOS bash 3.2 misparses (see the header).
  HEAT_PY='import json, os, sys, time
start, flag, heal, state = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))
try:
    ts = float(json.load(open(flag)).get("ts", 0))
    if ts >= start - 60:
        sys.exit(print("flag@%s" % iso(ts)))
except (OSError, ValueError, AttributeError, TypeError):
    pass
try:
    for ln in reversed(open(heal).read().splitlines()):
        if " heat-guard: hot:" not in ln:
            continue
        t = time.mktime(time.strptime(ln[:19], "%Y-%m-%d %H:%M:%S"))
        if t >= start:
            sys.exit(print("log@%s" % iso(t)))
        break
except (OSError, ValueError):
    pass
try:
    # start is whole seconds and a file time can trail the clock by a kernel tick, so a write right after the run began
    # could read as before it (r12 merge, a suite b flake): two seconds of slack still leave a stale file out.
    if os.path.getmtime(state) >= start - 2 and json.load(open(state)).get("hot") is True:
        sys.exit(print("state"))
except (OSError, ValueError, AttributeError):
    pass
'
  HEAT_WHY=$(python3 -c "$HEAT_PY" "$RUN_START" "${GESTALT_HEAT_FILE:-$HH_DIR/gpu-hot}" "$HH_DIR/heal.log" "$HH_DIR/heat-guard.json" 2>/dev/null)
  if [ -n "$HEAT_WHY" ]; then
    echo "$RETR_OUT" | grep "ABORT search" | tail -1
    echo "gestalt: retrieval ratchet SKIPPED (a search stalled while the hub heat guard held the reranker on the CPU, evidence guard=$HEAT_WHY in $HH_DIR; not a regression)."
    echo "gestalt: push again once the guard logs \"cool:\" in $HH_DIR/heal.log, so the CUDA reranker is checked."
    rlog SKIP heat-cpu-stall "guard=$HEAT_WHY"
    exit 0
  fi
  echo "$RETR_OUT" | grep "ABORT search" | tail -1 >&2
  echo "gestalt: Tier 1 RED -- a retrieval search stalled past GESTALT_EVAL_QUERY_TIMEOUT with no GPU clamp logged and the heat guard idle during the run; find the hang, then push again" >&2
  rlog FAIL query-stall
  exit 1
fi
rlog FAIL
echo "$RETR_OUT" | tail -20
echo "gestalt: Tier 1 RED -- retrieval golden set regressed vs evals/retrieval/baseline.json (re-bless with --baseline bank --config-name default ONLY for an understood, justified change)" >&2
exit 1
