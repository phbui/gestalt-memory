#!/usr/bin/env bash
# Prints the fleet host name and live CPU, RAM and GPU load for the Claude Code status line.
# Output: "hub · cpu 12% · ram 41% · gpu 3%" (gpu only when the machine has an NVIDIA GPU).
# Cached for 5 s per user so every status line render stays fast. Works on Linux, WSL and macOS.
CACHE="${TMPDIR:-/tmp}/.statusline-sys-$(id -u)"
NOW=$(date +%s)
MT=$(stat -c%Y "$CACHE" 2>/dev/null || stat -f%m "$CACHE" 2>/dev/null || echo 0)
if [ -f "$CACHE" ] && [ $((NOW - MT)) -lt 5 ]; then cat "$CACHE"; exit 0; fi
# One refresh at a time (2026-12-13): other renders serve the stale line instead of queueing more nvidia-smi.
if command -v flock >/dev/null 2>&1; then exec 8>"$CACHE.lock"; if ! flock -n 8; then [ -f "$CACHE" ] && cat "$CACHE"; exit 0; fi; fi

FLEET_ENV="$HOME/.fleet/fleet.env"
HOST="${FLEET_HOST:-}"
# Round 12 (vet r11 L11-1): fleet.env through the fleet lib's one reader (fleet_env_file_value), the checkout's or the
# installed copy. Without the lib the file reads as unset and the hostname names the node.
if [ -z "$HOST" ] && [ -f "$FLEET_ENV" ]; then
  for _fl in "${FLEET_LIB_DIR:-}" "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")/fleet/lib" "$HOME/.local/lib/fleet"; do
    # shellcheck disable=SC1091
    [ -n "$_fl" ] && [ -f "$_fl/fleet-lib.sh" ] && { . "$_fl/fleet-lib.sh"; HOST=$(fleet_env_file_value FLEET_HOST "$FLEET_ENV"); break; }
  done
fi
[ -z "$HOST" ] && HOST=$(hostname -s 2>/dev/null | tr '[:upper:]' '[:lower:]')

cpu="" ram="" gpu=""
if [ -r /proc/stat ]; then
  # CPU: busy share since the previous render, from /proc/stat deltas.
  read -r _ u n s i w q sq st _ < /proc/stat
  tot=$((u + n + s + i + w + q + sq + st)) idle=$((i + w))
  PREV="$CACHE.cpu"
  if read -r ptot pidle 2>/dev/null < "$PREV" && [ $((tot - ptot)) -gt 0 ]; then
    cpu=$(( (100 * ((tot - ptot) - (idle - pidle))) / (tot - ptot) ))
  else
    cpu=$(awk -v c="$(nproc)" '{printf "%d", 100*$1/c}' /proc/loadavg)
  fi
  echo "$tot $idle" > "$PREV"
  ram=$(awk '/^MemTotal/{t=$2} /^MemAvailable/{a=$2} END{if(t) printf "%d", 100*(t-a)/t}' /proc/meminfo)
else
  # macOS
  cpu=$(top -l 1 -n 0 2>/dev/null | awk -F'[:,%]' '/CPU usage/{printf "%d", $2+$4}')
  ram=$(memory_pressure 2>/dev/null | awk '/free percentage/{printf "%d", 100-$NF}')
fi

SMI=${FLEET_GPU_SMI-$(command -v nvidia-smi 2>/dev/null || { [ -x /usr/lib/wsl/lib/nvidia-smi ] && echo /usr/lib/wsl/lib/nvidia-smi; })}
if [ -n "$SMI" ]; then
  # A stalled GPU driver holds nvidia-smi in the kernel, where no signal ends it, and `timeout` then waits as long as it does
  # (21 s on the hub, 2026-12-22). So the probe runs beside this script and is left behind after 2 s. It keeps the lock (fd 8),
  # so later renders serve the cached line and start no second probe.
  timeout -k 1 2 "$SMI" --query-gpu=utilization.gpu --format=csv,noheader,nounits > "$CACHE.gpu" 2>/dev/null &
  probe=$! left=40
  while kill -0 "$probe" 2>/dev/null && [ "$left" -gt 0 ]; do sleep 0.05; left=$((left - 1)); done
  kill -0 "$probe" 2>/dev/null || gpu=$(head -1 "$CACHE.gpu" 2>/dev/null | tr -dc 0-9)
fi

out="$HOST"
[ -n "$cpu" ] && out="$out · cpu ${cpu}%"
[ -n "$ram" ] && out="$out · ram ${ram}%"
[ -n "$gpu" ] && out="$out · gpu ${gpu}%"
printf '%s' "$out" | tee "$CACHE.tmp" && mv -f "$CACHE.tmp" "$CACHE"
