#!/usr/bin/env bash
# ci-local.sh: run .github/workflows/ci.yaml's jobs here, in a fresh checkout, fresh HOME and fresh venv, with only the packages
# CI installs (tools/ci/ci_local.py has the detail). PR #6 passed every local gate and failed on GitHub, run 49494837465.
#
# Usage: tools/ci/ci-local.sh [--fast [--with-notes] | --with-unit --with-export] [ci_local.py args...]
#   --fast   the small checks and fast-tier: every test file that tests/slow-tier.txt does not name, sealed, on 4 workers. fast-tier is
#            not a job of ci.yaml. Every other job is slow and runs on GitHub (2026-12-24). The pre-push runs this mode, outside the lane.
#   --fast --with-notes  the same plus the slow files that read knowledge/, personal/ or the indices. GitHub never starts for a push that
#            changes only those, so the pre-push runs this mode for it.
#   --with-unit --with-export  the small checks, unit-1, unit-2, coverage, patterns and export with its suite (no ui, no ci-ok). The
#            pre-push runs it for code pushed straight to main. Each flag also works alone. On the hub they run in the light lane.
#   (none)   every job. On the hub it runs in the light lane (3 GB, 15 min), as every hub test run does.
# A run that holds the unit parts takes a lane slot for each, because the whole suite took 874 s of a slot's 900 on 2026-12-24: unit-1
# with the short jobs, unit-2 with patterns and the combined coverage, then ui, export and ci-ok. Each slot is told what passed before
# it, and the slots share one artifacts folder for the coverage data.
# Examples: tools/ci/ci-local.sh            tools/ci/ci-local.sh --jobs unit-1 --rev origin/main            tools/ci/ci-local.sh --list
# Exit: 0 GREEN, 1 RED, 2 usage.
set -u
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null 2>&1 || { echo "ci-local: uv is required (it builds the fresh venvs)" >&2; exit 2; }
ARGS=(); JOBS=""; REST=()
FAST=0; WITH_UNIT=0; WITH_EXPORT=0; TESTS=fast-tier
for a in "$@"; do
  case "$a" in --fast) FAST=1 ;; --with-unit) WITH_UNIT=1 ;; --with-export) WITH_EXPORT=1 ;; --with-notes) TESTS=fast-tier-notes ;; *) ARGS+=("$a") ;; esac
done
DRIVER=(uv run -q --no-project --with pyyaml python3 "$HERE/ci_local.py")
if [ "$FAST$WITH_UNIT$WITH_EXPORT" != 000 ]; then
  SKIP='ui|ci-ok'
  [ "$WITH_UNIT" = 1 ] || SKIP="$SKIP|unit-[0-9]|coverage|patterns"
  [ "$WITH_EXPORT" = 1 ] || SKIP="$SKIP|export"
  JOBS="$("${DRIVER[@]}" --list | grep -vxE "$SKIP" | paste -sd, -)"
  # The public export has no unit_parts.py and no slow list.
  [ "$WITH_UNIT$WITH_EXPORT" != 00 ] || [ ! -f "$HERE/unit_parts.py" ] || JOBS="$TESTS,$JOBS"
  REST=("${ARGS[@]}"); ARGS=(--jobs "$JOBS" "${ARGS[@]}")
  [ "$WITH_UNIT$WITH_EXPORT" = 00 ] || FAST=0  # the two test suites go through the lane
fi
LIGHT="${CI_LOCAL_LANE:-$HOME/artifacts/sim2real-fusion/msi_seat_light.sh}"
case " ${ARGS[*]-} " in *" --list "*|*" --plan "*|*" -h "*|*" --help "*) LIGHT="" ;; esac
if [ -n "$LIGHT" ] && [ -x "$LIGHT" ] && [ "$FAST" = 0 ] && [ -z "${CI_LOCAL_IN_LANE:-}" ]; then
  export CI_LOCAL_IN_LANE=1
  case " ${ARGS[*]-} " in *" --jobs"*) ;; *) REST=("${ARGS[@]}"); JOBS="$("${DRIVER[@]}" --list | paste -sd, -)" ;; esac
  case ",$JOBS," in
    *,unit-1,*)
      SLOT2='unit-2|patterns|coverage'; SLOT3='ui|export|ci-ok'
      PASSED=""; RC=0; STORE="$(mktemp -d "${TMPDIR:-/tmp}/ci-local-artifacts.XXXXXX")" || exit 1
      trap 'rm -rf "$STORE"' EXIT
      for slot in "$(tr , '\n' <<<"$JOBS" | grep -vxE "$SLOT2|$SLOT3" | paste -sd, -)" \
                  "$(tr , '\n' <<<"$JOBS" | grep -xE "$SLOT2" | paste -sd, -)" \
                  "$(tr , '\n' <<<"$JOBS" | grep -xE "$SLOT3" | paste -sd, -)"; do
        [ -n "$slot" ] || continue
        "$LIGHT" "${DRIVER[@]}" --jobs "$slot" --passed "$PASSED" --artifacts "$STORE" "${REST[@]}"; one=$?
        if [ $one = 0 ]; then PASSED="${PASSED:+$PASSED,}$slot"; elif [ $RC = 0 ]; then RC=$one; fi
      done
      exit $RC ;;
  esac
  exec "$LIGHT" "${DRIVER[@]}" "${ARGS[@]}"
fi
exec "${DRIVER[@]}" "${ARGS[@]}"
