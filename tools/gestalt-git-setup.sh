#!/usr/bin/env bash
# gestalt-git-setup.sh — make this clone survive multi-machine pulls.
#
# Run once per clone (idempotent). Fixes the three things that make a fleet pull hurt:
#   1. `merge=ours` on MANIFEST.md/GRAPH.md is inert unless the driver exists in *this* clone's
#      config — the attribute names a driver, it does not define one. Without it every node's
#      regenerated indices conflict on every pull.
#   2. .git/hooks/{post-merge,post-checkout,post-commit,pre-push} ship as git-lfs stubs that
#      `exit 2` when git-lfs is absent, so a merge ends in an error even when it succeeded.
#      Ours call git-lfs only when it is installed.
#   3. Nothing regenerated the indices after a merge, so MANIFEST.md silently drifted from
#      knowledge/ until the next write. The post-merge hook now rebuilds when knowledge/ moved.
#
# See knowledge/gestalt.md ^git-crypt-merge for resolving an encrypted-entry conflict.
set -euo pipefail
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$REPO"
HOOKS="$(git rev-parse --git-path hooks)"

git config merge.ours.driver true
echo "configured: merge.ours.driver = true"

install_hook() {
  local name path body
  name="$1"; body="$2"; path="$HOOKS/$name"
  if [ -f "$path" ] && ! grep -q "gestalt-git-setup" "$path"; then
    cp "$path" "$path.pre-gestalt.bak"
  fi
  printf '%s\n' "$body" > "$path"
  chmod +x "$path"
  echo "installed hook: $name"
}

LFS_SHIM='command -v git-lfs >/dev/null 2>&1 && git lfs %s "$@" || true'
# >>> shared hook text (tests/test_r18_core.py renders the hooks with this block)
# R17M-008: the search index's inputs are the builder's own sources (tools/gestalt-index-builder.py source_files and
# the skills index): knowledge/*.md, .claude/rules/*.md and .claude/skills/*/SKILL.md. A commit or merge that moves one
# rebuilds the hub's index, and one that moves anything else does not. `.claude` is a tracked symlink to claude-tree, so
# git names those inputs claude-tree/rules/... and claude-tree/skills/..., and the filter matches the tracked paths.
INDEX_INPUTS_RE='^(knowledge/[^/]+\.md|claude-tree/rules/[^/]+\.md|claude-tree/skills/[^/]+/SKILL\.md)$'
# The one hub index step both hooks run (post-merge in the foreground, post-commit in the background): on the hub's
# main checkout only, the incremental builder (a no-op when current), then fleet-sync index-publish. A linked worktree
# (a build lane's `git worktree add` copy on the hub) shares these hooks, and must neither embed its own corpus for
# minutes nor publish an index for a branch nobody pulls.
HUB_INDEX='gestalt_hub_index() {  # $1: fg or bg
  REPO_ROOT="$(git rev-parse --show-toplevel)"
  # Round 12 (vet r11 L11-1): fleet.env through the fleet lib'"'"'s one reader (KEY=VALUE, nothing runs, the caller wins).
  FLEET_ENV="$HOME/.fleet/fleet.env"
  [ -f "$REPO_ROOT/tools/fleet/lib/fleet-lib.sh" ] && FLEET_LIB_DIR="$REPO_ROOT/tools/fleet/lib" && . "$REPO_ROOT/tools/fleet/lib/fleet-lib.sh" && fleet_load_env "$FLEET_ENV"
  HUB="${FLEET_HUB:-node.example.ts.net}"; HUBN="${FLEET_HUB_NAME:-${HUB%%.*}}"
  THIS_HOST="${FLEET_HOST:-$(hostname -s 2>/dev/null || hostname)}"
  [ "$THIS_HOST" = "$HUBN" ] || return 0
  GIT_DIR_ABS="$(git rev-parse --absolute-git-dir 2>/dev/null)"
  GIT_COMMON_ABS="$(cd "$(git rev-parse --git-common-dir 2>/dev/null)" 2>/dev/null && pwd -P)"
  if [ "$GIT_DIR_ABS" != "$GIT_COMMON_ABS" ]; then
    [ "$1" = bg ] || echo "gestalt: linked worktree, the hub index is built and published from the main checkout only"
    return 0
  fi
  [ -f "$REPO_ROOT/tools/gestalt-index-builder.py" ] || return 0
  if [ "$1" = bg ]; then
    mkdir -p "$HOME/.fleet/logs"
    nohup sh -c '"'"'"$1" "$2/tools/gestalt-index-builder.py" && { command -v fleet-sync >/dev/null 2>&1 && fleet-sync index-publish; }'"'"' sh "${GESTALT_PYTHON:-python3}" "$REPO_ROOT" >> "$HOME/.fleet/logs/post-commit-index.log" 2>&1 < /dev/null &
    echo "gestalt: search index rebuild started in the background (~/.fleet/logs/post-commit-index.log)"
    return 0
  fi
  "${GESTALT_PYTHON:-python3}" "$REPO_ROOT/tools/gestalt-index-builder.py" >/dev/null 2>&1 && echo "gestalt: search index builder ran (no-op if already current)"
  if command -v fleet-sync >/dev/null 2>&1; then
    fleet-sync index-publish >/dev/null 2>&1 && echo "gestalt: search index published (fleet-sync index-publish)"
  fi
}'
# <<< shared hook text

install_hook post-merge "$(cat <<EOF
#!/bin/sh
# installed by tools/gestalt-git-setup.sh
$(printf "$LFS_SHIM" post-merge)
# A hook fired over SSH inherits a minimal PATH; ~/.local/bin holds rg and the index tools.
export PATH="\$HOME/.local/bin:\$HOME/bin:\$PATH"
# Regenerate the derived indices whenever a merge moved knowledge/ or the indices themselves, from what git
# holds rather than the working tree, so every node regenerates the same bytes (tools/gestalt, FROM_INDEX).
export GESTALT_INDEX_FROM_INDEX=1
if git diff-tree -r --name-only ORIG_HEAD HEAD 2>/dev/null | grep -qE '^(knowledge/|MANIFEST\.md|GRAPH\.md)'; then
  if "\$(git rev-parse --show-toplevel)/tools/gestalt" rebuild >/dev/null 2>&1; then
    echo "gestalt: indices regenerated after merge"
  else
    echo "gestalt: index regeneration FAILED (see tools/gestalt guards) — do not commit MANIFEST/GRAPH from this state" >&2
  fi
fi
# Hub only, stage 7 item C: a merge landing here with no Claude session afterwards would leave the search-index artifact
# (.search/gestalt.db) stale and unpublished, because a bare "git pull" on the hub starts no SessionStart hook. The hub
# runs the builder here (no --force: a cheap no-op when the corpus did not change), then publishes at once, so peers fetch
# the artifact through fleet-sync index-fetch instead of embedding it themselves.
$HUB_INDEX
if git diff-tree -r --name-only ORIG_HEAD HEAD 2>/dev/null | grep -qE '$INDEX_INPUTS_RE'; then gestalt_hub_index fg; fi
EOF
)"

install_hook post-checkout "$(cat <<EOF
#!/bin/sh
# installed by tools/gestalt-git-setup.sh
$(printf "$LFS_SHIM" post-checkout)
EOF
)"

install_hook post-commit "$(cat <<EOF
#!/bin/sh
# installed by tools/gestalt-git-setup.sh
$(printf "$LFS_SHIM" post-commit)
# Round 17 (HUB.md G5): a local commit on the hub that moved an indexed input left .search/gestalt.db.stamp behind HEAD,
# so fleet-check's index/stamp warned until the next merge. On the hub's main checkout only (as post-merge), such a
# commit runs the incremental builder and the publish in the background, so the commit itself does not wait.
export PATH="\$HOME/.local/bin:\$HOME/bin:\$PATH"
$HUB_INDEX
git diff-tree -r --root --no-commit-id --name-only HEAD 2>/dev/null | grep -qE '$INDEX_INPUTS_RE' && gestalt_hub_index bg
exit 0
EOF
)"

# The pre-push body lives in tools/ci/pre-push.sh and the installed hook only execs it, so a pull
# updates the gate with no re-install and the hook cannot drift from the repo (2026-10-06).
install_hook pre-push "$(cat <<'PPEOF'
#!/bin/sh
# installed by tools/gestalt-git-setup.sh -- thin wrapper, the gate is tools/ci/pre-push.sh in the checkout.
REPO="$(git rev-parse --show-toplevel 2>/dev/null)"
if [ -n "$REPO" ] && [ -f "$REPO/tools/ci/pre-push.sh" ]; then
  exec sh "$REPO/tools/ci/pre-push.sh" "$@"
fi
echo "gestalt: pre-push gate script missing (tools/ci/pre-push.sh), not gating" >&2
exit 0
PPEOF
)"

echo
echo "done. pull with:  git pull --rebase   (indices auto-regenerate; knowledge/ conflicts -> tools/resolve-encrypted-conflict.sh)"
