#!/usr/bin/env bash
# suite-parallel.sh — the round runner (test-speed PLAN.md step 2, 2026-12-14).
#
# One full pytest run of a gestalt tree, in a scratch copy, at -n 6 --dist load --max-worker-restart=2 under nice -n 15, with
# the round briefs' package set plus pytest-xdist. It prints one result line and exits by the verdict. Modes:
#   a    the tree as it is (the plain run)
#   b    the tree plus main's working statusline.sh plus the hook patch chain that ROLLOUT.md "Hook patch order" lists, each
#        checked against its sha256 and applied in order (the patched run). A leading part of the chain that the tree
#        already holds (committed on main since 9eb15e60) is found by reverse-applying it in a probe copy of the files it
#        touches. That part is logged "in-tree" and skipped, and the rest is applied (DEPLOY-005). A chain wholly in the
#        tree makes mode b the plain run plus the statusline. The result line says chain=in-tree:<n>,applied:<m>.
#   seq  the plain tree, sequential (-p no:xdist); calibration only, it takes about half an hour
#   inner  write only the tripwire and the sealed pid-1 script inner.sh to --out, and exit (the seal test runs it)
#
# The run is sealed, so a test cannot reach a real host and nothing it starts outlives it:
#   - it runs in its own user, mount, pid and network namespace. The network has loopback only, so the live bus, the hub and
#     the tailnet are out of reach. uv and the model hubs run offline from their caches (filled once before the run).
#   - ssh, scp, sftp and ssh-keyscan are bind-mounted over by a tripwire that logs the test and its process chain and exits 99,
#     as the conftest shims do. A script that puts /usr/bin first on PATH (fleet-sync does) no longer gets the real client.
#     Every tripwire hit is an escape and makes the run red. (Round 10: a test opened a real ssh ControlMaster to the hub.)
#   - it has its own cgroup namespace, so a test does not see the light lane's transient scope (fleet-seat-keys refuses one).
#   - when pytest exits, every other process left in the pid namespace is a survivor: it is listed and the run is red. Ending
#     the namespace then kills it, so a run never leaves a process behind.
#
# Green means: pytest returned 0, no worker went down, no escape, no survivor, no test of the base commit is gone without a row in
# tests/removed-tests.txt (tools/ci/test_ids.py, a full run only), no skip lacks an owner in tests/skip-owners.txt, and the result
# count is at least --floor when that is given. The base is where the tree left origin/main, or its first parent on main itself. A
# suite-known-failures.txt line whose test ran and passed is stale and makes the run red. KNOWN means all of that except that
# pytest returned 1 and every failure is listed in tools/ci/suite-known-failures.txt. Anything else is RED. BLOCKED means the
# run could not start (a locked tree, a patch that does not apply, the load never fell, no namespace support).
#
# Usage: tools/ci/suite-parallel.sh a|b|seq|inner [--src DIR] [--out DIR] [--workers N] [--floor N] [--known FILE] [--lane light|none]
#            [--net isolated|host] [--revamp DIR] [--statusline FILE] [--start-load L] [--max-load L] [--wait-max S] [--keep]
#            [--allow-locked] [-- PYTEST_ARGS...]
# Exit: 0 GREEN, 3 KNOWN, 1 RED, 2 BLOCKED or usage.
# On the hub the run goes through ~/artifacts/sim2real-fusion/msi_seat_light.sh (3 GB, 15 min, the light-lane lock), and it
# starts only when the 1-minute load is below --start-load (8). Run (a) and (b) back to back, never side by side: a run first
# takes the user-wide lock $SUITE_LOCK (~/.cache/gestalt/suite-parallel.lock), so a second run queues behind it for up to
# --wait-max seconds and is BLOCKED suite-lock-busy after that (WF-101).
set -u
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
REPO_DEFAULT="$(cd "$HERE/../.." && pwd)"
PKGS=(pytest pytest-xdist numpy fastapi httpx uvicorn websockets psutil paho-mqtt pyyaml python-multipart)

MODE="${1:-}"; [ $# -gt 0 ] && shift
SRC="$REPO_DEFAULT"; OUT=""; WORKERS=6; FLOOR=""; KNOWN=""; LANE=""; NET=isolated; KEEP=0; ALLOW_LOCKED=0
REVAMP="${FLEET_REVAMP_DIR:-$HOME/artifacts/fleet-monitor-revamp}"
STATUSLINE="${SUITE_MAIN_STATUSLINE:-$HOME/Documents/GitHub/gestalt/claude-tree/hooks/statusline.sh}"
LIGHT="${SUITE_LIGHT_LANE:-$HOME/artifacts/sim2real-fusion/msi_seat_light.sh}"
START_LOAD=8; MAX_LOAD=16; WAIT_MAX=1800; EXTRA=()
# WF-101 (round 14): one suite run at a time per user. Four lanes running suites side by side took 1723-1748 s each instead of
# 265-380 s, and two aborted on the load guard. A second run waits on this lock (up to --wait-max) instead of contending.
SUITE_LOCK="${SUITE_LOCK:-${XDG_CACHE_HOME:-$HOME/.cache}/gestalt/suite-parallel.lock}"
usage() { sed -n '2,/^set -u/p' "$0" | sed '$d; s/^# \{0,1\}//' >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --src) SRC="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --workers) WORKERS="$2"; shift 2 ;;
    --floor) FLOOR="$2"; shift 2 ;;
    --known) KNOWN="$2"; shift 2 ;;
    --lane) LANE="$2"; shift 2 ;;
    --net) NET="$2"; shift 2 ;;
    --revamp) REVAMP="$2"; shift 2 ;;
    --statusline) STATUSLINE="$2"; shift 2 ;;
    --start-load) START_LOAD="$2"; shift 2 ;;
    --max-load) MAX_LOAD="$2"; shift 2 ;;
    --wait-max) WAIT_MAX="$2"; shift 2 ;;
    --keep) KEEP=1; shift ;;
    --allow-locked) ALLOW_LOCKED=1; shift ;;
    --) shift; EXTRA=("$@"); break ;;
    -h|--help) usage ;;
    *) echo "suite-parallel: unknown argument $1" >&2; usage ;;
  esac
done
case "$MODE" in a|b|seq|inner) ;; *) usage ;; esac
case "$NET" in isolated|host) ;; *) usage ;; esac
[[ "$WORKERS" =~ ^[1-6]$ ]] || { echo "suite-parallel: --workers must be 1 to 6 (the hub cap)" >&2; exit 2; }
[ -n "$LANE" ] || { [ -x "$LIGHT" ] && LANE=light || LANE=none; }
SRC="$(cd "$SRC" && pwd)" || exit 2
SHA="$(git -C "$SRC" rev-parse HEAD 2>/dev/null || echo nogit)"
DIRTY=""; [ -n "$(git -C "$SRC" status --porcelain --untracked-files=no 2>/dev/null)" ] && DIRTY="+dirty"
TS="$(date +%Y%m%d-%H%M%S)"
[ -n "$OUT" ] || OUT="${TMPDIR:-/tmp}/suite-parallel/${SHA:0:8}-$MODE-$TS"
mkdir -p "$OUT" || exit 2
OUT="$(cd "$OUT" && pwd)"
[ -n "$KNOWN" ] || KNOWN="$SRC/tools/ci/suite-known-failures.txt"
FLOOR="${FLOOR:-0}"
RESULT="$OUT/result.txt"
CHAIN_NOTE=""

line() {  # line VERDICT key=value... : the one result line, also kept in result.txt
  local v="$1"; shift
  printf 'SUITE %s %s sha=%s%s %s out=%s\n' "$MODE" "$v" "${SHA:0:8}" "$DIRTY" "$*" "$OUT" | tee "$RESULT"
}
blocked() { line BLOCKED "reason=$1"; exit 2; }
cleanup_tree() { [ "$KEEP" = 1 ] || rm -rf "$OUT/tree"; }

# The tripwire and the namespace's pid-1 script (inner.sh), which seals the mounts and execs stage2.sh. One function, so
# the "inner" mode writes the very script a run uses and tests/test_r15_security.py runs it (V3, round 15: a test that only
# ran seal-mounts.sh stayed green with the runner's call to it deleted).
write_seal_scripts() {
cat > "$OUT/tripwire" <<EOF
#!/bin/bash
# suite-parallel tripwire: a real network client is never run by a test.
{
  printf '%s TRIPWIRE %s %s\n' "\$(date +%T)" "\$(basename "\$0")" "\$*"
  printf '  test=%s\n' "\${PYTEST_CURRENT_TEST:-?}"
  p=\$\$
  for _ in 1 2 3 4 5 6; do
    p=\$(awk '{print \$4}' /proc/\$p/stat 2>/dev/null) || break
    { [ -z "\$p" ] || [ "\$p" -le 1 ]; } && break
    printf '  parent %s: %s\n' "\$p" "\$(tr '\0' ' ' < /proc/\$p/cmdline | cut -c1-240)"
  done
} >> "$OUT/tripwire.log"
echo "suite-parallel tripwire: \$(basename "\$0") is blocked in this suite run" >&2
exit 99
EOF
chmod +x "$OUT/tripwire"; : > "$OUT/tripwire.log"
{
  echo '#!/bin/bash'
  echo '# pid 1 of the run namespace, as root of a private user namespace: seal, then drop back to the real uid.'
  [ "$NET" = isolated ] && echo 'ip link set lo up || exit 96'
  # Round 14 (edge E3, EDGE-109, R10-S2): the host's tmux, inbox, WSL interop and docker sockets are masked here.
  # The runner's own copy seals a tree from before the script existed.
  SEAL="$OUT/tree/tools/ci/seal-mounts.sh"; [ -f "$SEAL" ] || SEAL="$(dirname "$(readlink -f "$0")")/seal-mounts.sh"
  echo "/bin/bash $(printf %q "$SEAL") $(id -u) || exit 98"
  for b in ssh scp sftp ssh-keyscan; do
    [ -e "/usr/bin/$b" ] && echo "mount --bind $(printf %q "$OUT/tripwire") /usr/bin/$b || exit 97"
  done
  echo "exec unshare --map-user=$(id -u) --map-group=$(id -g) /bin/bash $(printf %q "$OUT/stage2.sh")"
} > "$OUT/inner.sh"
}

# "inner": write only $OUT/tripwire and $OUT/inner.sh and exit 0. No tree, no pytest, no lock (tests/test_r15_security.py).
if [ "$MODE" = inner ]; then
  write_seal_scripts && exit 0; exit 2
fi

# --- 1. The tree ---------------------------------------------------------------------------------------------------------
if [ "$ALLOW_LOCKED" = 0 ] && head -qc 10 "$SRC"/knowledge/*.md 2>/dev/null | grep -q GITCRYPT; then
  blocked "locked-tree(knowledge/ is ciphertext; corpus tests would skip; pass --allow-locked for a CI-like run)"
fi
rsync -a --delete --exclude .git --exclude .search --exclude node_modules/.cache "$SRC/" "$OUT/tree/" || blocked rsync
# The tree gets its own git repo before any patch. git apply run from a subdirectory of another repo (an --out under
# ~/artifacts, which is a repo) skips every path of a git-format patch with "Skipped patch" and returns 0 (round 10 merge).
(cd "$OUT/tree" && git init -q) || blocked scratch-git
# The scratch repo borrows the source's objects (alternates, nothing is copied) and starts at the source HEAD, so a test
# that needs history (a rollback guard reading an old commit, `git cat-file -e <sha>`) runs instead of skipping with
# "is not in this clone" (INC-101, I10-1, L10-5). The run's own commit below then has the source HEAD as its parent.
SRC_OBJS="$(git -C "$SRC" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)/objects"
if [ "$SHA" != nogit ] && [ -d "$SRC_OBJS" ]; then
  printf '%s\n' "$SRC_OBJS" > "$OUT/tree/.git/objects/info/alternates" \
    && git -C "$OUT/tree" update-ref refs/heads/suite "$SHA" && git -C "$OUT/tree" symbolic-ref HEAD refs/heads/suite \
    || blocked scratch-git-history
fi
if [ "$MODE" = b ]; then
  ROLLOUT="$REVAMP/ROLLOUT.md"
  [ -f "$ROLLOUT" ] || blocked "no-rollout($ROLLOUT)"
  [ -f "$STATUSLINE" ] || blocked "no-main-statusline($STATUSLINE)"
  cp "$STATUSLINE" "$OUT/tree/claude-tree/hooks/statusline.sh" || blocked statusline-copy
  # The numbered list under "## Hook patch order": each item names `vet/<patch>` and its sha256, in apply order.
  mapfile -t CHAIN < <(awk '/^## /{on=($0 ~ /^## Hook patch order/); next} on && /^[0-9]+\. /' "$ROLLOUT" \
    | sed -n 's/^[0-9]*\. `\(vet\/[^`]*\.\(diff\|patch\)\)`.*sha256 \([0-9a-f]\{64\}\).*/\1 \3/p')
  [ "${#CHAIN[@]}" -gt 0 ] || blocked "no-chain-in-rollout"
  : > "$OUT/chain.txt"
  for item in "${CHAIN[@]}"; do
    rel="${item% *}"; want="${item#* }"; f="$REVAMP/$rel"
    [ -f "$f" ] || blocked "missing-patch($rel)"
    got="$(sha256sum "$f" | cut -d' ' -f1)"
    [ "$got" = "$want" ] || blocked "patch-sha-mismatch($rel: ROLLOUT says ${want:0:12}, file is ${got:0:12})"
  done
  # DEPLOY-005: the longest leading part of the chain the tree already holds. Reverse-apply items k-1 .. 0 in a probe repo
  # that holds only the files the chain touches; the largest k where every reverse apply succeeds is in the tree.
  probe="$OUT/chain-probe"; INTREE=0; HELD_AT=""
  mapfile -t TOUCHED < <(for item in "${CHAIN[@]}"; do sed -n 's#^diff --git a/\([^ ]*\) b/.*#\1#p' "$REVAMP/${item% *}"; done | sort -u)
  # probe_fill [rev]: a fresh probe repo that holds the touched files, from the tree or from rev.
  probe_fill() {
    rm -rf "$probe"; mkdir -p "$probe" && git -C "$probe" init -q || blocked scratch-git
    for t in "${TOUCHED[@]}"; do
      if [ -n "${1:-}" ]; then git -C "$SRC" cat-file -e "$1:$t" 2>/dev/null || continue
        mkdir -p "$probe/$(dirname "$t")"; git -C "$SRC" show "$1:$t" > "$probe/$t" || return 1
      elif [ -f "$OUT/tree/$t" ]; then mkdir -p "$probe/$(dirname "$t")"; cp -p "$OUT/tree/$t" "$probe/$t"; fi
    done
  }
  # chain_held <k> [rev]: 0 when chain items k-1 .. 0 reverse in order on the touched files, from the tree or from rev.
  chain_held() {
    probe_fill "${2:-}" || return 1
    for (( i=$1-1; i>=0; i-- )); do (cd "$probe" && git apply -R "$REVAMP/${CHAIN[$i]% *}") >/dev/null 2>&1 || return 1; done
  }
  # forward_hunks [rev]: one line "<patch>#<n>" per chain hunk whose pre-image is back, so it would apply forward again.
  # Each patch is cut into one file per hunk (its file header kept), and each hunk is checked alone.
  forward_hunks() {
    probe_fill "${1:-}" || return 1
    local item rel h
    for item in "${CHAIN[@]}"; do
      rel="${item% *}"; rm -rf "$probe.hunks"; mkdir -p "$probe.hunks"
      awk -v d="$probe.hunks" '/^diff --git/{hdr=$0 "\n"; inh=1; next} inh && !/^@@/{hdr=hdr $0 "\n"; next}
        /^@@/{inh=0; f=sprintf("%s/%04d.diff", d, n++); printf "%s", hdr > f} !inh && n>0{print > f}' "$REVAMP/$rel"
      for h in "$probe.hunks"/*.diff; do
        [ -f "$h" ] || continue
        (cd "$probe" && git apply --check "$h") >/dev/null 2>&1 && echo "${rel##*/}#$((10#$(basename "$h" .diff)))"
      done
    done
    rm -rf "$probe.hunks"
  }
  for (( k=${#CHAIN[@]}; k>0; k-- )); do chain_held "$k" && { INTREE=$k; break; }; done
  # Decision 5 (round 15): once the whole chain is committed, later rounds edit the hooks in place, so a later edit of a
  # line the chain touched stops the reverse on the tree. The chain still counts as in the tree when an ancestor commit
  # that touched those files holds all of it and the tree itself reverts none of its hunks (R16V-008, round 17). A hunk
  # counts as reverted when it would apply forward on the tree and not on that commit. A deliberate revert is named in the
  # tree's tools/ci/chain-reverted.txt as "<patch>#<n> <reason>"; any other one blocks the run.
  if [ "$INTREE" -lt "${#CHAIN[@]}" ] && [ "$SHA" != nogit ]; then
    for rev in $(git -C "$SRC" log --format=%H -n 60 HEAD -- "${TOUCHED[@]}" 2>/dev/null); do
      chain_held "${#CHAIN[@]}" "$rev" && { HELD_AT=$rev; break; }
    done
    if [ -n "$HELD_AT" ]; then
      waived="$OUT/chain-waived.txt"
      sed -n 's/^\([A-Za-z0-9][A-Za-z0-9._-]*#[0-9][0-9]*\)[[:space:]].*/\1/p' "$OUT/tree/tools/ci/chain-reverted.txt" 2>/dev/null \
        | sort -u > "$waived"
      # R17M-034: each probe writes a file and its own status is checked, so a failed probe never reads as an empty set.
      forward_hunks "$HELD_AT" > "$OUT/chain-fwd-rev.txt" || blocked chain-probe
      forward_hunks > "$OUT/chain-fwd-tree.txt" || blocked chain-probe
      at_rev="$(sort -u "$OUT/chain-fwd-rev.txt")"
      at_tree="$(sort -u "$OUT/chain-fwd-tree.txt")"
      reverted="$(comm -13 <(printf '%s\n' "$at_rev" | sed '/^$/d') <(printf '%s\n' "$at_tree" | sed '/^$/d') | comm -23 - "$waived")"
      [ -z "$reverted" ] || blocked "chain-hunk-reverted(${reverted//$'\n'/,}, held at ${HELD_AT:0:8})"
      INTREE=${#CHAIN[@]}
    fi
  fi
  rm -rf "$probe"
  for (( i=0; i<INTREE; i++ )); do echo "in-tree ${CHAIN[$i]% *} (the tree already holds it${HELD_AT:+ since ${HELD_AT:0:8}, hooks edited in place after}, not applied)" >> "$OUT/chain.txt"; done
  for item in "${CHAIN[@]:$INTREE}"; do
    rel="${item% *}"; f="$REVAMP/$rel"; got="${item#* }"
    (cd "$OUT/tree" && git apply --check "$f" && git apply -v "$f") >>"$OUT/chain.txt" 2>&1 || blocked "patch-does-not-apply($rel)"
    # Proof it landed: a skipped path prints "Skipped patch" and leaves the reverse check failing.
    grep -q '^Skipped patch' "$OUT/chain.txt" && blocked "patch-skipped($rel)"
    (cd "$OUT/tree" && git apply --reverse --check "$f") >>"$OUT/chain.txt" 2>&1 || blocked "patch-not-applied($rel)"
    echo "applied $rel $got" >> "$OUT/chain.txt"
  done
  CHAIN_NOTE="chain=in-tree:$INTREE,applied:$(( ${#CHAIN[@]} - INTREE ))"
fi
# A private repo, so tests that read git state see a clean tree, and the helper trusts its tracked fleet-seat-keys.
(cd "$OUT/tree" && git add -A && git -c user.name=suite -c user.email=suite@localhost -c commit.gpgsign=false \
  commit -q --allow-empty -m "suite-parallel $MODE ${SHA:0:8}") >/dev/null 2>&1 || blocked scratch-git

# --- 2. The sealed run ---------------------------------------------------------------------------------------------------
if ! unshare -rm --pid --fork --mount-proc true 2>/dev/null; then blocked "no-user-namespaces(unshare -rm --pid failed)"; fi
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null || blocked no-uv
WITH=(); for p in "${PKGS[@]}"; do WITH+=(--with "$p"); done
# Fill uv's cache with the network still up, so the isolated run resolves the same environment offline.
(cd "$OUT/tree" && uv run -q "${WITH[@]}" python -c 'import xdist, pytest' ) >"$OUT/uv-warm.log" 2>&1 || blocked "uv-env(see uv-warm.log)"

write_seal_scripts

if [ "$MODE" = seq ]; then DIST=(-p no:xdist); else DIST=(-n "$WORKERS" --dist load --max-worker-restart=2); fi
PYARGS=(-q -p no:cacheprovider -rfEs "${DIST[@]}" --junitxml="$OUT/junit.xml")
if [ "${#EXTRA[@]}" -gt 0 ]; then PYARGS+=("${EXTRA[@]}"); else PYARGS+=(tests); fi
OFFLINE=""; [ "$NET" = isolated ] && OFFLINE="export UV_OFFLINE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1"
{
  echo '#!/bin/bash'
  echo "cd $(printf %q "$OUT/tree") || exit 95"
  echo "export PATH=$(printf %q "$PATH") FLEET_MQTT_PUB=/bin/true; $OFFLINE"
  OWNERS=""; [ -f "$OUT/tree/tests/skip-owners.txt" ] && OWNERS="GESTALT_SKIP_OWNERS=suite:tests/skip-owners.txt "
  printf 'env -u TMUX -u TMUX_PANE GESTALT_ALL_PACKAGES=1 %snice -n 15 uv run -q' "$OWNERS"; printf ' %q' "${WITH[@]}" pytest "${PYARGS[@]}"; echo
  echo 'rc=$?'
  echo "echo \$rc > $(printf %q "$OUT/rc")"
  # Survivors: every live process in this pid namespace but pid 1, this shell (pid 1 after the execs) and the scan itself.
  # The glob is expanded before any subshell starts, so the scan's own children are not in it.
  echo ': > '"$(printf %q "$OUT/survivors.txt")"
  echo 'for d in /proc/[0-9]*; do p=${d#/proc/}; [ "$p" = 1 ] && continue; [ "$p" = "$BASHPID" ] && continue'
  echo '  read -r st < "$d/stat" 2>/dev/null || continue; s=${st##*) }; s=${s%% *}; [ "$s" = Z ] && continue'
  echo '  printf "%s %s\n" "$p" "$(tr "\0" " " < "$d/cmdline" 2>/dev/null | cut -c1-300)" >> '"$(printf %q "$OUT/survivors.txt")"
  echo 'done'
  echo 'exit $rc'
} > "$OUT/stage2.sh"
chmod +x "$OUT/inner.sh" "$OUT/stage2.sh"
# -C: a private cgroup namespace. The light lane runs the job in a transient systemd scope, and since round 10 fleet-seat-keys
# refuses a caller in a transient unit, so every test of the helper failed under the lane. Inside, the cgroup reads "0::/",
# as for Phi at a terminal.
NSFLAGS=(-rmC --pid --fork --mount-proc); [ "$NET" = isolated ] && NSFLAGS+=(-n)
RUN=(unshare "${NSFLAGS[@]}" /bin/bash "$OUT/inner.sh")
[ "$LANE" = light ] && RUN=("$LIGHT" "${RUN[@]}")

# One run at a time (WF-101): wait for the user-wide suite lock, then for the load. The lock fd is inherited by the run.
mkdir -p "$(dirname "$SUITE_LOCK")" && exec 9>>"$SUITE_LOCK" || blocked "suite-lock-unwritable($SUITE_LOCK)"
if ! flock -n 9; then
  echo "suite-parallel: another suite run holds $SUITE_LOCK; waiting up to ${WAIT_MAX}s" >&2
  flock -w "$WAIT_MAX" 9 || blocked "suite-lock-busy(another run held $SUITE_LOCK for ${WAIT_MAX}s)"
fi
# Start only below the start load.
waited=0
until awk -v l="$(cut -d' ' -f1 /proc/loadavg)" -v m="$START_LOAD" 'BEGIN{exit !(l<m)}'; do
  [ "$waited" -ge "$WAIT_MAX" ] && blocked "load-never-below-$START_LOAD(waited ${WAIT_MAX}s)"
  sleep 15; waited=$((waited + 15))
done
start=$(date +%s); maxload=0; aborted=""
setsid "${RUN[@]}" >"$OUT/run.log" 2>&1 < /dev/null & pid=$!
while kill -0 "$pid" 2>/dev/null; do
  l=$(cut -d' ' -f1 /proc/loadavg)
  awk -v l="$l" -v m="$maxload" 'BEGIN{exit !(l>m)}' && maxload=$l
  if awk -v l="$l" -v m="$MAX_LOAD" 'BEGIN{exit !(l>m)}'; then
    aborted="load-$l"; kill -TERM -- "-$pid" 2>/dev/null; sleep 5; kill -KILL -- "-$pid" 2>/dev/null; break
  fi
  sleep 5
done
wait "$pid"; lane_rc=$?
wall=$(( $(date +%s) - start ))
rc="$(cat "$OUT/rc" 2>/dev/null || echo "$lane_rc")"

# --- 3. The verdict ------------------------------------------------------------------------------------------------------
summary="$(grep -E '^=*\s*[0-9]+ (passed|failed|error)|^[0-9]+ (passed|failed|error)| in [0-9.]+s' "$OUT/run.log" | tail -1)"
count() { grep -oE "[0-9]+ $1\b" <<<"$summary" | head -1 | cut -d' ' -f1; }
passed=$(count passed); failed=$(count failed); errors=$(count 'errors?'); skipped=$(count skipped); xfailed=$(count xfailed); xpassed=$(count xpassed)
total=$(( ${passed:-0} + ${failed:-0} + ${errors:-0} + ${skipped:-0} + ${xfailed:-0} + ${xpassed:-0} ))
nodedown=$(grep -cE 'node down|replacing crashed worker|crashed while running' "$OUT/run.log")
escapes=$(grep -c ' TRIPWIRE ' "$OUT/tripwire.log")
survivors=$(grep -c . "$OUT/survivors.txt" 2>/dev/null); survivors=${survivors:-0}
grep -E '^(FAILED|ERROR) ' "$OUT/run.log" | sed -E 's/^(FAILED|ERROR) //; s/ - .*//' | sort -u > "$OUT/failures.txt"
unknown="$( { grep -vE '^\s*(#|$)' "$KNOWN" 2>/dev/null | sed 's/\s*#.*//; s/\s*$//' | sort -u; } | comm -23 "$OUT/failures.txt" - )"
printf '%s\n' "$unknown" | grep . > "$OUT/unknown-failures.txt"
n_unknown=$(grep -c . "$OUT/unknown-failures.txt")
# A known-failure line whose test ran and passed is stale (SB10-2, R13V-030): it would let a later regression of that test
# read KNOWN. The junit report names every test that ran; a listed id that ran with no failure, error or skip is stale.
grep -vE '^\s*(#|$)' "$KNOWN" 2>/dev/null | sed 's/\s*#.*//; s/\s*$//' | sort -u > "$OUT/known-ids.txt"
python3 - "$OUT/junit.xml" "$OUT/known-ids.txt" "$OUT/tree" > "$OUT/stale-known.txt" 2>/dev/null <<'PYEOF'
import sys, xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
except (OSError, ET.ParseError):
    sys.exit(0)
known = {l.strip() for l in open(sys.argv[2]) if l.strip()}
import os


def node_id(cls, name):
    """R15M-031: junit's classname is the module path, then any test classes (tests.test_x.TestY). The module is the
    longest dotted prefix that is a .py file in the run's tree (not in the caller's folder, round 21), and the rest are classes: tests/test_x.py::TestY::name."""
    parts = cls.split(".")
    for i in range(len(parts), 0, -1):
        if os.path.isfile(os.path.join(sys.argv[3], *parts[:i]) + ".py"):
            return "::".join(["/".join(parts[:i]) + ".py", *parts[i:], name])
    return cls.replace(".", "/") + ".py::" + name


for tc in root.iter("testcase"):
    nodeid = node_id(tc.get("classname", ""), tc.get("name", ""))
    if nodeid in known and not any(c.tag in ("failure", "error", "skipped") for c in tc):
        print(nodeid)
PYEOF
n_stale=$(grep -c . "$OUT/stale-known.txt" 2>/dev/null); n_stale=${n_stale:-0}

# The tests of the base commit that this run did not hold. An explicit file or -k runs a part of the suite, so nothing is compared.
n_gone=0
BASE="$(git -C "$SRC" merge-base HEAD origin/main 2>/dev/null)"
[ "$BASE" != "$SHA" ] || BASE="$(git -C "$SRC" rev-parse -q --verify HEAD^ 2>/dev/null)"
if [ "${#EXTRA[@]}" = 0 ] && [ -n "$BASE" ] && [ -f "$SRC/tools/ci/test_ids.py" ] && [ -s "$OUT/junit.xml" ]; then
  uv run -q --no-project "${WITH[@]}" python "$SRC/tools/ci/test_ids.py" --repo "$SRC" --base "$BASE" --ran "$OUT/junit.xml" > "$OUT/test-ids.txt" 2>&1; n_gone=$?
fi

why=()
[ -n "$aborted" ] && why+=("aborted-$aborted")
[ "$rc" = 124 ] && why+=("timeout(light lane 15 min)")
[ "$rc" = 137 ] && why+=("killed(memory cap?)")
[ -z "$summary" ] && why+=("no-pytest-summary")
[ "$nodedown" -gt 0 ] && why+=("worker-down=$nodedown")
[ "$escapes" -gt 0 ] && why+=("escapes=$escapes(tripwire.log)")
[ "$survivors" -gt 0 ] && why+=("survivors=$survivors(survivors.txt)")
[ "$total" -lt "$FLOOR" ] && why+=("count-below-floor($total<$FLOOR)")
case "$n_gone" in 0) ;; 1) why+=("tests-gone(test-ids.txt)") ;; *) why+=("tests-not-compared(test-ids.txt)") ;; esac
n_skip=$(grep -c '^SKIP WITHOUT OWNER ' "$OUT/run.log")
[ "$n_skip" -gt 0 ] && why+=("skips-without-owner=$n_skip(run.log)")
[ "$n_stale" -gt 0 ] && why+=("stale-known=$n_stale(stale-known.txt: delete the line, the test passes)")
case "$rc" in 0) ;; 1) [ "$n_unknown" -gt 0 ] && why+=("unknown-failures=$n_unknown(unknown-failures.txt)") ;; *) why+=("pytest-rc=$rc") ;; esac
verdict=GREEN; code=0
if [ "${#why[@]}" -gt 0 ]; then verdict=RED; code=1
elif [ "$rc" = 1 ]; then verdict=KNOWN; code=3; fi
cleanup_tree
reason=""; [ "${#why[@]}" -gt 0 ] && reason="reason=$(IFS=,; echo "${why[*]}")"
line "$verdict" "wall=${wall}s passed=${passed:-0} failed=${failed:-0} errors=${errors:-0} skipped=${skipped:-0} xfailed=${xfailed:-0}" \
  "xpassed=${xpassed:-0} total=$total floor=$FLOOR known-failures=$(( $(grep -c . "$OUT/failures.txt") - n_unknown )) workers-down=$nodedown" \
  "escapes=$escapes survivors=$survivors maxload=$maxload net=$NET lane=$LANE${CHAIN_NOTE:+ $CHAIN_NOTE} $reason"
exit "$code"
