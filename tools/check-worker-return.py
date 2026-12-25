#!/usr/bin/env python3
"""check-worker-return — flag a worker return over the 300-word cap (discipline block, D6).

    python3 tools/check-worker-return.py [FILE]      # FILE, or stdin when omitted or "-"
    python3 tools/check-worker-return.py --max 400 FILE
    python3 tools/check-worker-return.py --journal <workflow>/journal.jsonl

Counts whitespace-separated words. Exit 0 within the cap, 1 over it (the count is printed either way), 2 when the
file cannot be read. --journal prints one row per agent result in a Workflow journal (label from its "started"
record, else the agent id), marks rows over the cap with OVER, and exits 1 when any row is over.
"""
from __future__ import annotations

import argparse
import json
import sys

CAP = 300


def count_words(text: str) -> int:
    return len(text.split())


def _result_text(res) -> str:
    return res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)


def journal_report(path: str, cap: int) -> int:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError as e:
        print("check-worker-return: cannot read %s: %s" % (path, e), file=sys.stderr)
        return 2
    labels, rows = {}, []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") == "started" and rec.get("agentId"):
            labels[rec["agentId"]] = rec.get("label") or rec["agentId"]
        elif rec.get("type") == "result" and "result" in rec:
            aid = rec.get("agentId") or "?"
            rows.append((labels.get(aid, aid), count_words(_result_text(rec["result"]))))
    over = 0
    for label, n in rows:
        flag = "OVER" if n > cap else "ok"
        over += n > cap
        print("%-4s %6d  %s" % (flag, n, label))
    print("%d results, %d over the %d-word cap" % (len(rows), over, cap))
    return 1 if over else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="check-worker-return", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", default="-", help="the worker return; stdin when omitted or -")
    ap.add_argument("--max", type=int, default=CAP, help="word cap (default %(default)s)")
    ap.add_argument("--journal", metavar="JOURNAL", help="report every agent result in a Workflow journal.jsonl")
    a = ap.parse_args(argv)
    if a.journal:
        return journal_report(a.journal, a.max)
    try:
        if a.path == "-":
            text = sys.stdin.read()
        else:
            with open(a.path, encoding="utf-8", errors="replace") as f:
                text = f.read()
    except OSError as e:
        print("check-worker-return: cannot read %s: %s" % (a.path, e), file=sys.stderr)
        return 2
    n = count_words(text)
    if n > a.max:
        print("OVER: %d words, cap %d. Move the detail to the FINDINGS file and return its path." % (n, a.max))
        return 1
    print("OK: %d words, cap %d" % (n, a.max))
    return 0


if __name__ == "__main__":
    sys.exit(main())
