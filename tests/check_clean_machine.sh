#!/usr/bin/env bash
# Install the wheel in a container that holds nothing but Python, then search with no network and with the notes mounted read-only.
#   bash tests/check_clean_machine.sh dist
# It fails when the install pulls in a heavy package or grows past 60 MB, when a search needs the network, when a result is wrong, or when
# the command leaves a ~/.claude folder.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
dist=$(cd "$1" && pwd)
image=${IMAGE:-python:3.12-slim}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/env"
cp -r "$here/fixtures/notes" "$work/notes"
# Written here, because the public tree holds no .env and no text file that is not UTF-8.
printf '# Cr\350me\n\nWhisk the custard with a wooden spoon.\n' > "$work/notes/kitchen/creme.md"
printf 'GESTALT_SEARCH_DIR=/nonexistent/from-the-notes\n' > "$work/notes/.env"

box() { docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp/home -v "$dist:/dist:ro" -v "$work/notes:/notes:ro" "$@"; }

box -v "$work/env:/env" "$image" sh -euc '
  mkdir -p /tmp/home
  python -m venv /env
  /env/bin/pip install -q --disable-pip-version-check /dist/gestalt_memory-*.whl
  /env/bin/pip list --disable-pip-version-check | tail -n +3
  /env/bin/pip uninstall -q -y pip'
for heavy in torch transformers numpy sentence_transformers; do
  if [ -e "$(echo "$work"/env/lib/python3*/site-packages)/$heavy" ]; then echo "the plain install holds $heavy" >&2; exit 1; fi
done
size=$(du -sm "$work/env" | cut -f1)
echo "installed size: $size MB"
[ "$size" -lt 60 ] || { echo "the plain install is over 60 MB" >&2; exit 1; }

box --network none --read-only --tmpfs /tmp:mode=1777 -v "$work/env:/env:ro" "$image" sh -euc '
  mkdir -p /tmp/home
  run() { /env/bin/gestalt-memory "$@"; }
  expect() { grep -qF -- "$1" /tmp/out || { cat /tmp/out; echo "expected: $1" >&2; exit 1; }; }
  run search --sample -n 1 "why use ranks instead of scores" > /tmp/out
  expect "1. sample-rank-fusion.md > Why ranks and not scores"
  run search --notes /notes -n 1 "zebra crossing" > /tmp/out
  expect "1. birds/zebra-finch.md > Crossing the aviary"
  run search --notes /notes -n 1 "whisk custard" > /tmp/out
  expect "1. kitchen/creme.md > "
  run doctor --notes /notes > /tmp/out
  cat /tmp/out
  [ "$(tail -n 1 /tmp/out)" = OK ]
  if [ -e /tmp/home/.claude ]; then echo "the command left a ~/.claude folder" >&2; exit 1; fi'
echo "OK: a clean machine installs, searches offline and leaves the notes alone"
