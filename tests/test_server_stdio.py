"""A whole session with `gestalt-memory serve` over standard input and output, as an agent holds one."""
import shutil

import package_tree
import pytest

pytest.importorskip("mcp")


@pytest.fixture
def session(tmp_path):
    notes = tmp_path / "notes"
    shutil.copytree(package_tree.FIXTURE, notes)
    tree = None if package_tree.installed() else package_tree.lay_out(tmp_path / "package")
    cmd = package_tree.Command(tree, tmp_path / "home")
    s = package_tree.Session([*cmd.argv, "serve", "--notes", str(notes)], cmd.env, cmd.home)
    s.notes, s.cmd = notes, cmd
    s.start()
    yield s
    s.stop()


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
