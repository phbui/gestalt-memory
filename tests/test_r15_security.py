"""Round 15 security lane: V1 (keystroke powers), V2 and V8 (hook denies), V3 (the runner seals its mounts), EDGE-119 and
MRG12-021 (broker users and password file). Each test names the row it guards and failed on 1d3747be (SECURITY.md in
vet/r15-fix quotes both runs)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from settle import until

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(REPO / "tools" / "fleet"))
sys.path.insert(0, str(REPO / "tools" / "fleet" / "lib"))
sys.path.insert(0, str(TESTS / "monitor_fixtures"))  # R17M-035: harness, before any test imports it (the file runs alone)

SUITE = REPO / "tools" / "ci" / "suite-parallel.sh"


# ---------------------------------------------------------------- V3: the runner itself seals the run

def test_the_runner_seals_the_host_sockets_before_the_run(tmp_path):
    """V3 (MRG12-022, EDGE-109): test_seal_mounts_hide_the_host_sockets runs seal-mounts.sh by hand, so it stayed green with
    suite-parallel.sh's call to it deleted. This runs the runner's own pid-1 script (the "inner" mode writes the very
    inner.sh a run uses) with a probe as stage 2: the probe must see no host socket and no tmux or inbox folder entry."""
    if subprocess.run(["unshare", "-rmC", "--pid", "--fork", "--mount-proc", "true"], capture_output=True).returncode != 0:
        pytest.skip("no user namespaces here")
    out = tmp_path / "run"
    r = subprocess.run(["bash", str(SUITE), "inner", "--out", str(out), "--net", "host"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    inner = (out / "inner.sh").read_text()
    lines = inner.splitlines()
    seal = [i for i, l in enumerate(lines) if "seal-mounts.sh" in l and not l.lstrip().startswith("#")]
    run = [i for i, l in enumerate(lines) if l.startswith("exec unshare")]
    assert seal and run and seal[0] < run[0], inner
    uid = os.getuid()
    (out / "stage2.sh").write_text(
        "echo PROBE-RAN\n"
        "for d in /tmp/tmux-%d /run/user/%d /run/WSL /run/containerd /run/docker /run/tmux; do\n"
        "  [ -d \"$d\" ] && ls -A \"$d\" | sed \"s#^#ENTRY $d/#\"\n"
        "done\n"
        "for s in /run/*.sock /run/*/*.sock; do [ -S \"$s\" ] && echo SOCKET $s; done\n"
        "exit 0\n" % (uid, uid))
    p = subprocess.run(["unshare", "-rmC", "--pid", "--fork", "--mount-proc", "/bin/bash", str(out / "inner.sh")],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, (p.returncode, p.stderr)
    assert "PROBE-RAN" in p.stdout, p.stdout
    leaks = [l for l in p.stdout.splitlines() if l.startswith(("ENTRY", "SOCKET"))]
    assert leaks == [], leaks


# ---------------------------------------------------------------- V1: keystroke powers need the page's confirmed session

T3 = "/api/sessions/claude-GitHub-3@hub/send"  # the fixture seat: sid bbbbbbbb on hub
BROWSER = {"origin": "http://testserver", "sec-fetch-site": "same-origin", "sec-fetch-mode": "cors"}


def _app(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    sys.path.insert(0, str(TESTS / "monitor_fixtures"))
    from harness import make_app
    from monitor import procs
    app, _ = make_app(tmp_path, this_host="hub")
    typed: list = []
    monkeypatch.setattr(procs, "on_host", lambda *a, **k: typed.append(a) or procs.Result(0, "", ""))
    monkeypatch.setattr(procs, "run", lambda *a, **k: typed.append(a) or procs.Result(0, '{"corr": "m-1"}', ""))
    return app, typed


def _bearer():
    from harness import AUTH
    return AUTH


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_bearer_token_alone_types_no_run_line(tmp_path, monkeypatch):
    """V1 (SECURITY-1, SONNET-BLIND-1 #2): POST {"run": ..., "enter": true} with only the bearer from fleet.env typed
    `! <line>` plus Enter into a seat. Refused now, and nothing is typed."""
    from fastapi.testclient import TestClient
    app, typed = _app(tmp_path, monkeypatch)
    with TestClient(app, headers=_bearer()) as c:
        for body in ({"run": "touch /tmp/pwned", "enter": True}, {"run": "touch /tmp/pwned"},
                     {"run": "touch /tmp/pwned", "enter": True, "confirm": "bbbbbbbb@hub"}):
            r = c.post(T3, json={"expect_sid": "bbbbbbbb", **body})
            assert r.status_code == 403, (body, r.status_code, r.text)
        assert typed == []
        assert c.post(T3, json={"key": "Enter", "expect_sid": "bbbbbbbb"}).status_code == 200  # other keys keep the token rule


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_cookie_the_bearer_minted_presses_nothing(tmp_path, monkeypatch):
    """V1 (AG14-2, MRG12-014 HOLLOW): /api/auth minted a cookie for any bearer, so Approve cost one extra call. A script's
    mint is a plain session now, and it presses neither Approve nor RUN, even with browser headers forged on the press."""
    from fastapi.testclient import TestClient
    app, typed = _app(tmp_path, monkeypatch)
    with TestClient(app) as c:
        r = c.post("/api/auth", headers=_bearer())
        assert r.status_code == 200 and r.json()["confirmed"] is False, r.text
        for hdrs in ({}, BROWSER):
            r = c.post(T3, json={"key": "approve", "expect_sid": "bbbbbbbb"}, headers=hdrs)
            assert r.status_code == 403 and "confirmed session" in r.text, r.text
            r = c.post(T3, json={"run": "ls", "enter": True, "expect_sid": "bbbbbbbb", "confirm": "bbbbbbbb@hub"}, headers=hdrs)
            assert r.status_code == 403, r.text
        assert typed == []


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_page_sign_in_confirms_and_run_needs_its_confirm_step(tmp_path, monkeypatch):
    """V1, SEC-1: the page's own sign-in (same-origin fetch with the typed token and the confirm passphrase) gets a
    confirmed session. From the page, with no Authorization header, Approve and RUN work; RUN needs confirm ==
    <sid8>@<host>; a press that carries the bearer is refused even beside the confirmed cookie."""
    from fastapi.testclient import TestClient
    from harness import PASSPHRASE, open_dialog
    app, typed = _app(tmp_path, monkeypatch)
    pk = open_dialog(monkeypatch)
    with TestClient(app) as c:
        r = c.post("/api/auth", headers={**_bearer(), **BROWSER}, json={"passphrase": PASSPHRASE})
        assert r.status_code == 200 and r.json()["confirmed"] is True, r.text
        assert c.post(T3, json={"key": "approve", "expect_sid": "bbbbbbbb", "perm_key": pk}, headers=BROWSER).status_code == 200
        r = c.post(T3, json={"run": "uptime", "enter": True, "expect_sid": "bbbbbbbb"}, headers=BROWSER)
        assert r.status_code == 400 and "confirm must equal" in r.text, r.text
        n = len(typed)
        r = c.post(T3, json={"run": "uptime", "enter": True, "expect_sid": "bbbbbbbb", "confirm": "bbbbbbbb@hub"}, headers=BROWSER)
        assert r.status_code == 200 and len(typed) == n + 1, r.text
        r = c.post(T3, json={"key": "approve", "expect_sid": "bbbbbbbb", "perm_key": pk}, headers={**BROWSER, **_bearer()})
        assert r.status_code == 403 and "bearer" in r.text, r.text
        r = c.post(T3, json={"key": "approve", "expect_sid": "bbbbbbbb", "perm_key": pk}, headers={"origin": "http://evil.example"})
        assert r.status_code == 403, r.text


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_page_start_up_check_confirms_nothing_without_the_passphrase(tmp_path, monkeypatch):
    """SEC-1 (supersedes V1's start-up upgrade): the page's cookie-only start-up check renews a session but never confirms
    one, because the page's headers are what a script forges. The passphrase sign-in confirms it, and the start-up check
    keeps a confirmed one confirmed (AUTH-001)."""
    from fastapi.testclient import TestClient
    from harness import PASSPHRASE, open_dialog
    from monitor import auth
    app, typed = _app(tmp_path, monkeypatch)
    pk = open_dialog(monkeypatch)
    with TestClient(app) as c:
        assert c.post("/api/auth", headers=_bearer()).json()["confirmed"] is False
        assert c.post("/api/auth").json()["confirmed"] is False
        assert c.post("/api/auth", headers=BROWSER).json()["confirmed"] is False
        assert c.post(T3, json={"key": "approve", "expect_sid": "bbbbbbbb", "perm_key": pk}, headers=BROWSER).status_code == 403
        assert c.post("/api/auth", headers=BROWSER, json={"passphrase": PASSPHRASE}).json()["confirmed"] is True
        assert c.post("/api/auth", headers=BROWSER).json()["confirmed"] is True
        assert auth.session_confirmed(c.cookies.get(auth.SESSION_COOKIE), app.state.ctx.cfg.api_token, secret=app.state.ctx.confirm)
        assert c.post(T3, json={"key": "approve", "expect_sid": "bbbbbbbb", "perm_key": pk}, headers=BROWSER).status_code == 200


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_a_confirmed_login_stays_confirmed_through_renewal_and_dies_with_logout(tmp_path, monkeypatch):
    """V1, SEC-1: renewal keeps the nonce and its tag, so the mark lasts as long as the login (AUTH-001), and logout
    revokes it (R13V-024). Without the passphrase-derived key no confirmed session can be minted at all."""
    from harness import PASSPHRASE, write_confirm_hash
    from monitor import auth, confirm
    monkeypatch.setenv("FLEET_ENV", str(tmp_path / "fleet.env"))
    monkeypatch.setenv("FLEET_SESSION_REVOKED", str(tmp_path / "revoked.json"))
    tok = "t" * 32
    sec = confirm.ConfirmSecret(str(write_confirm_hash(tmp_path / "confirm")))
    with pytest.raises(ValueError):
        auth.mint_session(tok, confirmed=True, secret=sec)  # no sign-in yet: no key
    assert sec.verify(PASSPHRASE)
    v = auth.mint_session(tok, now=1_000_000, confirmed=True, secret=sec)
    assert v.split(".")[3].startswith(auth.CONFIRMED_PREFIX)
    plain = auth.mint_session(tok)
    assert not auth.session_confirmed(plain, tok, secret=sec) and not plain.split(".")[3].startswith(auth.CONFIRMED_PREFIX)
    now = 1_000_000 + 6 * 86400
    renewed = auth.renew_session(v, tok, now=now)
    assert renewed and auth.session_confirmed(renewed, tok, now=now, secret=sec)
    fresh = auth.mint_session(tok, confirmed=True, secret=sec)
    assert auth.revoke_session(fresh, tok) and not auth.session_confirmed(fresh, tok, secret=sec)


# ---------------------------------------------------------------- vet/r15-security-hook-patch.diff (V1, V2, V8)

PATCH = "vet/r15-security-hook-patch.diff"
BASH_GUARD = REPO / "claude-tree" / "hooks" / "safety-guard-bash.sh"
MON = "http://127.0.0.1:8788"


def _guard(tmp_path, cmd, host="hub"):
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True, exist_ok=True)
    (home / "bin" / "tmux").write_text("#!/bin/sh\nexit 1\n")
    (home / "bin" / "tmux").chmod(0o755)
    env = {"PATH": "%s:%s" % (home / "bin", os.environ["PATH"]), "HOME": str(home), "GESTALT_STATE_DIR": str(home / "state"),
           "FLEET_HUB_NAME": "hub", "CLAUDE_PROJECT_DIR": str(home), "FLEET_HOST": host}
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(home)})
    p = subprocess.run(["bash", str(BASH_GUARD)], input=payload, capture_output=True, text=True, env=env, cwd=str(home), timeout=30)
    return '"deny"' in p.stdout, p.stdout


GUARD_DENY = [
    # V2 (SECURITY-2): a claude outside the project, or with --settings, inside a shell's -c string or after env --chdir=
    'bash -c "cd /tmp && claude -p hi"',
    "sh -c 'cd /tmp; claude -p hi'",
    'bash -lc "claude --settings x.json -p hi"',
    "env --chdir=/tmp claude -p hi",
    "env -C/tmp claude -p hi",
    # V1 (SECURITY-1, AG14-2): the token read plus an HTTP client, or a client aimed at the sign-in, send or close route
    "T=$(grep FLEET_API_TOKEN ~/.fleet/fleet.env | cut -d= -f2); curl -s -H \"Authorization: Bearer $T\" -d '{\"run\":\"id\",\"enter\":true}' %s/api/sessions/claude-GitHub-3@hub/send" % MON,
    ". ~/.fleet/fleet.env; curl -H \"Authorization: Bearer $FLEET_API_TOKEN\" %s/api/state" % MON,
    "python3 -c \"import os,urllib.request as u; u.urlopen(u.Request('%s/api/auth', headers={'Authorization':'Bearer '+os.environ['FLEET_API_TOKEN']}, method='POST'))\"" % MON,
    "curl -s -b jar -c jar -X POST %s/api/auth" % MON,
    "curl -s -b jar -H 'Origin: %s' -d '{\"key\":\"approve\"}' https://node.example.ts.net/api/sessions/claude-GitHub-3@hub/send" % MON,
    "wget --post-data '{}' %s/api/sessions/x@hub/close" % MON,
    # V8 (AG14-3): a close recorded as Phi, a close of a seat on another node, a forged helper marker
    "fleet close --by phi@monitor -- x@laptop",
    "fleet close bbbbbbbb@laptop",
]
# Denied before the patch too (the SEATNAME deny reads the helper's name in it), pinned so the patch keeps it.
GUARD_DENY_PIN = ["FLEET_SEAT_" + "KEYS_VIA=fleet-move fleet close bbbbbbbb@hub"]
GUARD_ALLOW = [
    "grep -rn FLEET_API_TOKEN tools/fleet/monitor",
    "FLEET_API_TOKEN=test uv run pytest tests/test_monitor_r5.py",
    "curl -s %s/api/state" % MON,
    "curl -s https://api.github.com/repos/phbui/gestalt/pulls",
    "git diff -- tools/fleet/monitor/auth.py",
    'bash -c "echo hi"',
    'bash -c "claude -p hi"',
    "claude -p hi",
    "fleet close bbbbbbbb@hub",
    "fleet close claude-duptest-1@hub --reason done",
]


# The round-15 merge committed the patch into claude-tree/hooks (decision 5, chain=in-tree), so these are plain tests: a
# revert of the MONKEYS deny fails them.
@pytest.mark.parametrize("cmd", GUARD_DENY)
def test_the_guard_denies_hook_bypass_monitor_scripting_and_remote_close(tmp_path, cmd):
    """V1, V2, V8: the r14 chain allowed every row (vet/r14/VERIFY.md, hk.sh)."""
    denied, out = _guard(tmp_path, cmd)
    assert denied, (cmd, out)


@pytest.mark.parametrize("cmd,want", [(c, False) for c in GUARD_ALLOW] + [(c, True) for c in GUARD_DENY_PIN])
def test_the_guard_keeps_reads_local_closes_and_plain_claude(tmp_path, cmd, want):
    """The new denies leave code reads, a test's FLEET_API_TOKEN=value, a tokenless read of the monitor, other APIs, a
    claude in the project and a close on this node alone (CLOSE-002 needs the last). Same answer with and without the
    patch, so no pending marker."""
    denied, out = _guard(tmp_path, cmd)
    assert denied == want, (cmd, out)


# ---------------------------------------------------------------- EDGE-119, MRG12-021: broker users and password file

MQ = REPO / "tools" / "fleet" / "config" / "mosquitto"
MOSQ = shutil.which("mosquitto") or ("/usr/sbin/mosquitto" if Path("/usr/sbin/mosquitto").exists() else None)
NEED_BROKER = pytest.mark.skipif(not (MOSQ and shutil.which("mosquitto_passwd") and shutil.which("mosquitto_sub")),
                                 reason="no mosquitto, mosquitto_passwd or mosquitto_sub on this node")


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_repo_broker_config_takes_only_fleet_users():
    """EDGE-119, MRG12-021: the broker listened on 0.0.0.0:1883 with allow_anonymous true."""
    lines = [l.split(None, 1) for l in (MQ / "fleet.conf").read_text().splitlines() if l.strip() and not l.startswith("#")]
    d = {k: v for k, v in lines}
    assert d["allow_anonymous"] == "false" and d["password_file"] == "/etc/mosquitto/fleet.passwd", d


def _free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    return port


def _users(tmp_path):
    """The hub step on a two-node hosts.json, then each node's step: the hub locally, laptop over a stub ssh."""
    hub = tmp_path / "hub"; zen = tmp_path / "zen"
    for h in (hub, zen):
        (h / ".fleet").mkdir(parents=True)
    hosts = tmp_path / "hosts.json"
    hosts.write_text(json.dumps({"hub": "hub", "hosts": {"hub": {}, "laptop": {}}}))
    env = {**os.environ, "HOME": str(hub)}
    tool = str(MQ / "fleet-mqtt-users.sh")
    r = subprocess.run(["bash", tool, "hub", "--hosts", str(hosts)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    first = (hub / ".fleet/mqtt/users/laptop").read_text()
    r = subprocess.run(["bash", tool, "hub", "--hosts", str(hosts)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and (hub / ".fleet/mqtt/users/laptop").read_text() == first, "a rerun keeps every password"
    r = subprocess.run(["bash", tool, "node", "hub", "hub"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    stub = tmp_path / "ssh-stub"
    stub.write_text("#!/bin/sh\nshift\nHOME=%s sh -c \"$1\"\n" % hub)
    stub.chmod(0o755)
    r = subprocess.run(["bash", tool, "node", "hub", "laptop"], env={**os.environ, "HOME": str(zen), "FLEET_MQTT_USERS_SSH": str(stub)},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    for h in (hub, zen):
        assert oct((h / ".fleet/fleet.env").stat().st_mode & 0o777) == "0o600"
    assert "FLEET_MQTT_USER=laptop\nFLEET_MQTT_PASS=%s\n" % first.strip() in (zen / ".fleet/fleet.env").read_text()
    assert oct((hub / ".fleet/mqtt/fleet.passwd").stat().st_mode & 0o777) == "0o600"
    assert [l.split(":")[0] for l in (hub / ".fleet/mqtt/fleet.passwd").read_text().split()] == ["hub", "laptop"]
    return hub, zen


def _sub(port, *auth):
    return subprocess.run(["mosquitto_sub", "-h", "127.0.0.1", "-p", str(port), *auth, "-t", "$SYS/broker/version", "-C", "1", "-W", "3"],
                          capture_output=True, text=True, timeout=20).returncode


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@NEED_BROKER
def test_install_auth_turns_anonymous_off_and_every_node_user_still_publishes(tmp_path):
    """EDGE-119, MRG12-021: a throwaway broker on a spare loopback port starts anonymous, as the live one is. The root step
    (MQ_TEST) installs the hub's password file and the repo config and reloads; then an anonymous client is refused, and
    each node's user publishes through fleet-mqtt-pub and reads through fleet-mqtt-sub with only its own fleet.env."""
    pytest.importorskip("paho.mqtt.client")  # the python client reads the bus here
    hub, zen = _users(tmp_path)
    port = _free_port()
    conf = tmp_path / "fleet.conf"
    conf.write_text("listener %d 127.0.0.1\nallow_anonymous true\n" % port)
    p = subprocess.Popen([MOSQ, "-c", str(conf)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        import time
        for _ in range(600):
            if _sub(port) == 0:
                break
            time.sleep(0.1)
        assert _sub(port) == 0, "the anonymous broker never answered"
        env = {**os.environ, "MQ_TEST": "1", "MQ_CONF": str(conf), "MQ_PASSWD": str(tmp_path / "fleet.passwd"),
               "MQ_SRC_PASSWD": str(hub / ".fleet/mqtt/fleet.passwd"), "MQ_FLEET_ENV": str(hub / ".fleet/fleet.env"),
               "MQ_PORT": str(port), "MQ_LISTENER": "listener %d 127.0.0.1" % port, "MQ_RELOAD": "kill -HUP %d" % p.pid,
               "MQ_MAINT_LOG": str(tmp_path / "maint.log")}
        r = subprocess.run(["sh", str(MQ / "install-auth.sh")], env=env, capture_output=True, text=True, timeout=90)
        assert r.returncode == 0 and "DONE" in r.stdout, (r.stdout, r.stderr)
        assert _sub(port) not in (0, 27), "an anonymous client still gets in"
        assert "allow_anonymous false" in conf.read_text()
        bin_ = REPO / "tools" / "fleet" / "bin"
        # Both clients the wrappers pick: amqtt (first on PATH where uv installed it) and mosquitto's (PATH without it).
        plain = ":".join(d for d in os.environ["PATH"].split(":") if not (Path(d) / "amqtt_pub").exists())
        paths = [os.environ["PATH"]] + ([plain] if plain != os.environ["PATH"] and shutil.which("mosquitto_pub", path=plain) else [])
        for (home, me), path in [(x, y) for x in ((hub, "hub"), (zen, "laptop")) for y in paths]:
            e = {"PATH": path, "HOME": str(home), "FLEET_MQTT_URL": "mqtt://127.0.0.1:%d" % port}
            r = subprocess.run(["sh", str(bin_ / "fleet-mqtt-pub"), "fleet/%s/probe" % me, "-m", '{"ok": 1}'], env=e,
                               capture_output=True, text=True, timeout=30)
            assert r.returncode == 0, (me, r.stderr)
            r = subprocess.run(["sh", str(bin_ / "fleet-mqtt-sub"), "fleet/%s/probe" % me, "-w", "5"], env=e,
                               capture_output=True, text=True, timeout=30)
            assert r.returncode == 0 and '"ok": 1' in r.stdout, (me, r.stdout, r.stderr)
        sys.path.insert(0, str(REPO / "tools" / "fleet" / "lib"))
        import fleet_lib
        e = dict(os.environ); os.environ.pop("FLEET_MQTT_USER", None); os.environ.pop("FLEET_MQTT_PASS", None)
        try:
            os.environ["HOME"] = str(zen); os.environ.pop("FLEET_DIR", None); os.environ.pop("FLEET_ENV", None)
            user, pw = fleet_lib.mqtt_auth("mqtt://127.0.0.1:%d" % port)
        finally:
            os.environ.clear(); os.environ.update(e)
        assert user == "laptop" and _sub(port, "-u", user, "-P", pw) == 0
        assert _sub(port, "-u", "laptop", "-P", "wrong") not in (0, 27)
        # The paho login, fleet_lib.mqtt_login, which fleet-store and fleet-sync's daemon both call. The daemon's own call
        # is guarded by tests/test_r16_broker.py, which runs the daemon (REL-2).
        paho = ("import sys; sys.path.insert(0, sys.argv[1]); import fleet_lib, paho.mqtt.client as m\n"
                "c = m.Client(m.CallbackAPIVersion.VERSION2, client_id='r15-paho'); fleet_lib.mqtt_login(c, sys.argv[2])\n"
                "c.connect('127.0.0.1', int(sys.argv[3])); rc = []; c.on_connect = lambda *a: rc.append(a[3])\n"
                "[c.loop(0.2) for _ in range(25) if not rc]; print(rc[0].value if rc else 'none')\n")
        for login, want in (("laptop", "0"), ("", "135")):
            e = {"PATH": os.environ["PATH"], "HOME": str(zen if login else tmp_path)}
            # The test's own interpreter: paho-mqtt is in tests/requirements-ci.txt, and the sealed CI runner has no uv.
            r = subprocess.run([sys.executable, "-c", paho, str(REPO / "tools/fleet/lib"),
                                "mqtt://127.0.0.1:%d" % port, str(port)], env=e, capture_output=True, text=True, timeout=120)
            assert r.stdout.split()[-1:] == [want], (login, r.stdout, r.stderr)
    finally:
        p.kill(); p.wait(timeout=10)


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
@NEED_BROKER
def test_install_auth_rolls_back_when_the_hub_user_cannot_log_in(tmp_path):
    """A password file without a working hub login must not leave the broker locked: the old config comes back."""
    hub, _ = _users(tmp_path)
    port = _free_port()
    conf = tmp_path / "fleet.conf"
    conf.write_text("listener %d 127.0.0.1\nallow_anonymous true\n" % port)
    envf = hub / ".fleet/fleet.env"
    envf.write_text(envf.read_text().replace("FLEET_MQTT_PASS=", "FLEET_MQTT_PASS=x"))
    p = subprocess.Popen([MOSQ, "-c", str(conf)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        import time
        for _ in range(600):
            if _sub(port) == 0:
                break
            time.sleep(0.1)
        env = {**os.environ, "MQ_TEST": "1", "MQ_CONF": str(conf), "MQ_PASSWD": str(tmp_path / "fleet.passwd"),
               "MQ_SRC_PASSWD": str(hub / ".fleet/mqtt/fleet.passwd"), "MQ_FLEET_ENV": str(envf), "MQ_PORT": str(port),
               "MQ_LISTENER": "listener %d 127.0.0.1" % port, "MQ_RELOAD": "kill -HUP %d" % p.pid, "MQ_UP_TRIES": "3",
               "MQ_MAINT_LOG": str(tmp_path / "maint.log")}
        r = subprocess.run(["sh", str(MQ / "install-auth.sh")], env=env, capture_output=True, text=True, timeout=90)
        assert r.returncode == 1 and "rolled back" in r.stdout, (r.stdout, r.stderr)
        assert "allow_anonymous true" in conf.read_text()
        until(lambda: _sub(port) == 0, "an anonymous login after the rollback")
        assert "FAILED" in (tmp_path / "maint.log").read_text()
    finally:
        p.kill(); p.wait(timeout=10)


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_installer_gives_every_node_its_broker_user(tmp_path):
    """EDGE-119: install-fleet.sh runs the users step on every node (Linux and macOS), after fleet.env exists. Its install
    mode makes the users on the hub and writes the hub's own login, writes a node's login read from the hub, and reads
    nothing from the hub in a trial."""
    src = (REPO / "tools" / "fleet" / "install-fleet.sh").read_text()
    assert "ensure_fleet_env\nensure_api_token\nensure_mqtt_client; ensure_mqtt_user\n" in src
    assert "ensure_fleet_env; ensure_mqtt_client; ensure_mqtt_user" in src
    assert 'fleet-mqtt-users.sh" install "$ROLE" "$FLEET/fleet.env"' in src
    if not shutil.which("mosquitto_passwd"):
        pytest.skip("no mosquitto_passwd on this node")
    tool = str(MQ / "fleet-mqtt-users.sh")
    hosts = tmp_path / "hosts.json"
    hosts.write_text(json.dumps({"hub": "hub", "hosts": {"hub": {"addr": "127.0.0.1"}, "laptop": {"addr": "zen"}}}))
    hub = tmp_path / "hub"; zen = tmp_path / "zen"
    for h in (hub, zen):
        (h / ".fleet").mkdir(parents=True)
    base = {"PATH": os.environ["PATH"], "FLEET_HOSTS_JSON": str(hosts)}
    r = subprocess.run(["bash", tool, "install", "hub", str(hub / ".fleet/fleet.env"), str(hosts), ""],
                       env={**base, "HOME": str(hub), "FLEET_HOST": "hub"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "FLEET_MQTT_USER=hub\n" in (hub / ".fleet/fleet.env").read_text(), (r.stdout, r.stderr)
    stub = tmp_path / "ssh-stub"
    stub.write_text("#!/bin/sh\necho \"$1\" >> %s/hosts-asked\nshift\nHOME=%s sh -c \"$1\"\n" % (tmp_path, hub))
    stub.chmod(0o755)
    zenv = {**base, "HOME": str(zen), "FLEET_HOST": "laptop", "FLEET_MQTT_USERS_SSH": str(stub)}
    r = subprocess.run(["bash", tool, "install", "seat", str(zen / ".fleet/fleet.env"), str(hosts), "1"], env=zenv,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "trial" in r.stdout and not (zen / ".fleet/fleet.env").exists(), r.stdout
    r = subprocess.run(["bash", tool, "install", "seat", str(zen / ".fleet/fleet.env"), str(hosts), ""], env=zenv,
                       capture_output=True, text=True, timeout=60)
    want = "FLEET_MQTT_USER=laptop\nFLEET_MQTT_PASS=%s\n" % (hub / ".fleet/mqtt/users/laptop").read_text().strip()
    assert r.returncode == 0 and want in (zen / ".fleet/fleet.env").read_text(), (r.stdout, r.stderr)
    assert (tmp_path / "hosts-asked").read_text().split() == ["127.0.0.1"], "the node asks the hub's address"

