"""A whole session with `gestalt-memory serve` over standard input and output, as an agent holds one."""
import json
import shutil
import subprocess
import threading

import package_tree
import pytest

pytest.importorskip("mcp")


class Session:
    """A JSON-RPC client in a few lines, so the test depends on the protocol and not on the client library."""

    def __init__(self, cmd, *args):
        self.proc = subprocess.Popen([*cmd.argv, "serve", *map(str, args)], env=cmd.env, cwd=cmd.home, text=True, encoding="utf-8",
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.timer = threading.Timer(60, self.proc.kill)  # a server that never answers ends the read below
        self.timer.start()
        self.id = 0

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.id += 1
            msg["id"] = self.id
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        while not notify:
            line = self.proc.stdout.readline()
            assert line, f"the server ended during {method}"
            reply = json.loads(line)  # anything that is not JSON-RPC on standard output breaks a client, so it fails here
            if reply.get("id") == self.id:
                return reply["result"]

    def call(self, tool, **arguments):
        return "\n".join(c["text"] for c in self.send("tools/call", {"name": tool, "arguments": arguments})["content"])

    def close(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=30)
        self.timer.cancel()
        return code


@pytest.fixture
def session(tmp_path):
    notes = tmp_path / "notes"
    shutil.copytree(package_tree.FIXTURE, notes)
    tree = None if package_tree.installed() else package_tree.lay_out(tmp_path / "package")
    cmd = package_tree.Command(tree, tmp_path / "home")
    s = Session(cmd, "--notes", notes)
    s.notes, s.cmd = notes, cmd
    s.send("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})
    s.send("notifications/initialized", notify=True)
    yield s
    s.timer.cancel()
    if s.proc.poll() is None:
        s.proc.kill()
    s.proc.wait()


def test_a_session_lists_two_tools_searches_reads_and_ends(session):
    assert sorted(t["name"] for t in session.send("tools/list")["tools"]) == ["gestalt_read", "gestalt_search"]
    assert "birds/zebra-finch.md" in session.call("gestalt_search", query="zebra crossing")
    assert "Millet in the morning" in session.call("gestalt_read", slug="birds/zebra-finch")
    assert "Invalid name" in session.call("gestalt_read", slug="../../etc/hosts")
    assert session.close() == 0
    assert not (session.cmd.home / ".claude").exists()


def test_a_note_written_during_the_session_is_found(session):
    assert "persimmon.md" not in session.call("gestalt_search", query="persimmon")
    (session.notes / "persimmon.md").write_text("# Fruit\n\nPersimmon by the wall.\n", encoding="utf-8")
    assert "persimmon.md" in session.call("gestalt_search", query="persimmon")
    (session.notes / "persimmon.md").unlink()
    assert "persimmon.md" not in session.call("gestalt_search", query="persimmon")
