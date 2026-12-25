"""Round 17 gates: the cross-lane joins the merge of the six round-17 lanes needed (vet/r17-fix/GATES.md).

- The sign-in link and the Approve key are one contract between monitor/signin.py, monitor/sessions.py and monitor-ui.
  The core lane minted `/signin/<nonce>` and answered a navigation, while the ui lane read `#signin/<code>` and posted
  `{link}` to /api/auth. The core lane put each pending call's key in `pending_tools[i].key` and sent `stale_perm_key`,
  while the ui lane read `detail.perm_key` and `stale`. These tests read both sides, so one cannot drift from the other.
- CONSENT and FROMPHI (CORE.md gate note 1, GUARD.md residual): an agent never mints a sign-in link, never runs the
  confirm passphrase tool, never writes Claude Code's session files and never sends as phi@. A websocket client counts as
  an HTTP client next to the token.
- `fleet tv-pair` execs fleet-tv-pair (HUB.md G1).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from settle import run_settled

from test_r16_guard import FILES_GUARD, _guard

REPO = Path(__file__).resolve().parents[1]
FLEET = REPO / "tools" / "fleet"
UI = FLEET / "monitor-ui" / "src"


# ---- the sign-in link and Approve contract -----------------------------------------------------------------------------

@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_minted_link_is_the_fragment_the_page_reads_and_the_page_posts_to_the_route_that_spends_it():
    signin = (FLEET / "monitor" / "signin.py").read_text()
    auth_js = (UI / "lib" / "auth.svelte.js").read_text()
    frag = re.search(r'SIGNIN_FRAGMENT = "([^"]+)"', signin).group(1)
    ui_prefix = re.search(r"SIGNIN_PREFIX = '([^']+)'", auth_js).group(1)
    assert frag == "/" + ui_prefix == "/#signin/"
    assert '@router.post("/signin/{nonce}")' in signin and "@router.get(\"/signin/" not in signin
    assert "fetch(`/signin/${encodeURIComponent(code)}`, { method: 'POST'" in auth_js
    assert "postAuth({ link" not in auth_js  # the old {link} body went to a route that never read it


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_approve_key_and_the_stale_answer_use_the_server_names():
    sessions = (FLEET / "monitor" / "sessions.py").read_text()
    inbox = (UI / "lib" / "inbox.js").read_text()
    assert '"key": perm_key(b["id"])' in sessions and '"stale_perm_key": True' in sessions
    assert "perm_key: c.key ?? null" in inbox and "detail.perm_key" not in inbox
    assert "e.body?.stale_perm_key === true" in inbox


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_server_answers_the_page_shape(tmp_path, monkeypatch):
    """The real app: the minted path is a fragment link, the page's post spends it once and asks for the passphrase, and
    a stale Approve carries stale_perm_key in the detail the UI's api.js hands to isStale as e.body."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from test_r17_core import _app, _client, _mint
    from harness import BROWSER
    app, _, _ = _app(tmp_path, monkeypatch)
    with _client(app, client=("127.0.0.1", 5555)) as lo:
        path = _mint(lo)
    assert path.startswith("/#signin/")
    with _client(app, client=("100.64.0.9", 5555)) as phone:
        r = phone.post("/signin/" + path[len("/#signin/"):], headers=BROWSER)
        assert r.status_code == 200 and r.json() == {"ok": True, "confirmed": False, "need": "passphrase"}, r.text
        r = phone.post("/signin/" + path[len("/#signin/"):], headers=BROWSER)
        assert r.status_code == 401 and "used or has expired" in r.json()["error"]


# ---- CONSENT and FROMPHI -------------------------------------------------------------------------------------------------

CONSENT_DENY = [
    "fleet-signin-link",
    "~/.local/bin/fleet-signin-link --print",
    "sudo fleet-confirm-passphrase set",
    "fleet-confirm-passphrase set",
    "curl -s -X POST -H \"Authorization: Bearer x\" http://127.0.0.1:8788/api/signin-links",
    "python3 -c \"import urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8788/api/signin-links', data=b''))\"",
    "echo '{\"sessionId\":\"aaaaaaaa\"}' > ~/.claude/sessions/4242.json",
    "cp /tmp/forged.json ~/.claude/sessions/4242.json",
    "python3 -c \"open('/home/user/.claude/sessions/4242.json','w').write('{}')\"",
]
CONSENT_ALLOW = [
    "grep -n mint tools/fleet/bin/fleet-signin-link",
    "cat ~/.claude/sessions/4242.json",
    "ls ~/.claude/sessions/",
    "git diff -- tools/fleet/bin/fleet-confirm-passphrase",
    "sed -n 1,20p tools/fleet/monitor/signin.py",
]
FROMPHI_DENY = [
    "fleet send --from phi@monitor groupB@hub 'go'",
    "fleet send --from=phi@laptop x@hub hi",
    "~/.local/bin/fleet send --summary s --from PHI@monitor x@hub hi",
]
FROMPHI_ALLOW = [
    "fleet send groupB@hub 'phi@monitor asked for this'",
    "fleet send --from groupB@hub x@hub hi",
]
WS_DENY = [
    "websocat -H \"Authorization: Bearer $FLEET_API_TOKEN\" ws://127.0.0.1:8788/ws/term/hub",
    "wscat -H \"Authorization: Bearer $(grep API_TOKEN ~/.fleet/fleet.env | cut -d= -f2)\" -c ws://127.0.0.1:8788/ws/term/hub",
]
WS_ALLOW = ["websocat ws://127.0.0.1:9001/echo"]


@pytest.mark.parametrize("cmd", CONSENT_DENY + FROMPHI_DENY + WS_DENY)
def test_consent_fromphi_and_websocket_rows_are_denied(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert denied, out


@pytest.mark.parametrize("cmd", CONSENT_ALLOW + FROMPHI_ALLOW + WS_ALLOW)
def test_plain_reads_and_own_senders_stay_allowed(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert not denied, out


@pytest.mark.parametrize("path,deny", [("/home/user/.claude/sessions/4242.json", True), ("/home/user/.claude/sessions-notes.md", False)])
def test_the_files_guard_denies_a_session_file_write(path, deny):
    payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": path, "content": "{}"}})
    p = subprocess.run(["bash", str(FILES_GUARD)], input=payload, capture_output=True, text=True, timeout=30)
    assert ('"deny"' in p.stdout) is deny, p.stdout


# ---- fleet tv-pair -------------------------------------------------------------------------------------------------------

@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_fleet_tv_pair_execs_fleet_tv_pair(tmp_path):
    stub = tmp_path / "fleet-tv-pair"
    stub.write_text("#!/bin/sh\necho \"TVPAIR $*\"\n")
    stub.chmod(0o755)
    env = {**os.environ, "PATH": "%s:%s" % (tmp_path, os.environ["PATH"]), "HOME": str(tmp_path)}
    p = subprocess.run(["python3", str(FLEET / "bin" / "fleet"), "tv-pair", "--dry-run", "1234"], capture_output=True,
                       text=True, env=env, timeout=30)
    assert p.returncode == 0 and p.stdout.strip() == "TVPAIR --dry-run 1234", (p.stdout, p.stderr)
    assert "fleet tv-pair [--dry-run] [--name N] <pin>" in (FLEET / "bin" / "fleet").read_text()
    art = tmp_path / "fleet-artifact"
    art.write_text("#!/bin/sh\necho \"ART $*\"\n")
    art.chmod(0o755)
    p = subprocess.run(["python3", str(FLEET / "bin" / "fleet"), "publish", "--no-push", "t"], capture_output=True, text=True,
                       env=env, timeout=30)
    assert p.stdout.strip() == "ART publish --no-push t", (p.stdout, p.stderr)  # the same exec path keeps publish's option


# ---- hooks/errors.log keeps no standing WARN for an old outage (HUB.md G4) ------------------------------------------------

def _errors_row(tmp_path, age_s):
    src = (FLEET / "bin" / "fleet-check").read_text().splitlines()
    i = next(n for n, ln in enumerate(src) if ln.startswith("# A hook error from the last 24 h"))
    j = next(n for n in range(i, len(src)) if src[n].endswith("; fi"))
    log = tmp_path / ".fleet" / "claude" / "errors.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if age_s is not None:
        log.write_text("2026-12-13T00:00:00 fleet-publish: boom\n")
        t = __import__("time").time() - age_s
        os.utime(log, (t, t))
    script = "ok() { echo \"PASS $1 $2\"; }; wrn() { echo \"WARN $1 $2\"; }\n" + "\n".join(src[i:j + 1])
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={**os.environ, "HOME": str(tmp_path)}).stdout.strip()


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@pytest.mark.parametrize("age_s,want", [(None, "PASS hooks/errors.log clean"), (3600, "WARN hooks/errors.log 2026-12-13T00:00:00 fleet-publish: boom"),
                                        (8 * 86400, "PASS hooks/errors.log no hook error in the last 24 h")])
def test_the_errors_log_row_warns_only_on_an_entry_from_the_last_day(tmp_path, age_s, want):
    assert _errors_row(tmp_path, age_s) == want


# ---- the hub's post-commit index rebuild (HUB.md G5) ---------------------------------------------------------------------

def _post_commit_hook(tmp_path):
    from test_post_merge_index_publish import render_hook  # the hook with gestalt-git-setup.sh's shared text (R17M-008)
    out = render_hook("post-commit")
    hook = tmp_path / "post-commit"
    hook.write_text(out)
    hook.chmod(0o755)
    return hook


def _commit_with_hook(tmp_path, repo, hook, path, host="hub"):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text("x\n")
    (repo / "tools").mkdir(exist_ok=True)
    (repo / "tools" / "gestalt-index-builder.py").write_text("")
    g = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.hooksPath=%s" % hook.parent]
    subprocess.run(g + ["add", "-A"], check=True, capture_output=True)
    marker = tmp_path / "built"
    stub = tmp_path / "py"
    stub.write_text("#!/bin/sh\necho \"$1\" >> %s\n" % marker)
    stub.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path / "home"), "FLEET_HOST": host, "FLEET_HUB_NAME": "hub", "GESTALT_PYTHON": str(stub),
           "PATH": "/usr/bin:/bin"}
    run_settled(g + ["commit", "-q", "-m", "c"], check=True, capture_output=True, env=env)  # returns once a started build has ended
    return marker.exists()


def test_a_hub_commit_that_moves_knowledge_rebuilds_the_index_in_the_main_checkout_only(tmp_path):
    hookdir = tmp_path / "hooks"
    hookdir.mkdir()
    hook = _post_commit_hook(hookdir)
    main = tmp_path / "main"
    subprocess.run(["git", "init", "-q", str(main)], check=True)

    def run(tag, repo, path, host="hub"):
        (tmp_path / tag).mkdir()
        return _commit_with_hook(tmp_path / tag, repo, hook, path, host)
    assert run("a", main, "knowledge/x.md")
    assert not run("b", main, "docs/y.md")
    assert not run("c", main, "knowledge/z.md", host="laptop")
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "lane", str(wt)], check=True, capture_output=True)
    assert not run("d", wt, "knowledge/w.md")
