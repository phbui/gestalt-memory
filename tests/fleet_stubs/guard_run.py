"""Run a safety guard hook the way Claude Code does, for every test that asks what it answers."""
import json
import subprocess


def run_guard(script, payload, **kw):
    """(denied, stdout) of the hook `script` on one payload. `kw` goes to subprocess.run (env, cwd, timeout).

    A deny is JSON on stdout with exit 0, and an allow is silence with exit 0. A guard that crashed is silent on stdout too, so an
    "allowed" row stayed green on a broken guard (2026-12-24). Any other exit code, or a word on stderr, fails here."""
    p = subprocess.run(["bash", str(script)], input=json.dumps(payload), capture_output=True, text=True, **{"timeout": 60, **kw})
    assert p.returncode == 0 and not p.stderr, "the guard broke on %s: exit %d, stderr %s" % (payload.get("tool_input"), p.returncode, p.stderr[-400:])
    return '"deny"' in p.stdout, p.stdout
