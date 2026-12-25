"""Shared helpers for the fleet tests (CLI, agent, hooks, watch-run owner). They run the real fleet_lib and fleet_store.
Publishing goes to a recording stub through FLEET_MQTT_PUB (never a bus). ssh goes to a stub on PATH that logs and runs locally."""
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from settle import run_settled, until  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
BIN = REPO / "tools" / "fleet" / "bin"
HOOKS = REPO / "claude-tree" / "hooks"
STUBS = Path(__file__).resolve().parent
LIB = REPO / "tools" / "fleet" / "lib"
STORE = REPO / "tools" / "fleet" / "store"
PUB_STUB = """#!/bin/sh
[ -n "${FLEET_STUB_PUB_FAIL:-}" ] && exit 1
topic="$1"; shift; payload=""; args=""
while [ $# -gt 0 ]; do case "$1" in -m) payload="$2"; shift 2;; -s) payload="$(cat)"; args="$args -s"; shift;; *) args="$args $1"; shift;; esac; done
printf '%s\t%s\t%s\n' "$topic" "${args# }" "$payload" >> "$FLEET_STUB_PUB_LOG"
"""
SSH_STUB = """#!/bin/sh
while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done
shift; host="$1"; shift
printf '%s\t%s\n' "$host" "$*" >> "$FLEET_STUB_SSH_LOG"
exec sh -c "$*"
"""
HOSTS = {"hosts": {h: {"name": h.upper(), "role": "hub" if h == "hub" else "laptop", "cadence": {"metrics_s": 10, "seats_s": 15}}
                   for h in ("hub", "laptop", "mobile", "laptop2")}}


def make_env(tmp, host="mobile", **extra):
    """A hermetic environment: temp HOME, private tmux socket dir, stub library, stub event sink."""
    home = Path(tmp) / "home"
    (home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
    (home / ".fleet" / "claude").mkdir(parents=True, exist_ok=True)
    hosts = Path(tmp) / "hosts.json"
    hosts.write_text(json.dumps(HOSTS))
    tmx = Path(tmp) / "tmx"
    tmx.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TMUX", "CLAUDE", "FLEET", "WATCH_RUN"))}
    pub = Path(tmp) / "pub-stub"
    pub.write_text(PUB_STUB)
    pub.chmod(0o755)
    env.update(HOME=str(home), TMUX_TMPDIR=str(tmx), FLEET_LIB_DIR=str(LIB), FLEET_STORE_DIR=str(STORE), FLEET_HOST=host,
               FLEET_HOSTS_JSON=str(hosts), FLEET_MQTT_PUB=str(pub), FLEET_STUB_PUB_LOG=str(Path(tmp) / "pub.log"), FLEET_HOOK_SYNC="1",
               FLEET_STORE=str(Path(tmp) / "fleet.db"), FLEET_INBOX_DIRS=str(Path(tmp) / "run" / "cc-socks"),
               FLEET_GPU_SMI="/nonexistent/nvidia-smi",  # never the real, sometimes stalled, GPU driver
               PATH="%s:%s" % (home / ".local" / "bin", os.environ["PATH"]))
    env.update(extra)
    _default_ssh(home)
    stub_exe(env, "claude", "echo '[]'")  # the poster's `claude agents` fallback never reaches the real binary
    stub_exe(env, "fleet-mqtt-sub", "exit 1")  # no test reads the live bus
    return env


def cli_source():
    """The text of the fleet command: bin/fleet, then every module of lib/fleetcli (ARC-032)."""
    return "\n".join(p.read_text() for p in [BIN / "fleet"] + sorted((LIB / "fleetcli").glob("*.py")))


class _Cli:
    """bin/fleet and its fleetcli modules as one namespace. Each module binds the names it uses, so setting a name here sets
    it in every module that has it, and monkeypatch.setattr(cli, name, ...) reaches every caller."""

    def __init__(self, mods):
        for m in reversed(mods):
            self.__dict__.update(vars(m))
        self.__dict__["_mods"] = mods

    def __setattr__(self, name, value):
        for m in [m for m in self._mods if name in vars(m)] or self._mods[:1]:
            setattr(m, name, value)
        self.__dict__[name] = value


def load_cli(name):
    """bin/fleet loaded in this process, with a fresh fleetcli, so the module constants follow the environment of now."""
    import importlib.machinery
    import importlib.util
    for k in [k for k in sys.modules if k.split(".")[0] == "fleetcli"]:
        del sys.modules[k]
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / "fleet"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return _Cli([mod] + [m for k, m in sorted(sys.modules.items()) if k.startswith("fleetcli.")])


def published(env):
    """Every publish the stub recorded: [(topic, args, payload)]."""
    p = Path(env["FLEET_STUB_PUB_LOG"])
    return [tuple(l.split("\t", 2)) for l in p.read_text().splitlines()] if p.exists() else []


def events(env):
    """The events fleet_lib published, parsed (topic fleet/<host>/event)."""
    return [json.loads(pl) for t, _, pl in published(env) if t.endswith("/event")]


def wait_events(env, n, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        ev = events(env)
        if len(ev) >= n:
            return ev
        time.sleep(0.1)
    return events(env)


def run(cmd, env, stdin=None, timeout=30):
    """Run cmd. A repo hook also waits for the shells it leaves in the background, so what it did not send is final (round 21)."""
    kw = dict(env=env, input=stdin, capture_output=True, text=True, timeout=timeout)
    if any(str(c).startswith(str(HOOKS) + "/") for c in cmd):
        return run_settled(cmd, **kw)
    return subprocess.run([str(c) for c in cmd], **kw)


# Round 12 (R10-S1, SEC-001): fleet-seat-keys treats a run with no controlling terminal and no fleet tool as its parent
# like a call from inside Claude, because `env -i setsid -f <helper>` left the agent's tree with no terminal. Phi at a
# terminal has one. PTY_RUN stands for that terminal: started by `setsid -f`, it is a session leader with no terminal, so
# opening a new pty's slave makes it the session's controlling terminal, and the command it runs inherits it. Output goes
# to files, as before. argv: out err rc cmd...
PTY_RUN = r"""
import os, subprocess, sys
out, err, rc = sys.argv[1:4]
m, s = os.openpty()
ctty = os.open(os.ttyname(s), os.O_RDWR)
with open(out, "w") as o, open(err, "w") as e:
    code = subprocess.run(sys.argv[4:], stdin=subprocess.DEVNULL, stdout=o, stderr=e).returncode
with open(rc + ".tmp", "w") as f:
    f.write("%d\n" % code)
os.replace(rc + ".tmp", rc)
"""


def _outside_scope():
    """Round 14 (EDGE-110): the keys helper judges a run that shares a tmux pane's cgroup scope with a live Claude process
    as that Claude, so a detached child of a test run from a Claude seat is no longer Phi at a terminal. A new user and
    cgroup namespace (`unshare -U -C --map-current-user`, same uid) shows the child its cgroup as "/", which stands for a
    terminal outside any seat's pane. Empty where unshare cannot do that (macOS, no user namespaces)."""
    argv = ["unshare", "-U", "-C", "--map-current-user"]
    try:
        ok = subprocess.run(argv + ["true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return argv if ok else []


OUTSIDE_SCOPE = _outside_scope()


def run_detached(cmd, env, timeout=30, tty=False):
    """Run cmd with no Claude Code process among its ancestors, the way the monitor's systemd unit runs `fleet send`:
    `setsid -f` re-parents it to init, so a test run from a Claude seat still exercises the monitor path (R4-S4).
    tty=True also gives it a controlling terminal (PTY_RUN), which is Phi at a terminal for the keys helper.
    Returns a CompletedProcess with the child's rc, stdout and stderr."""
    import shlex
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="detached-", dir=env.get("TMPDIR") or None))
    if tty:
        subprocess.run(["setsid", "-f", *OUTSIDE_SCOPE, sys.executable, "-c", PTY_RUN, str(d / "out"), str(d / "err"), str(d / "rc"),
                        *[str(c) for c in cmd]], env=env, stdin=subprocess.DEVNULL, check=True, timeout=10)
    else:
        line = "%s >%s 2>%s; echo $? >%s.tmp && mv %s.tmp %s" % (" ".join(shlex.quote(str(c)) for c in cmd), d / "out",
                                                                  d / "err", d / "rc", d / "rc", d / "rc")
        subprocess.run(["setsid", "-f", *OUTSIDE_SCOPE, "sh", "-c", line], env=env, stdin=subprocess.DEVNULL, check=True, timeout=10)
    end = time.time() + timeout
    while not (d / "rc").exists():
        if time.time() > end:
            raise TimeoutError("detached command did not finish: %s" % cmd)
        time.sleep(0.05)
    r = subprocess.CompletedProcess(cmd, int((d / "rc").read_text()), (d / "out").read_text(), (d / "err").read_text())
    shutil.rmtree(d, ignore_errors=True)
    return r


KEYS_OUTSIDE_CLAUDE = r"""#!/bin/sh
# tests/fleet_stubs/helpers.py keys_outside_claude: run the real keys helper with no Claude process above it. setsid -f
# re-parents it to init, and PTY_RUN gives it a controlling terminal (round 12), so it stands for Phi at a terminal.
# Output and exit code are relayed.
d=$(mktemp -d) || exit 70
setsid -f %s python3 %s "$d/out" "$d/err" "$d/rc" %s "$@" </dev/null
n=0
while [ ! -f "$d/rc" ]; do
  n=$((n + 1)); [ "$n" -gt 1200 ] && { echo "keys_outside_claude: the helper did not finish in 60 s" >&2; rm -rf "$d"; exit 124; }
  sleep 0.05
done
cat "$d/out"; cat "$d/err" >&2; rc=$(cat "$d/rc"); rm -rf "$d"; exit "$rc"
"""


def keys_outside_claude(dirpath):
    """A fleet-seat-keys in `dirpath` that runs the real helper detached, with no Claude process above it. Since round 9
    the helper finds a Claude session in its process ancestry (r8 SONNET-BLIND 1), so a test that stands for the
    monitor's systemd unit, run from a Claude seat, points FLEET_SEAT_KEYS here. Returns the shim's path."""
    import shlex
    p = Path(dirpath) / "fleet-seat-keys-outside-claude"
    runner = Path(dirpath) / "pty_run.py"
    runner.write_text(PTY_RUN)
    p.write_text(KEYS_OUTSIDE_CLAUDE % (" ".join(OUTSIDE_SCOPE), shlex.quote(str(runner)), shlex.quote(str(BIN / "fleet-seat-keys"))))
    p.chmod(0o755)
    return p


def _default_ssh(home):
    """Every test env gets an ssh that always fails, so no test can reach a real host."""
    p = Path(home) / ".local" / "bin" / "ssh"
    p.write_text("#!/bin/sh\nexit 255\n")
    p.chmod(0o755)


def stub_ssh(env, log):
    """Put an ssh stub on PATH: it logs `host<TAB>command` to log, then runs the command locally."""
    env["FLEET_STUB_SSH_LOG"] = str(log)
    env["FLEET_TRIAL_STUBS"] = "1"  # ssh is stubbed, so a trial-HOME send to another host may run (fleet_lib._run_poster)
    p = Path(env["HOME"]) / ".local" / "bin" / "ssh"
    p.write_text(SSH_STUB)
    p.chmod(0o755)


def stub_exe(env, name, body):
    if name == "ssh":
        env["FLEET_TRIAL_STUBS"] = "1"  # a stubbed ssh: a trial-HOME send to another host may run (fleet_lib._run_poster)
    p = Path(env["HOME"]) / ".local" / "bin" / name
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(0o755)
    return p


def tmux(env, *args):
    """tmux on the test's private server. The server ends with its last session, and a `new-session` that meets it on its way out
    fails, so that one call is tried again until a new server took it (2026-12-23, seen under load)."""
    end = time.monotonic() + 60
    while True:
        r = subprocess.run(["tmux", *args], env=env, capture_output=True, text=True)
        if args[:1] != ("new-session",) or r.returncode == 0 or "duplicate session" in r.stderr or time.monotonic() > end:
            return r
        time.sleep(0.1)


def tmux_available():
    return shutil.which("tmux") is not None


class FakeInbox:
    """A fake Claude Code inbox: a Unix socket at <FLEET_INBOX_DIRS>/<pid>.sock that records each JSON line it receives.
    With `transcript`, it also appends each line to that file, the way a session's transcript records a delivered message.

    `lines` and `texts()` first send a marker through the same socket and wait until the server has read it. The server takes one
    connection at a time, in order, so every message whose sender has returned is recorded by then. "No message came" needs no
    guessed wait. They miss what a process left in the background sends later. final_texts() waits for such a process first."""

    MARKER = "fake_inbox_marker"

    def __init__(self, env, pid, transcript=None):
        import socket
        import threading
        d = Path(env["FLEET_INBOX_DIRS"])
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(0o700)  # like Claude Code's own cc-socks dir: the poster refuses a dir others can write (SECURITY N4)
        self.path = str(d / ("%d.sock" % int(pid)))
        self._lines, self._markers, self.transcript = [], set(), transcript
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self._stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        import socket
        while not self._stop:
            try:
                c, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            buf = b""
            c.settimeout(2)
            try:
                while not buf.endswith(b"\n"):
                    chunk = c.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            except OSError:
                pass
            c.close()
            for line in buf.decode().splitlines():
                if self.MARKER in json.loads(line):
                    self._markers.add(json.loads(line)[self.MARKER])
                    continue
                self._lines.append(json.loads(line))
                if self.transcript:
                    Path(self.transcript).parent.mkdir(parents=True, exist_ok=True)
                    with open(self.transcript, "a") as f:
                        f.write(json.dumps({"type": "user", "message": json.loads(line)["message"]}) + "\n")

    def _settle(self):
        import socket
        marker = uuid.uuid4().hex
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(60)
            c.connect(self.path)
            c.sendall(json.dumps({self.MARKER: marker}).encode() + b"\n")
        until(lambda: marker in self._markers or not self.thread.is_alive(), "the marker in the fake inbox")
        assert marker in self._markers, "the fake inbox's server thread died, so what it received is unknown"

    @property
    def lines(self):
        if not self._stop:
            self._settle()
        return self._lines

    def texts(self):
        return [l["message"]["content"] for l in self.lines]

    def _senders(self):
        """Processes started with this inbox's FLEET_INBOX_DIRS, a detached child too. It reads /proc, so macOS shows none."""
        mine = b"FLEET_INBOX_DIRS=" + os.path.dirname(self.path).encode()
        for p in Path("/proc").glob("[0-9]*/environ"):
            try:
                if p.parent.name != str(os.getpid()) and mine in p.read_bytes().split(b"\0"):
                    yield int(p.parent.name)
            except OSError:
                pass  # it ended, or it is another user's

    def final_texts(self):
        """texts() once no process that could still send here is left. For a test that says a message was refused."""
        for _ in range(2):  # a sender can start a child and end while /proc is read
            until(lambda: not list(self._senders()), "the end of every process with this inbox in its environment")
        return self.texts()

    def close(self):
        self._stop = True
        self.sock.close()
        self.thread.join(1)


def proc_start(pid):
    """/proc/<pid>/stat field 22, the value Claude Code writes as procStart. None when the pid is gone or no /proc."""
    try:
        with open("/proc/%d/stat" % int(pid)) as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, ValueError, IndexError):
        return None


def session_file(env, pid, tmux=None, sid="0123abcd-0000-0000-0000-000000000000", cwd="/work/proj", sock=None, name=None,
                 proc_start_value="auto"):
    """Write ~/.claude/sessions/<pid>.json the way Claude Code does (the files `claude agents` lists). Claude Code on
    Linux always writes procStart, so the record carries the live process's value unless proc_start_value overrides
    it (None leaves it out, the shape of a forged or pre-procStart record)."""
    d = Path(env["HOME"]) / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    rec = {"pid": int(pid), "sessionId": sid, "cwd": cwd, "kind": "interactive", "startedAt": int(time.time() * 1000)}
    ps = proc_start(pid) if proc_start_value == "auto" else proc_start_value
    if ps is not None:
        rec["procStart"] = ps
    if tmux:
        rec["tmux"] = tmux + ":@1.%1"
    if sock:
        rec["messagingSocketPath"] = sock
    if name:
        rec["name"] = name
    (d / ("%d.json" % int(pid))).write_text(json.dumps(rec))
    return rec


FAKE_CLAUDE = STUBS / "fake_claude.py"


def seat_stub(env, log, seat="claude-mv-2", sid=None, dry_ok=True, start=True, vim=False, extra=""):
    """A `claude-seat` stub for `fleet move`. With CLAUDE_SEAT_DRY it prints the dry-run line, naming launched_by only
    when dry_ok (an older claude-seat passes --launched-by on to claude, so its dry line has no launched_by=). Otherwise
    it logs its args to `log` and, when start, opens tmux seat `seat` running fake_claude.py under the resumed sid (or
    `sid`), the way the real wrapper starts Claude. `extra` is shell run before the attach line is printed."""
    dry = ('printf "NEW %s sid=- args=%%s launched_by=%%s move_from=-\\n" "$*" "$2"' % seat if dry_ok
           else 'printf "NEW %s sid=- args=%%s\\n" "$*"' % seat)
    run_seat = ""
    if start:
        run_seat = ('sid=""; prev=""; for a in "$@"; do [ "$prev" = --resume ] && sid="$a"; prev="$a"; done\n'
                    'n=0; until tmux new-session -d -s %s -x 120 -y 20 "%s %s --sid %s --seat %s --cwd $PWD%s"; do n=$((n+1)); [ $n -lt 100 ] || break; sleep 0.1; done\n'  # see tmux()
                    % (seat, sys.executable or "python3", FAKE_CLAUDE, sid or "$sid", seat, " --vim" if vim else ""))
    body = ('if [ -n "${CLAUDE_SEAT_DRY:-}" ]; then %s; exit 0; fi\n'
            'echo "${FLEET_LAUNCHED_BY:-} ${FLEET_MOVE_FROM:-} $*" >> "%s"\n%s%s\necho "claude-seat attach %s"'
            % (dry, log, run_seat, extra, seat))
    return stub_exe(env, "claude-seat", body)


def transcript_path(env, cwd, sid):
    import re
    return Path(env["HOME"]) / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", cwd) / (sid + ".jsonl")
