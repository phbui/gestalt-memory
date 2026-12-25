#!/usr/bin/env python3
"""ui_test_files.py: print the test files that hold a browser test, one per line. The `ui` job of ci.yaml runs exactly these.

A file is chosen by what it holds, not by its name. The job used to run tests/test_monitor_ui_*.py, so the 53 browser tests that
later rounds put in test_r15_ui_ops.py to test_r21_ui.py ran in no gate (round 22, TESTS 2). tests/test_suite_floor.py fails when
a collected browser test sits in a file that this list lacks. Exit 1 when the list is empty.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
# A browser mark, a Playwright start or the Chromium lookup. The test_monitor_ui_ prefix stays in, for its node tests.
HOLDS_BROWSER = re.compile(r"@NEED_" r"BROWSER\b|\bsync_play" r"wright\(\)|\b_chro" r"mium\(\)")


def ui_test_files(repo: Path = REPO) -> list[str]:
    return ["tests/" + f.name for f in sorted((repo / "tests").glob("test_*.py"))
            if f.name.startswith("test_monitor_ui_") or HOLDS_BROWSER.search(f.read_text(encoding="utf-8"))]


if __name__ == "__main__":
    files = ui_test_files()
    print("\n".join(files))
    sys.exit(0 if files else 1)
