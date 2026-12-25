"""`ps -o args=` is cut to $COLUMNS unless it gets -ww (test-speed PARALLEL.md failure 3, 2026-12-14).

watch-run checked that an armed watcher's pid still runs watch-run with `ps -p PID -o args= | grep -q watch-run`. procps cuts
`args` to $COLUMNS even when stdout is a pipe, and an xdist worker (or any shell with COLUMNS exported) sets COLUMNS=80. With a
checkout path longer than about 70 characters the name fell off the end, so a second watcher with a live id was accepted
(exit 65, not 64). Every `ps` that reads a command line now passes -ww.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
from pathlib import Path
from settle import armed

REPO = Path(__file__).resolve().parent.parent
WR = REPO / "tools" / "fleet" / "bin" / "watch-run"

# A ps call that prints the command line: an args, command or cmd column.
_PS_ARGS = re.compile(r"""\bps\b[^|;\n]*?-o\s*['"]?(?:[a-z,]*,)?(?:args|command|cmd)\b|["']ps["'][^\]\n]*["'](?:args|command|cmd)=""")
# Files still waiting for the -ww fix. Empty since the round-10 merge fixed fleet-seat-keys. Add a file only with a named owner.
_PENDING: set[str] = set()


def _ps_calls(line):
    """Round 14 (r10 LAZY L10-4, ARC-026): each ps call on a line, alone. The old check took the whole line, so a second
    ps on it (fleet-reap-idle reads `ps -o args=` twice) passed on the first one's -ww. A call ends at the next |, ;, &&,
    ] or ), or at the next ps."""
    starts = [m.start() for m in re.finditer(r"\bps\b|[\"']ps[\"']", line)]
    for n, a in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(line)
        seg = re.split(r"\||;|&&|\]|\)", line[a:end], maxsplit=1)[0]
        if _PS_ARGS.search(seg):
            yield seg


def _ps_lines(root=REPO):
    out = []
    for p in sorted(f for d in ("tools", "claude-tree/hooks") for f in (root / d).rglob("*")):
        if not p.is_file() or p.suffix in (".md", ".js", ".map", ".css", ".html", ".json", ".png", ".svg") or "node_modules" in p.parts:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for seg in _ps_calls(line):
                out.append((str(p.relative_to(root)), n, seg.strip()))
    return out


def test_every_ps_that_reads_a_command_line_asks_for_full_width():
    bad = [f"{f}:{n}: {t}" for f, n, t in _ps_lines() if "-ww" not in t and "\"-ww\"" not in t and f not in _PENDING]
    assert not bad, "ps -o args/command/cmd without -ww is cut to $COLUMNS:\n" + "\n".join(bad)


def test_a_second_ps_on_one_line_is_checked_on_its_own(tmp_path):
    """ARC-026: the line holds two command-line reads, the first with -ww and the second without. The second is cut to
    $COLUMNS, so the check must name it."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "claude-tree" / "hooks").mkdir(parents=True)
    (tmp_path / "tools" / "reap").write_text('a=$(ps -ww -o args= -p "$p"); b=$(ps -o args= --ppid "$p")\n'
                                             'c = subprocess.run(["ps", "-ww", "-o", "args=", "-p", p]); d = subprocess.run(["ps", "-o", "args=", "-p", p])\n')
    bad = [t for _, _, t in _ps_lines(tmp_path) if "-ww" not in t and "\"-ww\"" not in t]
    assert len(bad) == 2 and "--ppid" in bad[0] and '"ps", "-o"' in bad[1], bad


def test_the_pending_list_names_only_files_that_still_need_the_fix():
    still = {f for f, _, t in _ps_lines() if "-ww" not in t}
    stale = sorted(_PENDING - still)
    assert not stale, f"these files are fixed now; drop them from _PENDING: {stale}"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_second_watcher_is_refused_under_a_long_path_and_columns_80(tmp_path):
    deep = tmp_path / ("d" * 90)
    deep.mkdir()
    link = deep / "watch-run"
    link.symlink_to(WR)  # watch-run resolves its own lib through readlink -f, while ps shows the long path it was started by
    env = dict(os.environ, WATCH_RUN_REGISTRY=str(tmp_path / "reg"), COLUMNS="80")
    (tmp_path / "reg").mkdir()
    p = subprocess.Popen([str(link), "--id", "dup", "--no-push", "--ok", "exit 1", "--timeout", "60", "--interval", "1"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    try:
        armed(tmp_path / "reg", "dup")
        q = subprocess.run([str(link), "--id", "dup", "--no-push", "--ok", "true"], capture_output=True, text=True, env=env, timeout=20)
        assert q.returncode == 64 and "already armed" in q.stderr, (q.returncode, q.stderr)
    finally:
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=10)
