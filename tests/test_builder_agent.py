"""The builder stays the standard code-writing agent (revived 2026-12-23)."""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TREE = REPO / "claude-tree"
BUILDER = (TREE / "agents/builder.md").read_text()
MEMORY = "claude-tree/agent-memory/builder/MEMORY.md"


def test_definition_settings():
    fm = dict(re.findall(r"^(\w+): (.+)$", BUILDER.split("---")[1], re.M))
    assert (fm["model"], fm["memory"], fm.get("isolation")) == ("opus", "project", None)
    assert "Code-Writing Ladder" in BUILDER


def test_code_lanes_spawn_builder():
    fix = (TREE / "references/fix-worker-prompts.md").read_text().split("## W2.")[1].split("## W3.")[0]
    pr = (TREE / "references/pr-orchestration.md").read_text().split("## Phase 3:")[1].split("## Phase 4:")[0]
    build = (TREE / "skills/build/SKILL.md").read_text()
    for text in (fix, build, pr):
        assert 'subagent_type="builder"' in text
        assert "model=" not in text
        assert 'subagent_type="general-purpose"' not in text
    for text in (fix, build):
        assert MEMORY in text  # a worktree builder may start without its memory index
    assert "| Code writing | builder |" in (TREE / "references/prompt-team-design.md").read_text()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_memory_seed_is_shareable_and_loads_whole(tmp_path):
    # A fresh repository, so the answer comes from .gitignore alone. --no-index, because a tracked file is never "ignored".
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text((REPO / ".gitignore").read_text())
    r = subprocess.run(["git", "check-ignore", "--no-index", "-q", MEMORY], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode in (0, 1), r.stderr
    assert r.returncode == 1, "an ignore rule matches the builder memory seed"
    seed = (REPO / MEMORY).read_text()
    assert len(seed.splitlines()) <= 200
    line = int(re.search(r"ci\.yaml:(\d+)", seed).group(1))
    assert "python -m pytest tests/ -q" in (REPO / ".github/workflows/ci.yaml").read_text().splitlines()[line - 1]


def test_cursor_copies_match_the_builder_lane():
    assert "## Memory" not in (REPO / ".cursor/agents/builder.md").read_text()  # Cursor loads no agent memory
    assert "general-purpose" not in (REPO / ".cursor/skills/fix/SKILL.md").read_text()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_split_pointer_stays_in_the_always_loaded_rules():
    """Phi 2026-12-23: a session that looks at too many things at once splits. The rule line points at the skill."""
    line = next((ln for ln in (TREE / "rules" / "triggers.md").read_text().splitlines() if "/split" in ln), "")
    assert "references/session-split.md" in line and len(line.encode()) < 200, line
    assert (TREE / "skills" / "split" / "SKILL.md").is_file()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_split_stays_on_one_host_and_its_watcher_names_a_failure():
    text = (TREE / "skills" / "split" / "SKILL.md").read_text()
    assert "Every seat runs on this session's own host" in text
    assert "--fail 'fleet sidcheck <sid8>'" in text
