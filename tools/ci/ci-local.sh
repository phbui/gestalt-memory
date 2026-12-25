#!/usr/bin/env bash
# ci-local.sh: run .github/workflows/ci.yaml's jobs here, in a fresh checkout, fresh HOME and fresh venv, with only the packages
# CI installs (tools/ci/ci_local.py has the detail). PR #6 passed every local gate and failed on GitHub, run 49494837465.
#
# Usage: tools/ci/ci-local.sh [--fast | --with-unit --with-export] [ci_local.py args...]
#   --fast   every job but unit, ui, export and ci-ok (secrets, skill-evals, shell, fresh-clone-smoke), about a minute. The pre-push runs it.
#   --with-export  the --fast jobs plus export, the public export with its test suite (about four minutes). The pre-push runs it when
#            a push changes a file that can ship (round 21, V5). It combines with --with-unit. On the hub it runs in the light lane.
#   --with-unit  the --fast jobs plus unit (no ui, no ci-ok). The pre-push runs it when a push changes claude-tree/, knowledge/
#            or a Markdown file, which tests read (R13V-004). On the hub it runs in the light lane.
#   (none)   every job. On the hub it runs in the light lane (3 GB, 15 min), as every hub test run does.
# A run that holds unit and also ui or export takes two lane slots, unit and the short jobs first: on 2026-12-23 unit alone took
# 12:36 of the 15 minutes. ci-ok is judged in the second slot, which is told what passed in the first.
# Examples: tools/ci/ci-local.sh            tools/ci/ci-local.sh --jobs unit --rev origin/main            tools/ci/ci-local.sh --list
# Exit: 0 GREEN, 1 RED, 2 usage.
set -u
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null 2>&1 || { echo "ci-local: uv is required (it builds the fresh venvs)" >&2; exit 2; }
ARGS=(); JOBS=""; REST=()
FAST=0; WITH_UNIT=0; WITH_EXPORT=0
for a in "$@"; do
  case "$a" in --fast) FAST=1 ;; --with-unit) WITH_UNIT=1 ;; --with-export) WITH_EXPORT=1 ;; *) ARGS+=("$a") ;; esac
done
DRIVER=(uv run -q --no-project --with pyyaml python3 "$HERE/ci_local.py")
if [ "$FAST$WITH_UNIT$WITH_EXPORT" != 000 ]; then
  SKIP='ui|ci-ok'
  [ "$WITH_UNIT" = 1 ] || SKIP="$SKIP|unit"
  [ "$WITH_EXPORT" = 1 ] || SKIP="$SKIP|export"
  JOBS="$("${DRIVER[@]}" --list | grep -vxE "$SKIP" | paste -sd, -)"
  REST=("${ARGS[@]}"); ARGS=(--jobs "$JOBS" "${ARGS[@]}")
  [ "$WITH_UNIT$WITH_EXPORT" = 00 ] || FAST=0  # the two test suites go through the lane
fi
LIGHT="${CI_LOCAL_LANE:-$HOME/artifacts/sim2real-fusion/msi_seat_light.sh}"
case " ${ARGS[*]-} " in *" --list "*|*" --plan "*|*" -h "*|*" --help "*) LIGHT="" ;; esac
if [ -n "$LIGHT" ] && [ -x "$LIGHT" ] && [ "$FAST" = 0 ] && [ -z "${CI_LOCAL_IN_LANE:-}" ]; then
  export CI_LOCAL_IN_LANE=1
  case " ${ARGS[*]-} " in *" --jobs"*) ;; *) REST=("${ARGS[@]}"); JOBS="$("${DRIVER[@]}" --list | paste -sd, -)" ;; esac
  LONG="$(tr , '\n' <<<"$JOBS" | grep -xE 'ui|export|ci-ok' | paste -sd, -)"
  case ",$JOBS," in
    *,unit,*) if [ -n "$LONG" ]; then
      SHORT="$(tr , '\n' <<<"$JOBS" | grep -vxE 'ui|export|ci-ok' | paste -sd, -)"
      "$LIGHT" "${DRIVER[@]}" --jobs "$SHORT" "${REST[@]}"; one=$?
      [ $one = 0 ] || SHORT=""
      "$LIGHT" "${DRIVER[@]}" --jobs "$LONG" --passed "$SHORT" "${REST[@]}"; two=$?
      [ $one = 0 ] && exit $two
      exit $one
    fi ;;
  esac
  exec "$LIGHT" "${DRIVER[@]}" "${ARGS[@]}"
fi
exec "${DRIVER[@]}" "${ARGS[@]}"
