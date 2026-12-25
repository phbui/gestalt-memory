#!/usr/bin/env python3
"""cc-inventory: every Claude Code-specific interface in the tree, by file:line, each with its owner (SELF-001).

  python3 tools/ci/cc-inventory.py            print the live inventory
  python3 tools/ci/cc-inventory.py --write    write it to tools/fleet/docs/cc-inventory.txt
  python3 tools/ci/cc-inventory.py --check    exit 1 when the committed file differs from the live one, or a row is unowned

A row is "<path>:<line> <interface> <owner>". The interfaces are the KINDS below. The owners come from the table under
"## Inventory owners" in tools/fleet/docs/SELF-HOSTING.md: the first path glob that matches a row's path names its owner.
A row whose path no glob matches gets the owner UNOWNED, and --check fails on it. tests/test_r17_self_hosting.py runs the
same checks. Stdlib only.
"""
from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "tools" / "fleet" / "docs" / "SELF-HOSTING.md"
OUT = ROOT / "tools" / "fleet" / "docs" / "cc-inventory.txt"

# Interfaces found line by line in code and config. One row per matching line and kind.
KINDS = [
    ("hook-output", r"hookSpecificOutput|permissionDecision",
     "the hook reply dialect: Claude Code reads hookSpecificOutput.permissionDecision, Hermes a top-level decision"),
    ("hook-input", r"hook_event_name|transcript_path|[\"'.\[]tool_input\b|[\"'.\[]tool_name\b",
     "the hook stdin JSON: tool_name, tool_input, hook_event_name, transcript_path"),
    ("env", r"\bCLAUDE_CODE_[A-Z_]+|\bCLAUDE_PROJECT_DIR\b|\bCLAUDE_PLUGIN_ROOT\b|\bCLAUDECODE\b|\bCLAUDE_CONFIG_DIR\b",
     "environment variables Claude Code sets or reads"),
    ("transcript", r"\.claude/projects", "session transcripts under ~/.claude/projects"),
    ("settings", r"\.claude/settings(?:\.local)?\.json", "Claude Code settings files"),
    ("claude-dir", r"\.claude/(?:skills|rules|agents|commands|hooks|sessions|todos|plugins)\b",
     "Claude Code's per-user folders: skills, rules, agents, commands, hooks, sessions"),
    ("cli", r"\bclaude\s+(?:-p\b|--print\b|--resume\b|--continue\b|--session-id\b|--permission-mode\b|"
            r"--append-system-prompt\b|--output-format\b|--settings\b|--model\b|--dangerously)",
     "the claude binary's command line"),
    ("inbox", r"cc-socks", "the cc-socks inbox socket a native message lands through"),
    ("workflow", r"subagents/workflows", "the Workflow tool's run folders"),
]
# Interfaces found by file shape, one row per file.
SETTINGS = "claude-tree/settings.json"


def hook_events(text: str) -> list[str]:
    """The hook events claude-tree/settings.json registers: the keys of its "hooks" object."""
    try:
        return sorted((json.loads(text).get("hooks") or {}).keys())
    except (ValueError, AttributeError):
        return []

# Left out, each for a reason. Tests follow the code they test. Prose (Markdown, HTML, text) describes interfaces and
# defines none, except the Claude Code formats listed by file shape below. knowledge/ and personal/ are git-crypt notes.
# .cursor/ is the generated mirror of claude-tree/ (tools/sync-cursor-tree.py). The monitor's static bundle is built
# from monitor-ui/src, which is scanned. This file holds every pattern, and the inventory holds every row.
SKIP_PREFIX = ("tests/", "knowledge/", "personal/", "evals/", ".cursor/", "tools/fleet/monitor/static/")
SKIP_PART = ("/tests/",)
SKIP_SUFFIX = (".md", ".mdc", ".html", ".txt", ".jsonl", ".csv", ".ipynb", ".svg", ".png", ".jpg", ".pdf", ".lock")
SKIP_FILE = ("tools/ci/cc-inventory.py",)


def _files() -> list[str]:
    """The tracked files only (R17M-027): an untracked scratch file is not part of the tree, so it never changes the
    inventory or fails the check on a dirty checkout. A new file counts once it is added."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached"], capture_output=True, check=True).stdout
    return sorted(p for p in out.decode().split("\0") if p)


def _text(rel: str) -> str | None:
    p = ROOT / rel
    try:
        raw = p.read_bytes()
    except OSError:
        return None  # listed but absent in this checkout (a sparse or partial tree)
    if b"\0" in raw[:8192]:
        return None
    return raw.decode("utf-8", "replace")


def scan() -> list[tuple[str, int, str]]:
    """(path, line, kind) for every interface, sorted."""
    rows: set[tuple[str, int, str]] = set()
    pats = [(k, re.compile(rx)) for k, rx, _ in KINDS]
    for rel in _files():
        shape = None
        if re.fullmatch(r"claude-tree/skills/[^/]+/SKILL\.md", rel):
            shape = "skill"
        elif re.fullmatch(r"claude-tree/agents/[^/]+\.md", rel):
            shape = "agent"
        elif re.fullmatch(r"claude-tree/rules/[^/]+\.md", rel):
            shape = "rule-paths"
        if shape:
            text = _text(rel) or ""
            if shape == "rule-paths":
                for n, line in enumerate(text.splitlines(), 1):
                    if line.startswith("paths:"):
                        rows.add((rel, n, shape))
                        break
            else:
                rows.add((rel, 1, shape))
            continue
        if (rel.startswith(SKIP_PREFIX) or any(s in "/" + rel for s in SKIP_PART) or rel.endswith(SKIP_SUFFIX)
                or rel in SKIP_FILE):
            continue
        text = _text(rel)
        if text is None:
            continue
        events = hook_events(text) if rel == SETTINGS else []
        for n, line in enumerate(text.splitlines(), 1):
            bare = line.lstrip()
            if (bare.startswith("#") and not bare.startswith("#!")) or bare.startswith("//"):
                continue  # a comment names an interface and defines none
            for kind, rx in pats:
                if rx.search(line):
                    rows.add((rel, n, kind))
            if events and re.search(r'"(?:%s)"\s*:\s*\[' % "|".join(map(re.escape, events)), line):
                rows.add((rel, n, "hook-event"))
            if rel == SETTINGS and re.search(r'"(?:permissions|statusLine|enabledPlugins|env)"\s*:', line):
                rows.add((rel, n, "settings-key"))
            if rel == SETTINGS and re.search(r'"matcher"\s*:', line):
                rows.add((rel, n, "hook-matcher"))
            if rel == SETTINGS and re.search(r'"command"\s*:', line):
                rows.add((rel, n, "hook-command"))
    return sorted(rows)


SHAPE_KINDS = {
    "skill": "a Claude Code skill (SKILL.md frontmatter)",
    "agent": "a Claude Code subagent definition",
    "rule-paths": "a path-scoped rule (paths: frontmatter), which Claude Code loads on a matching file",
    "hook-event": "a hook event registered in claude-tree/settings.json",
    "settings-key": "a Claude Code settings key: permissions, statusLine, enabledPlugins, env",
    "hook-matcher": "a hook's tool matcher in claude-tree/settings.json, in Claude Code tool names",
    "hook-command": "a hook command registered in claude-tree/settings.json",
}


def owners(doc: str | None = None) -> list[tuple[str, str]]:
    """(glob, owner) rows of the "## Inventory owners" table in SELF-HOSTING.md, in order."""
    text = doc if doc is not None else (DOC.read_text() if DOC.exists() else "")
    m = re.search(r"(?ms)^## Inventory owners\n(.*?)(?=^## |\Z)", text)
    rows = []
    for line in (m.group(1) if m else "").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0].startswith("`") and cells[0].endswith("`"):
            rows.append((cells[0].strip("`"), cells[1]))
    return rows


def owner_of(path: str, table: list[tuple[str, str]]) -> str:
    for glob, who in table:
        if fnmatch.fnmatchcase(path, glob):
            return who
    return "UNOWNED"


def inventory(doc: str | None = None) -> list[str]:
    table = owners(doc)
    return ["%s:%d %s %s" % (p, n, k, owner_of(p, table)) for p, n, k in scan()]


def render(rows: list[str]) -> str:
    head = ["# Claude Code-specific interfaces in this tree, one per line: <path>:<line> <interface> <owner>.",
            "# Generated by tools/ci/cc-inventory.py --write. Owners: tools/fleet/docs/SELF-HOSTING.md, Inventory owners.",
            "# Interfaces:"]
    head += ["#   %s: %s" % (k, why) for k, _, why in KINDS]
    head += ["#   %s: %s" % (k, why) for k, why in SHAPE_KINDS.items()]
    return "\n".join(head + rows) + "\n"


def main(argv: list[str]) -> int:
    rows = inventory()
    if "--write" in argv:
        OUT.write_text(render(rows))
        print("wrote %s: %d rows" % (OUT.relative_to(ROOT), len(rows)))
        return 0
    if "--check" in argv:
        bad = [r for r in rows if r.endswith(" UNOWNED")]
        have = OUT.read_text() if OUT.exists() else ""
        if have != render(rows):
            old = {ln for ln in have.splitlines() if not ln.startswith("#")}
            new = set(rows)
            for ln in sorted(new - old)[:20]:
                print("+ " + ln)
            for ln in sorted(old - new)[:20]:
                print("- " + ln)
            print("cc-inventory: %s is stale. Run: python3 tools/ci/cc-inventory.py --write" % OUT.relative_to(ROOT))
            return 1
        if bad:
            print("\n".join(bad[:20]))
            print("cc-inventory: %d rows have no owner. Add a glob to SELF-HOSTING.md, Inventory owners" % len(bad))
            return 1
        print("cc-inventory: %d rows, every row owned" % len(rows))
        return 0
    sys.stdout.write(render(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
