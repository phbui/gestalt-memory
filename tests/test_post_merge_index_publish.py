"""Search-index publish wiring in the post-merge hook TEMPLATE (stage 7 item C).

Before this fix, `.search/gestalt.db` was only rebuilt and published from
claude-tree/hooks/gestalt-session-start.sh -- a SessionStart hook that never fires for a bare
`git pull` (or a hub `fleet-sync pull`) with no Claude session afterwards, so a hub rebuild
could sit unpublished indefinitely. tools/gestalt-git-setup.sh installs the post-merge git hook
from a heredoc TEMPLATE (not a standalone file) into .git/hooks/post-merge on every clone that
runs it; this test greps the TEMPLATE directly (not an installed hook, which would only exist on
a machine that has actually run the installer) so the wiring cannot silently regress.

Companion coverage lives in tools/fleet/bin/fleet-sync's own pull_one() path (fleet-sync's
"post-pull rebuild path"), which is not a template and is exercised live by
tests/test_index_artifact.py instead.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SETUP_SCRIPT = REPO / "tools" / "gestalt-git-setup.sh"


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def render_hook(name: str) -> str:
    """The hook `name` as gestalt-git-setup.sh writes it: its heredoc rendered by bash with the script's shared hook text
    (LFS_SHIM, INDEX_INPUTS_RE and HUB_INDEX, R17M-008) defined, so the escapes are resolved as on install."""
    import subprocess
    src = _text(SETUP_SCRIPT)
    m = re.search(r'install_hook %s "\$\(cat <<EOF\n(.*?\nEOF)\n\)"' % re.escape(name), src, re.S)
    assert m, "gestalt-git-setup.sh: could not find the %s heredoc template (cat <<EOF ... EOF)" % name
    shared = src[src.index("LFS_SHIM="):src.index("# <<< shared hook text")]
    return subprocess.run(["bash", "-c", "%s\ncat <<EOF\n%s\n" % (shared, m.group(1))], capture_output=True, text=True,
                          check=True).stdout


def _post_merge_template() -> str:
    return render_hook("post-merge")


TEMPLATE = _post_merge_template()


def test_post_merge_template_exists_and_is_nonempty() -> None:
    assert "#!/bin/sh" in TEMPLATE


def test_post_merge_template_publishes_the_index_on_the_hub() -> None:
    assert "fleet-sync index-publish" in TEMPLATE, (
        "post-merge hook template no longer calls `fleet-sync index-publish` -- a hub pull with "
        "no Claude session afterwards will leave .search/gestalt.db unpublished again"
    )


def test_post_merge_template_runs_the_index_builder_before_publishing() -> None:
    """The publish call must come after the builder, not before -- publishing a db that has not
    just been rebuilt would ship a stale artifact."""
    builder_pos = TEMPLATE.find("gestalt-index-builder.py")
    publish_pos = TEMPLATE.find("fleet-sync index-publish")
    assert builder_pos != -1, "post-merge hook template no longer runs tools/gestalt-index-builder.py"
    assert publish_pos != -1, "post-merge hook template no longer calls fleet-sync index-publish"
    assert builder_pos < publish_pos, (
        "fleet-sync index-publish must run AFTER gestalt-index-builder.py in the post-merge "
        "template, not before"
    )


def test_post_merge_template_gates_the_publish_on_being_the_hub() -> None:
    """'when and only when the node is the hub' -- the publish call must sit behind a hostname
    comparison against the configured hub name, not fire unconditionally on every clone."""
    gate = TEMPLATE.find('[ "$THIS_HOST" = "$HUBN" ] || return 0')
    assert gate != -1, "post-merge hook: no hub-only `[ \"$THIS_HOST\" = \"$HUBN\" ] || return 0` guard found"
    assert gate < TEMPLATE.find("fleet-sync index-publish"), (
        "fleet-sync index-publish is not behind the hub-only guard -- it would fire on every node"
    )


def test_post_merge_template_does_not_force_a_full_reembed() -> None:
    """The builder call here must be the cheap, no-op-if-current default invocation
    (`gestalt-index-builder.py` with no args), not `--force` -- a --force re-embed on every merge
    is exactly the unbounded heavy-job pattern sample-mesh ^hub-invariants warns against."""
    m = re.search(r"gestalt-index-builder\.py[^\n]*", TEMPLATE)
    assert m, "post-merge hook template: no gestalt-index-builder.py invocation found"
    assert "--force" not in m.group(0), (
        f"post-merge hook template must not pass --force to gestalt-index-builder.py: {m.group(0)!r}"
    )


def _installed_post_merge() -> str:
    """The hook as gestalt-git-setup.sh writes it: the heredoc with its escapes resolved and the git-lfs shim left out."""
    return "\n".join(ln for ln in TEMPLATE.splitlines() if "git lfs" not in ln) + "\n"


def test_post_merge_in_a_linked_worktree_neither_builds_nor_publishes_the_hub_index(tmp_path) -> None:
    """Round 15 gates: a lane's `git merge` in a hub worktree ran the index builder for minutes and then reached for
    `fleet-sync index-publish`. The main checkout still builds and publishes; a linked worktree does neither."""
    import os
    import subprocess

    calls = tmp_path / "calls.log"
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name in ("fleet-sync", "stub-python"):
        s = stubs / name
        s.write_text(f'#!/bin/sh\necho "{name} $*" >> "{calls}"\n')
        s.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "PATH": f"{stubs}:{os.environ['PATH']}", "FLEET_HOST": "hubnode",
           "FLEET_HUB_NAME": "hubnode", "GESTALT_PYTHON": str(stubs / "stub-python"), "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    main = tmp_path / "main"

    def git(cwd, *a):
        subprocess.run(["git", *a], cwd=cwd, env=env, check=True, capture_output=True, text=True)

    git(tmp_path, "init", "-q", "-b", "main", str(main))
    (main / "tools").mkdir()
    (main / "tools" / "gestalt-index-builder.py").write_text("")
    (main / "knowledge").mkdir()
    (main / "knowledge" / "a.md").write_text("a\n")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "base")
    hook = main / ".git" / "hooks" / "post-merge"
    hook.write_text(_installed_post_merge())
    hook.chmod(0o755)

    def merge_a_knowledge_change(cwd, branch):
        git(cwd, "checkout", "-qb", branch)
        (cwd / "knowledge" / f"{branch}.md").write_text("b\n")
        git(cwd, "add", "-A")
        git(cwd, "commit", "-qm", branch)
        git(cwd, "checkout", "-q", "-")
        git(cwd, "merge", "-q", "--no-ff", "-m", "m", branch)

    git(main, "worktree", "add", "-q", "-b", "lane", str(tmp_path / "lane"))
    merge_a_knowledge_change(tmp_path / "lane", "lane-topic")
    assert not calls.exists(), f"a linked worktree's merge ran: {calls.read_text()}"
    merge_a_knowledge_change(main, "main-topic")
    log = calls.read_text()
    assert "stub-python" in log and "fleet-sync index-publish" in log, log
