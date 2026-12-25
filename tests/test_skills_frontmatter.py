"""Guards for claude-tree/skills: no pinned model, valid frontmatter, short bodies for the rebuilt skills, archive intact."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "claude-tree" / "skills"
ARCHIVE = ROOT / "claude-tree" / "skills-archive"
AGENTS = ROOT / "claude-tree" / "agents"
# fleet-diagnose does not ship in the public tree, so only the rebuilt skills that are present are checked
PRIVATE_OR_REBUILT = [s for s in ("fleet-diagnose", "check-in") if (SKILLS / s).is_dir()]


def frontmatter(path):
    m = re.match(r"---\n(.*?)\n---\n", path.read_text(), re.S)
    assert m, f"{path} has no frontmatter"
    return m.group(1)


def test_no_skill_pins_a_model():
    """A `model:` line makes a typed slash command rewrite the whole context on a model switch (P0 probe 2026-12)."""
    pinned = [p.parent.name for p in SKILLS.glob("*/SKILL.md") if re.search(r"^model:", frontmatter(p), re.M)]
    assert not pinned, f"skills pin a model: {pinned}"


def test_every_skill_has_name_matching_dir_and_a_short_description():
    for p in SKILLS.glob("*/SKILL.md"):
        fm = frontmatter(p)
        name = re.search(r"^name:\s*(\S+)", fm, re.M)
        desc = re.search(r'^description:\s*"(.*)"\s*$', fm, re.M)
        assert name and name.group(1) == p.parent.name, p
        assert desc and 20 < len(desc.group(1)) <= 1024, p


def test_new_and_rebuilt_skill_sizes():
    n = lambda s: len((SKILLS / s / "SKILL.md").read_text().splitlines())
    assert all(n(s) < 80 for s in PRIVATE_OR_REBUILT)
    assert n("prompt") < 150


def test_trigger_descriptions_say_what_and_when():
    for s in PRIVATE_OR_REBUILT:
        d = re.search(r'^description:\s*"(.*)"', frontmatter(SKILLS / s / "SKILL.md"), re.M).group(1)
        assert "Use when" in d and not re.search(r"\b(I|you|your)\b", d), s


def test_prompt_skill_keeps_routing_manifest_and_discipline_block():
    body = (SKILLS / "prompt" / "SKILL.md").read_text()
    for needle in ("gestalt_route", "Team Manifest", "discipline-block.md", "Skip the confirmation question"):
        assert needle in body, needle
    assert (ROOT / "claude-tree" / "references" / "prompt-team-design.md").exists()


def test_requirements_is_one_skill_and_rules_are_gone():
    assert (ROOT / "claude-tree" / "references" / "requirements-rules.md").exists()
    assert not (ROOT / "claude-tree" / "rules" / "requirements-engineering.md").exists()
    assert not (ROOT / "claude-tree" / "rules" / "srs-flow-requirements.md").exists()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_archive_has_readme_and_archived_skills_left_the_live_dir():
    readme = (ARCHIVE / "README.md").read_text()
    for d in ARCHIVE.iterdir():
        if d.is_dir():
            assert (d / "SKILL.md").exists() and d.name in readme
            assert not (SKILLS / d.name).exists()


def test_no_agent_runs_haiku_for_judgment_work():
    for name in ("learner", "staleness-detector"):
        assert re.search(r"^model:\s*sonnet", frontmatter(AGENTS / f"{name}.md"), re.M), name
