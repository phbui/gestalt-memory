"""tools/check-worker-return.py — a worker return over 300 words exits 1 with the count (discipline block, D6)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "check-worker-return.py"


def _run(args, stdin=None):
    return subprocess.run([sys.executable, str(TOOL), *args], input=stdin, capture_output=True, text=True, timeout=30)


def test_file_at_the_cap_passes(tmp_path):
    f = tmp_path / "ret.md"; f.write_text(" ".join(["word"] * 300))
    r = _run([str(f)])
    assert r.returncode == 0 and "300 words" in r.stdout, r.stdout


def test_file_over_the_cap_fails_with_the_count(tmp_path):
    f = tmp_path / "ret.md"; f.write_text("1. finding\n" + "\n".join(["word word"] * 150))
    r = _run([str(f)])
    assert r.returncode == 1 and "OVER: 302 words" in r.stdout, r.stdout


def test_stdin_is_read_when_no_file_is_given():
    assert _run([], stdin="a b c").returncode == 0
    r = _run(["-"], stdin=" ".join(["w"] * 301))
    assert r.returncode == 1 and "301" in r.stdout


def test_missing_file_exits_2(tmp_path):
    r = _run([str(tmp_path / "nope.md")])
    assert r.returncode == 2 and "cannot read" in r.stderr


def _journal(tmp_path, results):
    import json
    lines = [{"type": "launched"}]
    for i, (label, text) in enumerate(results):
        lines.append({"type": "started", "key": "k%d" % i, "agentId": "a%d" % i, "label": label, "phase": "Fix"})
    for i, (label, text) in enumerate(results):
        lines.append({"type": "result", "key": "k%d" % i, "agentId": "a%d" % i, "result": text, "toolsUsed": []})
    j = tmp_path / "journal.jsonl"
    j.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    return j


def test_journal_mode_counts_each_agent_and_flags_long_ones(tmp_path):
    j = _journal(tmp_path, [("lane:short", "a b c"), ("lane:long", " ".join(["w"] * 301)), ("lane:obj", {"k": "v w"})])
    r = _run(["--journal", str(j)])
    assert r.returncode == 1, r.stdout + r.stderr
    rows = {ln.split()[-1]: ln.split()[:2] for ln in r.stdout.splitlines() if ln.split() and ln.split()[0] in ("ok", "OVER")}
    assert rows["lane:short"] == ["ok", "3"], r.stdout
    assert rows["lane:long"] == ["OVER", "301"], r.stdout
    assert rows["lane:obj"][0] == "ok", r.stdout
    assert "3 results, 1 over the 300-word cap" in r.stdout


def test_journal_mode_all_within_cap_exits_0(tmp_path):
    j = _journal(tmp_path, [("lane:a", "x y")])
    r = _run(["--journal", str(j)])
    assert r.returncode == 0 and "1 results, 0 over" in r.stdout, r.stdout


def test_journal_mode_missing_file_exits_2(tmp_path):
    r = _run(["--journal", str(tmp_path / "none.jsonl")])
    assert r.returncode == 2
