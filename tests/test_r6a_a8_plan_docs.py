"""Round-7 lane A8-PLAN-DOCS guards (vet/FIXES-R6-AUDIT.md, items I-m15, I-m18, I-C4 and I-M15 text, CONTRACT section 4).

The rollout, plan and contract copies live in the overhaul artifact folder, outside this repo.
Their tests skip when that folder is absent (CI, other nodes). FLEET_REVAMP_DIR overrides the path.
The discipline-block tests always run, because that file ships in this repo.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REFS = ROOT / "claude-tree" / "references"
try:  # the sandbox in tests/conftest.py swaps HOME at import, so the default reads the real home it saved
    from conftest import REAL_HOME as _HOME
except ImportError:
    _HOME = str(Path.home())
REVAMP = Path(os.environ.get("FLEET_REVAMP_DIR") or str(Path(_HOME) / "artifacts" / "fleet-monitor-revamp"))
ROLLOUT = REVAMP / "ROLLOUT.md"

needs_revamp = pytest.mark.skipif(not ROLLOUT.is_file(), reason=f"overhaul artifact folder absent ({REVAMP})")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """Body of the markdown section whose heading line contains `heading`, up to the next heading of any level <= its own."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s+(.*)$", line)
        if m and heading.lower() in m.group(2).lower():
            level = len(m.group(1))
            body = []
            for nxt in lines[i + 1:]:
                n = re.match(r"^(#+)\s", nxt)
                if n and len(n.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body)
    raise AssertionError(f"no section headed {heading!r}")


# ---- I-m15: ROLLOUT ----------------------------------------------------------------------------------------------------

@needs_revamp
def test_rollout_names_no_retired_patch():
    """The guard AUDIT-INCIDENTS names for I-m15: ROLLOUT must not point at a file under vet/retired/."""
    retired = REVAMP / "vet" / "retired"
    names = sorted(p.name for p in retired.iterdir()) if retired.is_dir() else []
    text = _read(ROLLOUT)
    hits = [n for n in names if n in text]
    assert not hits, f"ROLLOUT.md names retired files: {hits}"


@needs_revamp
def test_rollout_names_existing_patches_only_or_marks_them_pending():
    """Every vet/*.diff that ROLLOUT names exists, except one marked as still to be produced."""
    text = _read(ROLLOUT)
    for name in sorted(set(re.findall(r"vet/([A-Za-z0-9._-]+\.diff)", text))):
        if (REVAMP / "vet" / name).is_file():
            continue
        assert re.search(re.escape(name) + r"[^\n]*\(pending", text), f"ROLLOUT.md names vet/{name}, which does not exist and is not marked pending"


@needs_revamp
def test_rollout_has_rollback_inventory_abort_and_purge_precondition():
    text = _read(ROLLOUT)
    rollback = _section(text, "Rollback")
    # Round 15 (decision 5, chain=in-tree): the hooks are commits, so the revert of the PR #7 merge takes them out.
    assert "git revert -m 1" in rollback and "rollout-prev" in rollback, "rollback must revert the hooks with the merge and return to the recorded commit"
    assert "git apply -R" not in rollback, "no patch is reversed by hand"
    inv = _section(text, "Live-seat inventory")
    assert "tmux ls" in inv and "fleet sessions" in inv and "maintenance.log" in inv
    abort = _section(text, "Abort rule")
    assert "stop" in abort.lower() and "roll" in abort.lower()
    purge = _section(text, "Broker purge")
    assert "Precondition" in purge and "$SYS/broker/clients/disconnected" in purge and "HUB_MAINTENANCE=1" in purge


@needs_revamp
def test_rollout_states_the_hook_patch_order():
    order = _section(_read(ROLLOUT), "Hook patch order")
    # Round 13: the r7 to r10 chain is on main (9eb15e60); the pending chain is r11, then the r12 features lane, then the
    # r12 fix lane, which is stacked on both.
    pos = [order.find(p) for p in ("r11-hook-patch.diff", "r12-features-hook-patch.diff", "r12-fixes-hook-patch.diff",
                                   "r13-hook-patch.diff", "r13-cutover-hook-patch.diff")]
    assert -1 not in pos and pos == sorted(pos), "r11, then r12-features, r12-fixes, r13 and r13-cutover"
    assert "9eb15e60" in order, "the runbook says which part of the chain main already holds"
    assert "statusline.sh" in order and "chain=in-tree" in order
    # merge wave 1: A6 wrote the audit patch, so it is no longer pending, and its collapse kill needs A2's helper first
    assert "r6-audit-hook-patch.diff" not in order and "(pending" not in order
    assert "fleet-seat-keys" in order, "the collapse hook kills only through fleet-seat-keys, so it must be installed first"


@needs_revamp
def test_rollout_gives_the_alert_module_its_mail_channel():
    """Merge wave 1, A3's cross-lane request: fleet_alert's third channel needs FLEET_MAIL_TO in the hub's fleet.env, the
    reinstall puts the alert module in ~/.local/lib/fleet, and the old ntfy variable name is retired after one release."""
    text = _read(ROLLOUT)
    assert "FLEET_MAIL_TO" in text and "~/.local/lib/fleet" in text and "FLEET_INDEPENDENT_NTFY_URL" in text


# ---- I-m18 and ARC-016: the repo docs hold the design, and the artifact PLAN.md and CONTRACT.md are pointers ------------

ARCH = ROOT / "tools" / "fleet" / "docs" / "ARCHITECTURE.md"
REPO_CONTRACT = ROOT / "tools" / "fleet" / "docs" / "CONTRACT.md"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_architecture_identity_is_the_session_id_and_a_name_passes_on():
    sec = _section(_read(ARCH), "3.4 Session coordination")
    ident = next(line for line in sec.splitlines() if line.startswith("- Identity."))
    assert "unique" not in ident, "a tmux-name handle is not unique over time (I-C1)"
    assert "survives a move" not in ident, "a move frees the old name (I-m18)"
    assert "session id" in ident and "passes to another session" in ident


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_architecture_messaging_reports_up_by_sid():
    sec = _section(_read(ARCH), "3.4 Session coordination")
    assert "fleet report" in sec and "FLEET_PARENT" in sec


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_repo_contract_drops_the_unique_handle_sentence():
    sec = _section(_read(REPO_CONTRACT), "4. Session identity")
    assert "unique by construction" not in sec and "Handles are unique" not in sec
    assert "session id" in sec


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@needs_revamp
@pytest.mark.parametrize("name,target", [("PLAN.md", "tools/fleet/docs/ARCHITECTURE.md"),
                                         ("CONTRACT.md", "tools/fleet/docs/CONTRACT.md")])
def test_artifact_plan_and_contract_are_pointers(name, target):
    """ARC-016: the artifact copies read as pointers to the maintained repo docs, with the old text kept beside them."""
    text = _read(REVAMP / name)
    assert text.splitlines()[0].endswith("(pointer)"), text.splitlines()[0]
    assert target in text and "This file is a pointer." in text
    assert "Status: proposed" not in text and len(text.splitlines()) < 12
    kept = re.search(r"`(%s\.[0-9a-f]{8}\.md)`" % re.escape(name[:-3]), text)
    assert kept and (REVAMP / kept.group(1)).is_file(), "the superseded text must stay beside the pointer"


# ---- I-C4 and I-M15 text: the worker discipline block ------------------------------------------------------------------

def _standard_block() -> str:
    text = _read(REFS / "discipline-block.md")
    return text.split("## Standard Block", 1)[1].split("<discipline>", 1)[1].split("</discipline>", 1)[0]


@pytest.mark.parametrize("tree", ["claude-tree", ".cursor"])
def test_standard_block_gives_the_report_up_channel(tree):
    block = (ROOT / tree / "references" / "discipline-block.md").read_text(encoding="utf-8")
    block = block.split("<discipline>", 1)[1].split("</discipline>", 1)[0]
    assert "fleet report" in block, "a seat worker reports to its parent with fleet report"
    assert "fleet send <sid>@<host>" in block, "the fallback is the parent sid taken at dispatch"
    assert "send-keys" in block, "the block must forbid typing into a seat"


def test_agent_message_format_names_the_sid_channel():
    text = _read(REFS / "discipline-block.md")
    fmt = text.split("## Agent Message Format", 1)[1].split("\n## ", 1)[0]
    assert "fleet send <sid>@<host>" in fmt and "send-keys" in fmt
