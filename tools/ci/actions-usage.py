#!/usr/bin/env python3
"""actions-usage.py: this month's GitHub Actions minutes against the CI-sizing revisit line (FIX-071, round 14).

CI was sized to GitHub Free on 2026-12-14 (DEPLOY-PLAN "CI sizing"): main pushes and PRs into main only, with corpus-only
pushes ignored, at about 1,300 minutes a month. Phi asked to revisit the sizing if a month passes 1,600 minutes.
It reads `gh api /users/<owner>/settings/billing/usage?year=Y&month=M` (needs the gh `user` scope) and sums the
items whose unitType is Minutes.

Usage: actions-usage.py [--owner phbui] [--month YYYY-MM] [--line 1600] [--json FILE]
Prints one line `ACTIONS-USAGE <YYYY-MM> minutes=<n> line=<line> OK|OVER|UNKNOWN [reason]`.
Exit: 0 OK, 1 OVER (revisit ci.yaml's triggers), 2 UNKNOWN (gh missing, no scope, bad answer).
pr-status.py prints the same line in the PR's status bar.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

LINE = 1600


def minutes(doc: dict) -> float:
    return sum(float(i.get("quantity") or 0) for i in doc.get("usageItems", []) if str(i.get("unitType", "")).lower() == "minutes")


def fetch(owner: str, month: str) -> dict:
    y, m = month.split("-")
    p = subprocess.run(["gh", "api", f"/users/{owner}/settings/billing/usage?year={int(y)}&month={int(m)}"],
                       capture_output=True, text=True, timeout=30)
    if p.returncode:
        raise RuntimeError((p.stderr.strip().splitlines() or ["gh api failed"])[-1][:120])
    return json.loads(p.stdout)


def check(doc: dict | None, month: str, line: int, why: str = "") -> tuple[int, str]:
    if doc is None or "usageItems" not in doc:
        return 2, f"ACTIONS-USAGE {month} minutes=? line={line} UNKNOWN {why or 'no usageItems in the answer'}".rstrip()
    n = minutes(doc)
    verdict = "OVER" if n > line else "OK"
    return (1 if verdict == "OVER" else 0), f"ACTIONS-USAGE {month} minutes={n:.0f} line={line} {verdict}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--owner", default="phbui")
    ap.add_argument("--month", default=time.strftime("%Y-%m"))
    ap.add_argument("--line", type=int, default=LINE)
    ap.add_argument("--json", help="read the billing answer from this file instead of gh")
    a = ap.parse_args(argv)
    doc, why = None, ""
    try:
        doc = json.load(open(a.json)) if a.json else fetch(a.owner, a.month)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        why = f"({type(e).__name__}: {e})"
    rc, text = check(doc, a.month, a.line, why)
    print(text)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
