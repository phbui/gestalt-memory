"""One note that is not UTF-8 no longer stops the index.

Its bad bytes are read as replacement characters, a warning names the file once, and every other note is indexed.
A git-crypt blob is not such a note: it means a locked clone, and the build still stops there and keeps the old index.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
BUILDER = REPO / "tools" / "gestalt-index-builder.py"
SEARCH = "import json, sys; from gestalt_mcp_server import gestalt_search_fts as s; print(json.dumps([[r['file_path'], r['content']] for r in s(sys.argv[1])]))"
READ = "import sys, gestalt_mcp_server as m; print(m._impl.read_entry(sys.argv[1]))"


@pytest.fixture
def notes(tmp_path):
    root = tmp_path / "root"
    (root / "knowledge").mkdir(parents=True)
    (root / "knowledge" / "owl.md").write_text("# Owl\n\n## Call\n\nThe tawny owl calls from the beech.\n", encoding="utf-8")
    (root / "knowledge" / "creme.md").write_bytes("# Crème\n\n## Custard\n\nWhisk the custard for the crème until it coats a spoon.\n".encode("latin-1"))
    return root


def _run(root: Path, *argv: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("GESTALT_LAYOUT", "GESTALT_SEARCH_DIR")}
    env.update(GESTALT_DIR=str(root), PYTHONPATH=str(REPO / "tools"), GESTALT_NO_VENV_REEXEC="1", PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, *argv], env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)


def _build(root: Path) -> subprocess.CompletedProcess:
    return _run(root, str(BUILDER), "--fts-only")


def test_a_note_that_is_not_utf8_does_not_stop_the_index(notes):
    r = _build(notes)
    assert r.returncode == 0, r.stderr[-600:]
    assert "owl.md" in _run(notes, "-c", SEARCH, "tawny owl").stdout, "the good note is indexed"
    assert "creme.md" in _run(notes, "-c", SEARCH, "whisk custard spoon").stdout, "the readable words of the bad note are searchable"


def test_the_warning_names_the_file_once(notes):
    r = _build(notes)
    lines = [ln for ln in (r.stdout + r.stderr).splitlines() if "not valid UTF-8" in ln]
    assert len(lines) == 1 and "creme.md" in lines[0], (r.stdout + r.stderr)[-800:]


def test_a_restricted_note_with_a_bad_byte_stays_restricted(notes):
    """The note used to stop the build, so it never reached the index. Now it does, and its marker must come with it."""
    (notes / "knowledge" / "secret-sauce.md").write_bytes("---\nsensitivity: restricted\n---\n\n## Sauce\n\nThe sauce needs jalapeño and lime.\n".encode("latin-1"))
    assert _build(notes).returncode == 0
    out = _run(notes, "-c", SEARCH, "sauce lime").stdout
    assert "withheld" in out and "needs jalape" not in out, out
    assert "withheld" in _run(notes, "-c", READ, "secret-sauce").stdout


def test_the_read_tool_opens_the_note(notes):
    r = _run(notes, "-c", READ, "creme")
    assert r.returncode == 0, r.stderr[-600:]
    assert "Whisk the custard" in r.stdout


def test_a_note_that_holds_no_text_is_left_out_with_a_warning(notes):
    """UTF-16 and binary files hold NUL bytes. Replacement characters would index noise and hide a `sensitivity: restricted` line."""
    (notes / "knowledge" / "wide.md").write_bytes("---\nsensitivity: restricted\n---\n\nMarmalade for the wide note.\n".encode("utf-16"))
    r = _build(notes)
    assert r.returncode == 0, r.stderr[-600:]
    assert any("wide.md" in ln and "left out" in ln for ln in r.stderr.splitlines()), r.stderr
    assert "wide.md" not in _run(notes, "-c", SEARCH, "marmalade wide note").stdout
    out = _run(notes, "-c", READ, "wide").stdout
    assert "Marmalade" not in out and "armalade" not in out.replace("\0", ""), out


def test_a_locked_clone_still_stops_the_build_and_keeps_the_index(notes):
    """This passed before the change and must keep passing."""
    (notes / "knowledge" / "creme.md").unlink()
    assert _build(notes).returncode == 0
    (notes / "knowledge" / "owl.md").write_bytes(b"\x00GITCRYPT\x00" + bytes(range(128, 256)))
    later = (notes / ".search" / "gestalt.db").stat().st_mtime + 10
    os.utime(notes / "knowledge" / "owl.md", (later, later))
    r = _build(notes)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "owl.md" in _run(notes, "-c", SEARCH, "tawny owl").stdout, "the last good index is still there"
