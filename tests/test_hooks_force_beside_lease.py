"""r22: `git push --force --force-with-lease` passed the guard, because the lease form was allowed before the --force deny ran."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parent.parent / "claude-tree" / "hooks" / "safety-guard-bash.sh"


@pytest.mark.parametrize("cmd,denied", [
    ("git push --force --force-with-lease origin feat", True),
    ("git push --force-with-lease --force origin feat", True),
    ("git push --force-with-lease -f origin feat", True),
    ("git push --force-with-lease origin feat", False),
    ("git push --force-with-lease=feat:abc123 origin feat", False),
    ("git push --force-with-lease origin fix-f", False),
    ("cd /tmp && git push --force-with-lease origin feat", False),
    ("git push --force-with-lease origin feat && git reset --hard HEAD~3", True),
    ("git push --force-with-lease origin feat; rm -rf ~", True),
    ("git push --force-with-lease origin feat && git clean -fd", True),
])
def test_a_bare_force_beside_the_lease_is_denied(tmp_path, cmd, denied):
    r = subprocess.run(["bash", str(GUARD)], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(tmp_path)}),
                       capture_output=True, text=True, env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})
    assert ('"deny"' in r.stdout) is denied, r.stdout + r.stderr
