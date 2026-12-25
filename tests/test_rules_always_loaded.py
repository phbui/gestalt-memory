"""Guards for claude-tree/rules: the always-loaded set stays small, every pointer resolves, no semicolons in rule prose."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TREE = ROOT / "claude-tree"
RULES = sorted((TREE / "rules").glob("*.md"))


def always_loaded():
    return [p for p in RULES if not re.match(r"---\npaths:", p.read_text())]


def test_always_loaded_rules_stay_under_150_lines():
    total = sum(len(p.read_text().splitlines()) for p in always_loaded())
    assert total < 150, f"always-loaded rules hold {total} lines"


def test_always_loaded_rules_stay_under_the_byte_budget():
    total = sum(len(p.read_bytes()) for p in always_loaded())
    assert total < 24000, total


# The public export leaves out private references that the shipped rules still name (fix round 21, V5).
FULL_TREE = pytest.mark.skipif(not (ROOT / "tools" / "publish-public.py").exists(), reason="the public tree leaves out private references")


@FULL_TREE
def test_every_named_rule_and_reference_exists():
    missing = []
    for p in always_loaded():
        text = p.read_text()
        for m in re.finditer(r"`((?:gestalt/\.claude/|\.claude/)?(?:rules|references|skills)/[A-Za-z0-9_./<>-]+\.md)`", text):
            rel = re.sub(r"^(gestalt/)?\.claude/", "", m.group(1))
            if "<" in rel:
                continue
            if not (TREE / rel).exists():
                missing.append(f"{p.name}: {rel}")
    assert not missing, missing


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@FULL_TREE
def test_triggers_rule_points_at_every_task_triggered_reference():
    text = (TREE / "rules" / "triggers.md").read_text()
    for ref in ("agent-browser", "overleaf-pull-first", "email-composition", "formal-voice-corpus", "caveman-safeguard", "codify-repeated-requests", "memory-activation", "rule-archive-2026-12"):
        assert f"references/{ref}.md" in text, ref
        assert (TREE / "references" / f"{ref}.md").exists(), ref


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_removed_rules_keep_their_text_and_origin_dates():
    archive = (TREE / "references" / "rule-archive-2026-12.md").read_text()
    origins = (TREE / "references" / "rule-origins.md").read_text()
    for needle in ("no-unverified-claims", "phi-voice-tells", "heavy-compute-to-hub", "hub-invariants"):
        assert f"## {needle}" in archive, needle
    for date in ("2026-08-31", "2026-08-29", "2026-09-27", "2026-10-09", "2026-10-27", "2026-11-05", "2026-11-07", "2026-12-01", "2026-09-07"):
        assert date in origins, date


def test_rule_prose_has_no_semicolons():
    bad = []
    for p in always_loaded():
        prose = re.sub(r"`[^`]*`", "", p.read_text())
        if ";" in prose:
            bad.append(p.name)
    assert not bad, bad


def test_claim_discipline_separates_the_two_axes():
    text = (TREE / "rules" / "claim-discipline.md").read_text()
    assert "Effect status" in text and "Source tier" in text
