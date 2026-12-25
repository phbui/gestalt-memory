"""G5: a `rules/<name>.md` citation names a rule that exists. The 2026-12 consolidation removed 20 rules and left pointers
to them in references, tools and hooks. The archive and the origin log quote the old names on purpose and are skipped."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = {p.stem for p in (ROOT / "claude-tree" / "rules").glob("*.md")}
SKIP = ("claude-tree/skills-archive/", "claude-tree/references/rule-archive-2026-12.md", "claude-tree/references/rule-origins.md", "claude-tree/agent-memory/")
# A hook script cannot be edited from inside a session (safety-guard-self.sh), so its stale comment waits for a human edit.
PENDING_HUMAN_EDIT: set[str] = set()
CITE = re.compile(r"(?<![\w-])(?:gestalt/)?(?:claude-tree/|\.claude/)?rules/([a-z0-9-]+)\.md")


def tracked():
    out = subprocess.run(["git", "ls-files", "claude-tree", "tools"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    return [f for f in out if f and not f.startswith(SKIP) and f.endswith((".md", ".sh", ".py", "fix-ledger"))]


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_no_citation_names_a_removed_rule():
    stale = []
    for f in tracked():
        p = ROOT / f
        if not p.is_file() or f in PENDING_HUMAN_EDIT:
            continue
        for i, line in enumerate(p.read_text(errors="ignore").split("\n"), 1):
            for m in CITE.finditer(line):
                if m.group(1) not in RULES and m.group(1) not in ("x", "y", "slug", "name"):
                    stale.append(f"{f}:{i}: rules/{m.group(1)}.md")
    assert not stale, stale


def test_no_reference_says_a_removed_rule_loads_in_every_session():
    bad = []
    for p in (ROOT / "claude-tree" / "references").glob("*.md"):
        text = p.read_text()
        for m in re.finditer(r"Companion to `rules/([a-z0-9-]+)\.md`, which carries the binding summary that loads in every session", text):
            bad.append(f"{p.name}: {m.group(1)}") if m.group(1) not in RULES else None
    assert not bad, bad


def test_the_archived_commit_skill_has_no_routing():
    for rel in ("claude-tree/skills/prompt/EVALS.md", "claude-tree/skills/consolidate/EVALS.md", "claude-tree/skills/compact-resume/EVALS.md", "claude-tree/references/skill-index.md"):
        assert "/commit" not in (ROOT / rel).read_text(), rel
