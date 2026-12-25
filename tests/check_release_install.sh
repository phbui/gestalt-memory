#!/usr/bin/env bash
# Install one exact version the way a user gets it, and run the sample search with it.
#   bash tests/check_release_install.sh none|testpypi|pypi <version>
# none installs the wheel in ./dist. The two indexes can need a few minutes to show a new version, so the install is tried for WAIT_S seconds.
# From TestPyPI only our own file is fetched. Its dependency comes from PyPI, because anybody can put a package called mcp on TestPyPI.
set -euo pipefail
index=$1 version=$2 wait_s=${WAIT_S:-300}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export HOME="$work/home"
mkdir -p "$HOME" "$work/dl"
uv venv --quiet "$work/env"
py="$work/env/bin/python"

fetch() {
  case "$index" in
    none) uv pip install --quiet --python "$py" dist/*.whl ;;
    testpypi)
      uv run --quiet --no-project --with pip python -m pip download --quiet --no-deps --no-cache-dir \
        --index-url https://test.pypi.org/simple/ -d "$work/dl" "gestalt-memory==$version" &&
        uv pip install --quiet --python "$py" "$work"/dl/*.whl ;;
    pypi) uv pip install --quiet --refresh --python "$py" "gestalt-memory==$version" ;;
    *) echo "unknown index: $index" >&2; exit 2 ;;
  esac
}

until fetch; do
  if [ "$index" = none ] || [ "$SECONDS" -ge "$wait_s" ]; then
    echo "gestalt-memory $version could not be installed from: $index" >&2
    exit 1
  fi
  sleep 10
done

got=$("$work/env/bin/gestalt-memory" --version)
[ "$got" = "gestalt-memory $version" ] || { echo "installed '$got', expected 'gestalt-memory $version'" >&2; exit 1; }
"$work/env/bin/gestalt-memory" search --sample -n 1 "why use ranks instead of scores" > "$work/out"
cat "$work/out"
grep -qF "1. sample-rank-fusion.md > Why ranks and not scores" "$work/out"
echo "OK: gestalt-memory $version from $index"
