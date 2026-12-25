"""Ledger hardening for tools/gestalt-graphiti-sync.sh (roadmap N4, N5, X5, L6, defect B-04, 2026-10-06).

Hermetic: a temp STATE_DIR, a fake HOME, a stub Graphiti MCP endpoint on a random local port and a stub FalkorDB
CLI. Nothing here reads or writes the real ledger under ~/Documents/GitHub/.claude/gestalt/.
"""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SYNC = REPO / "tools" / "gestalt-graphiti-sync.sh"
sys.path.insert(0, str(REPO / "tools"))
from graphiti_sync import ledger  # noqa: E402


class Stub:
    """Graphiti stand-in. Records the chunk name of every add_memory. `fail` names are answered with an error."""

    def __init__(self):
        self.received, self.bodies, self.fail = [], {}, set()
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                req = json.loads(body or b"{}")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                if req.get("method") == "initialize":
                    self.send_header("mcp-session-id", "stub-session")
                    out = {"jsonrpc": "2.0", "id": 1, "result": {}}
                elif req.get("method") == "tools/call":
                    name = req["params"]["arguments"]["name"]
                    if name in stub.fail:
                        out = {"jsonrpc": "2.0", "id": req["id"], "result": {"isError": True}}
                    else:
                        stub.received.append(name)
                        stub.bodies[name] = req["params"]["arguments"]["episode_body"]
                        out = {"jsonrpc": "2.0", "id": req["id"], "result": {"isError": False}}
                else:
                    out = {}
                data = json.dumps(out, separators=(",", ":")).encode()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data)

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


FAKE_CLI = '''#!/usr/bin/env python3
"""redis-cli stand-in. The file GRAPH holds {name: [text of each version]}. FAKE_CLI_DOWN=1 makes it fail like a missing hub."""
import json, os, re, sys
if os.environ.get("FAKE_CLI_DOWN") == "1":
    sys.stderr.write("Error: No such container: gestalt-falkordb\\n"); sys.exit(1)
graph = json.load(open(os.environ["GRAPH"]))
names = json.loads(re.search(r"IN (\\[.*\\]) RETURN", sys.argv[-1]).group(1))
print(json.dumps([["e.name", "e.content"], [[n, t] for n in names for t in graph.get(n, [])], ["stats"]]))
'''


@pytest.fixture
def rig(tmp_path):
    stub = Stub()
    kd = tmp_path / "knowledge"; kd.mkdir()
    (kd / "fixture.md").write_text("---\ntitle: Fixture\n---\n\n## Alpha\n" + "alpha body line\n" * 40 + "## Beta\n" + "beta body line\n" * 40)
    home = tmp_path / "home"; home.mkdir()
    cli = tmp_path / "fake-redis-cli"; cli.write_text(FAKE_CLI); cli.chmod(0o755)
    state = tmp_path / "state" / "graphiti-sync.json"
    env = {k: v for k, v in os.environ.items() if k not in ("GESTALT_SYNC_EXIT75", "GESTALT_SYNC_SKIP_NAMES")}
    env.update(HOME=str(home), GESTALT_KNOWLEDGE_DIR=str(kd), GESTALT_GRAPHITI_SYNC_STATE=str(state),
               GRAPHITI_URL=stub.url, GESTALT_SYNC_CHUNK_CHARS="700", GESTALT_FALKORDB_CLI=str(cli),
               GESTALT_SYNC_IDLE_CMD="true", GRAPH=str(tmp_path / "graph.json"))
    (tmp_path / "graph.json").write_text("{}")
    yield type("Rig", (), {"env": env, "state": state, "stub": stub, "tmp": tmp_path, "log": state.parent / "backfill.log"})
    stub.close()


def run(rig, *args, **extra):
    env = dict(rig.env, **extra)
    return subprocess.run(["bash", str(SYNC), *args], env=env, capture_output=True, text=True, timeout=120)


def ledger_of(rig):
    return json.loads(rig.state.read_text())


def test_missing_ledger_is_a_normal_first_run(rig):
    assert not rig.state.exists()
    r = run(rig)
    assert r.returncode == 0, r.stderr
    assert len(rig.stub.received) >= 2
    chunks = ledger_of(rig)["#chunks"]
    assert set(chunks) == set(rig.stub.received)


@pytest.mark.parametrize("junk", ["{not json", "", "[1, 2]", '{"#chunks": ["x"]}'])
def test_corrupt_ledger_stops_the_run_before_any_send(rig, junk):
    rig.state.parent.mkdir(parents=True)
    rig.state.write_text(junk)
    r = run(rig)
    assert r.returncode == 4
    assert rig.stub.received == []
    assert rig.state.read_text() == junk
    assert "reason=ledger-corrupt" in rig.log.read_text()
    assert run(rig, "--dry-run").returncode == 4


def test_second_concurrent_run_does_not_send(rig):
    rig.state.parent.mkdir(parents=True)
    with open(rig.state.parent / "ledger.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = run(rig)
        assert r.returncode == 0
        assert rig.stub.received == []
        assert "reason=locked" in rig.log.read_text()
        assert run(rig, GESTALT_SYNC_EXIT75="1").returncode == 75


def test_partial_failure_does_not_resend_acknowledged_chunks(rig):
    assert run(rig, "--dry-run").returncode == 0
    assert run(rig).returncode == 0  # learn the chunk names
    names = list(rig.stub.received)
    assert len(names) >= 2
    rig.state.unlink()
    rig.stub.received.clear()
    rig.stub.fail = {names[1]}
    r = run(rig, "--force", "fixture")
    assert r.returncode == 0, r.stderr
    assert names[0] in ledger_of(rig)["#chunks"], "acknowledged chunk must be recorded at its ack"
    assert names[1] not in ledger_of(rig)["#chunks"]
    rig.stub.fail = set()
    rig.stub.received.clear()
    run(rig, "fixture")
    assert names[0] not in rig.stub.received
    assert names[1] in rig.stub.received


def test_atomic_write_leaves_old_file_intact_when_interrupted(tmp_path, monkeypatch):
    p = tmp_path / "graphiti-sync.json"
    ledger.save(str(p), {"a": "1"})
    before = p.read_bytes()

    def boom(*a, **k):
        raise OSError("disk went away")
    monkeypatch.setattr(ledger.os, "replace", boom)
    with pytest.raises(OSError):
        ledger.save(str(p), {"a": "2", "b": "3"})
    assert p.read_bytes() == before
    assert [x.name for x in tmp_path.iterdir()] == ["graphiti-sync.json"]


def _seed(rig, chunks, landed=None):
    rig.state.parent.mkdir(parents=True, exist_ok=True)
    state = {"#chunks": chunks}
    if landed is not None:
        state[ledger.LANDED] = landed
    rig.state.write_text(json.dumps(state))


def graph(rig, texts):
    Path(rig.env["GRAPH"]).write_text(json.dumps(texts))


def sha(text):
    return hashlib.sha1(text.encode()).hexdigest()


def test_reconcile_marks_landed_and_lists_missing(rig):
    _seed(rig, {"kb-fixture#1": sha("one"), "kb-fixture#2": "h2", "kb-other#1": sha("o")})
    graph(rig, {"kb-fixture#1": ["old", "one"], "kb-other#1": ["o"]})
    r = run(rig, "--reconcile", "fixture")
    assert r.returncode == 0, r.stderr
    assert "landed\tkb-fixture#1" in r.stdout and "missing\tkb-fixture#2" in r.stdout
    assert "kb-other" not in r.stdout
    st = ledger_of(rig)
    assert st[ledger.LANDED]["kb-fixture#1"] == sha("one") and "kb-fixture#2" not in st[ledger.LANDED]
    assert st["#chunks"]["kb-fixture#2"] == "h2"


def test_reconcile_dry_run_changes_nothing(rig):
    _seed(rig, {"kb-fixture#1": "h1", "kb-fixture#2": "h2"})
    before = rig.state.read_bytes()
    graph(rig, {"kb-fixture#1": ["x"]})
    r = run(rig, "--reconcile", "--dry-run", "--resend")
    assert r.returncode == 0
    assert "missing\tkb-fixture#2" in r.stdout
    assert rig.state.read_bytes() == before


def test_reconcile_with_unreachable_graph_changes_nothing(rig):
    _seed(rig, {"kb-fixture#1": "h1"})
    before = rig.state.read_bytes()
    r = run(rig, "--reconcile", FAKE_CLI_DOWN="1")
    assert r.returncode == 5
    assert "graph" in r.stderr.lower()
    assert rig.state.read_bytes() == before
    assert rig.stub.received == []


def test_reconcile_resend_sends_only_the_missing_chunks(rig):
    run(rig)  # real chunk hashes in the ledger
    names = list(rig.stub.received)
    assert len(names) >= 2
    rig.stub.received.clear()
    lost = names[-1]
    graph(rig, {n: [t] for n, t in rig.stub.bodies.items() if n != lost})
    r = run(rig, "--reconcile", "--resend")
    assert r.returncode == 0, r.stderr
    assert rig.stub.received == [lost]
    graph(rig, {n: [t] for n, t in rig.stub.bodies.items()})
    r = run(rig, "--reconcile", "--resend")
    assert rig.stub.received == [lost], "a chunk the graph already has is never re-sent"


def test_an_older_version_in_the_graph_does_not_count_as_landed(rig):
    """On 2026-12-23 the hub's ledger called 522 chunks landed because the graph held an older text under the same name."""
    run(rig)
    names = list(rig.stub.received)
    graph(rig, {n: ["the text before the edit"] if n == names[0] else [t] for n, t in rig.stub.bodies.items()})
    rig.stub.received.clear()
    run(rig, "--reconcile", "--resend")
    assert rig.stub.received == [names[0]]


def test_a_dropped_chunk_is_sent_again_until_it_lands_and_less_and_less_often(rig):
    """A lease refusal, a timeout or a restart drops the queued episode. The next drain sends it again, for ever, at most once a day."""
    run(rig)
    names, bodies = sorted(rig.stub.received), dict(rig.stub.bodies)
    gaps, now = [], 1_000_000.0
    for _ in range(12):
        assert ledger.due(str(rig.state), names, now) == names
        for n in names:
            ledger.tried(str(rig.state), n, now)
        nxt = ledger_of(rig)["#tries"][names[0]][1]
        assert ledger.due(str(rig.state), names, nxt - 1) == []
        gaps.append(nxt - now)
        now = nxt
    assert gaps[:3] == [900, 1800, 3600] and gaps[-1] == 86400 and gaps == sorted(gaps)
    graph(rig, {n: [t] for n, t in bodies.items()})
    run(rig, "--reconcile")
    assert ledger_of(rig)["#tries"] == {} and set(ledger_of(rig)[ledger.LANDED]) == set(names)


@pytest.mark.parametrize("rc", ["1", "3"])
def test_nothing_is_sent_again_while_the_queue_may_still_hold_it(rig, rc):
    run(rig)
    rig.stub.received.clear()
    r = run(rig, "--reconcile", "--resend", GESTALT_SYNC_IDLE_CMD=str(_exit(rig, rc)))
    assert r.returncode == 0 and "missing\t" in r.stdout and rig.stub.received == [] and "RESEND: not now" in rig.log.read_text()


def _exit(rig, rc):
    p = rig.tmp / "idle"
    p.write_text(f"#!/bin/sh\nexit {rc}\n")
    p.chmod(0o755)
    return p


def test_the_backlog_of_the_first_content_check_waits_for_phi(rig):
    """A ledger marked by name is checked again in full. What is missing is hours of GPU time, so it goes only when he says so."""
    run(rig)
    names = sorted(rig.stub.received)
    st = ledger_of(rig)
    del st[ledger.LANDED]
    rig.state.write_text(json.dumps({**st, "#landed": dict(st["#chunks"])}))
    rig.stub.received.clear()
    run(rig, "--reconcile", "--resend")
    assert rig.stub.received == [] and sorted(ledger_of(rig)["#held"]) == names and ledger_of(rig)[ledger.LANDED] == {}
    run(rig, "--reconcile", "--resend", GESTALT_SYNC_RESEND_BACKLOG="1")
    assert sorted(rig.stub.received) == names


def test_every_way_to_start_a_ledger_marks_it_as_checked_by_text(tmp_path):
    p = str(tmp_path / "l.json")
    ledger.commit(p, ["a\th\n"], ["kb-a\th\n"])
    assert ledger.load(p)[ledger.LANDED] == {}


def test_a_resend_is_capped_by_entries_and_a_named_entry_goes_at_once(rig):
    for n in "abc":
        (rig.tmp / "knowledge" / f"{n}.md").write_text(f"# {n}\n")
    run(rig)
    rig.stub.received.clear()
    run(rig, "--reconcile", "--resend", GESTALT_SYNC_MAX_ENTRIES="2")
    assert rig.stub.received == ["kb-a", "kb-b"]
    run(rig, "--reconcile", "--resend", GESTALT_SYNC_MAX_ENTRIES="2")
    assert {n.split("#")[0] for n in rig.stub.received[2:]} == {"kb-c", "kb-fixture"}
    rig.stub.received.clear()
    run(rig, "--reconcile", "--resend", "a")
    assert rig.stub.received == ["kb-a"], "a named entry ignores the waiting time"


def test_old_format_ledger_still_loads(rig):
    rig.state.parent.mkdir(parents=True)
    rig.state.write_text(json.dumps({"tiny": "abc", "#chunks": {"kb-tiny": "def"}}))
    r = run(rig, "--dry-run")
    assert r.returncode == 0, r.stderr
    st = ledger.load(str(rig.state))
    assert ledger.pending(st) == {"kb-tiny": "def"}


def test_unhealthy_graphiti_skips_with_a_reason_and_opt_in_exit_75(rig):
    rig.env["GRAPHITI_URL"] = "http://127.0.0.1:9"
    r = run(rig)
    assert r.returncode == 0
    assert "reason=graphiti-unhealthy" in r.stderr
    assert run(rig, GESTALT_SYNC_EXIT75="1").returncode == 75


def test_reconcile_quotes_the_query_for_an_ssh_cli(tmp_path, monkeypatch):
    """Over ssh the remote shell re-parses the command, so each graph argument must arrive shell-quoted."""
    import importlib.util, json as _json, shlex as _shlex, subprocess as _sp
    spec = importlib.util.spec_from_file_location("ledger_ssh", str(Path(__file__).resolve().parent.parent / "tools" / "graphiti_sync" / "ledger.py"))
    led = importlib.util.module_from_spec(spec); spec.loader.exec_module(led)
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return _sp.CompletedProcess(argv, 0, stdout=_json.dumps([["e.name", "e.content"], [["kb-a#2", "# A (part 2/3)\n\nbody"]], []]), stderr="")

    monkeypatch.setattr(led.subprocess, "run", fake_run)
    assert led.graph_chunks({"kb-a#1", "kb-b#1"}, cli="ssh hub docker exec gestalt-falkordb redis-cli") == {("kb-a#2", sha("body"))}
    remote = " ".join(seen["argv"][2:])          # what the remote shell will parse
    parts = _shlex.split(remote)                  # must survive that parse intact
    assert parts[-3] == "GRAPH.RO_QUERY" and parts[-1].startswith("MATCH (e:Episodic)") and '"kb-a#1"' in parts[-1]


# ---- Round 22: the resend, the backlog's end and a rollback ----------------------------------------------------------------

def _obsolete(rig):
    """A synced entry whose ledger also holds a chunk number that the entry no longer has. Everything real has landed."""
    run(rig)
    st = ledger_of(rig)
    st["#chunks"].update({"kb-fixture#99": "old", "kb-gone#1": "old"})
    rig.state.write_text(json.dumps(st))
    graph(rig, {n: [t] for n, t in rig.stub.bodies.items()})
    rig.stub.received.clear()


def test_a_resend_that_sends_nothing_does_not_call_an_edit_sent(rig):
    """WAVE W1: the resend of an obsolete chunk wrote the hash of an unsent edit, so the plain sync after it sent nothing."""
    _obsolete(rig)
    f = rig.tmp / "knowledge" / "fixture.md"
    f.write_text(f.read_text() + "an edit that waits\n")
    before = {n: h for n, h in ledger_of(rig)["#chunks"].items() if n not in ("kb-fixture#99", "kb-gone#1")}
    assert run(rig, "--reconcile", "--resend").returncode == 0
    assert rig.stub.received == [] and ledger_of(rig)["#chunks"] == before, "no hash changes without a send"
    run(rig)
    assert len(rig.stub.received) == 1


def test_the_backlog_empties_when_an_entry_lost_a_chunk_or_its_file(rig):
    """WAVE W2, OPERATOR 5: a name that no entry has any more stayed in #held, so the backlog flag had no end."""
    _obsolete(rig)
    st = ledger_of(rig)
    del st[ledger.LANDED]
    rig.state.write_text(json.dumps(st))
    run(rig, "--reconcile", "--resend")
    assert sorted(ledger_of(rig)["#held"]) == ["kb-fixture#99", "kb-gone#1"]
    run(rig, "--reconcile", "--resend", GESTALT_SYNC_RESEND_BACKLOG="1")
    st = ledger_of(rig)
    assert st["#held"] == {} and not {"kb-fixture#99", "kb-gone#1"} & set(st["#chunks"]) and rig.stub.received == []
    assert "missing" not in run(rig, "--reconcile").stdout


def test_an_entry_that_comes_back_is_sent_again(rig):
    """A file that was away for one drain (a revert, a checkout in progress) lost its chunks, and its file hash hid it from every later sync."""
    run(rig)
    f = rig.tmp / "knowledge" / "fixture.md"
    text = f.read_text()
    f.unlink()
    run(rig, "--reconcile", "--resend")
    assert ledger_of(rig)["#chunks"] == {}
    f.write_text(text)
    rig.stub.received.clear()
    run(rig)
    assert len(rig.stub.received) >= 2


def test_an_absent_knowledge_folder_forgets_nothing(rig):
    _obsolete(rig)
    before = ledger_of(rig)["#chunks"]
    run(rig, "--reconcile", "--resend", GESTALT_KNOWLEDGE_DIR=str(rig.tmp / "not-mounted"))
    assert ledger_of(rig)["#chunks"] == before


def test_only_an_attempt_that_graphiti_answered_counts_as_a_try(rig):
    """WAVE W6: with Graphiti unreachable nothing was sent, and both chunks were marked as tried."""
    run(rig)
    names = sorted(rig.stub.received)
    run(rig, "--reconcile", "--resend", GRAPHITI_URL="http://127.0.0.1:9")
    assert not ledger_of(rig).get("#tries")
    rig.stub.received.clear()
    rig.stub.fail = {names[0]}
    run(rig, "--reconcile", "--resend")
    assert rig.stub.received == names[1:] and {n: t[0] for n, t in ledger_of(rig)["#tries"].items()} == dict.fromkeys(names, 1)


def test_an_empty_batch_number_means_all(rig):
    """WAVE W8: int("") ended the resend with a traceback, and gpu-drain then skipped the plain sync."""
    run(rig)
    rig.stub.received.clear()
    r = run(rig, "--reconcile", "--resend", GESTALT_SYNC_MAX_ENTRIES="")
    assert r.returncode == 0 and rig.stub.received, r.stderr


def test_marks_of_an_older_build_are_not_marks_by_text(rig, monkeypatch):
    """OPERATOR 4: after a rollback the old build marks by name in #landed. The next release must not take those for landed texts."""
    run(rig)
    names = sorted(rig.stub.received)
    run(rig, "--reconcile")
    st = ledger_of(rig)
    st["#landed"] = dict(st["#chunks"])
    rig.state.write_text(json.dumps(st))
    monkeypatch.setenv("GRAPH", rig.env["GRAPH"])
    assert ledger.reconcile(str(rig.state), cli=rig.env["GESTALT_FALKORDB_CLI"], dry_run=True) == ([], names)


def test_the_resend_says_how_many_entries_it_took(rig):
    for n in "ab":
        (rig.tmp / "knowledge" / f"{n}.md").write_text(f"# {n}\n")
    run(rig)
    out = rig.tmp / "resent"
    run(rig, "--reconcile", "--resend", GESTALT_SYNC_RESENT_OUT=str(out), GESTALT_SYNC_MAX_ENTRIES="2")
    assert out.read_text() == "2\n"
