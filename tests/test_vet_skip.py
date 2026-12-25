"""Guard for /vet: `skip` makes the exit gates report-only."""
import re
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent / "claude-tree"


def test_every_exit_gate_says_report_only_after_skip():
    phase = (TREE / "skills/vet/SKILL.md").read_text().split("### Phase 5: Exit Gates")[1].split("### Final Report")[0]
    assert "exit gates report and never edit" in phase
    for start in ("1. **Gate 1", "2. **Gate 2"):
        line = next(ln for ln in phase.splitlines() if ln.startswith(start))
        assert "After `skip`:" in line and re.search(r"edits? nothing", line), start
    assert phase.index("The fix loop below does not apply") < phase.index("Findings from Gate 1/2 loop back: fix")


def test_the_gate_1_prompts_say_it_too():
    gates = (TREE / "references/vet-protocol.md").read_text().split("Four parallel agents on the FIXED document")[1].splitlines()[0]
    assert "After `skip`" in gates and "report and edit nothing" in gates
