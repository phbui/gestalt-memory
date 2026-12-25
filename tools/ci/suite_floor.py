#!/usr/bin/env python3
"""suite_floor.py: read, check and set the test counts in tools/ci/suite-floor.txt.

    python3 tools/ci/suite_floor.py --set "why the count moved"    collect the tree and write every mode's count
    python3 tools/ci/suite_floor.py --check                        exit 1 and print the right numbers when the file is stale

The modes a, b and seq hold the number of tests that a full run collects. `ui` holds the number of browser tests in it, which is
what the ui job of ci.yaml has to run. tests/test_suite_floor.py makes the same comparison inside every full run, so one test that
drops out is seen. The 2 percent margin of suite-parallel.sh let 60 pass (round 22, TESTS 6).
The count needs the decrypted corpus: tests/test_fleet_check_rows.py is skipped as a module without it. Exit 2 when it is locked.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
MODES = ("a", "b", "seq", "ui")
SET = 'python3 tools/ci/suite_floor.py --set "why"'


def floors(text: str) -> dict[str, int]:
    return {m[1]: int(m[2]) for m in re.finditer(r"^(\w+) (\d+)$", text, re.M)}


def wanted(total: int, browser: int) -> dict[str, int]:
    return {m: browser if m == "ui" else total for m in MODES}


def stale(have: dict[str, int], total: int, browser: int) -> str:
    """'' when the file is right, else one line that names each wrong mode, its count and the command that fixes it."""
    off = ["%s says %s, the tree holds %d" % (m, have.get(m, "nothing"), n) for m, n in wanted(total, browser).items() if have.get(m) != n]
    return "suite-floor.txt is stale: %s. Run: %s" % ("; ".join(off), SET) if off else ""


def rewrite(text: str, total: int, browser: int, why: str, day: str) -> str:
    """The file with one history line added and every mode's count replaced."""
    notes = [ln for ln in text.splitlines() if ln.startswith("#")]
    notes.append("# Set %s: %d tests, %d of them browser tests. %s" % (day, total, browser, " ".join(why.split())))
    return "\n".join(notes + ["%s %d" % kv for kv in wanted(total, browser).items()]) + "\n"


def collect(repo: Path) -> tuple[int, int]:
    """(tests, browser tests) of a full collection, counted by tests/conftest.py in a child pytest with the round runner's packages."""
    pkgs = shlex.split(re.search(r"^PKGS=\((.*)\)$", (repo / "tools/ci/suite-parallel.sh").read_text(), re.M)[1])
    with tempfile.TemporaryDirectory(prefix="suite-floor.") as tmp:
        out = Path(tmp) / "count.json"
        cmd = ["uv", "run", "--quiet", "--no-project", *[x for p in pkgs for x in ("--with", p)], "python", "-m", "pytest", "tests/",
               "-q", "--collect-only", "-p", "no:cacheprovider"]
        env = {**os.environ, "SUITE_COUNT_OUT": str(out), "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode or not out.is_file():
            sys.exit("suite_floor: the collection failed (rc %d)\n%s" % (r.returncode, (r.stdout + r.stderr)[-3000:]))
        got = json.loads(out.read_text())
    return got["total"], got["browser"]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--set", metavar="WHY", help="write the counts, with this reason in the file's history")
    g.add_argument("--check", action="store_true", help="exit 1 when a count in the file is wrong")
    a = ap.parse_args(argv)
    probe = REPO / "knowledge" / "<kb-entry>.md"
    if not probe.is_file() or b"GITCRYPT" in probe.read_bytes()[:10]:
        print("suite_floor: the corpus is locked, so a count here would be too low", file=sys.stderr)
        return 2
    path = REPO / "tools" / "ci" / "suite-floor.txt"
    text = path.read_text()
    total, browser = collect(REPO)
    if a.check:
        why = stale(floors(text), total, browser)
        print(why or "suite-floor.txt is right: %d tests, %d browser tests" % (total, browser))
        return 1 if why else 0
    path.write_text(rewrite(text, total, browser, a.set, datetime.date.today().isoformat()))
    print("suite-floor.txt set: %d tests, %d browser tests" % (total, browser))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
