"""A note that was deleted from disk leaves the index at the next build.

The check compared file times only. A deleted note has no file time, so the builder said "up to date" and search went on returning it.
Every case runs the real builder and the real search in the default layout, on invented notes.
"""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
BUILDER = REPO / "tools" / "gestalt-index-builder.py"
SEARCH = "import json, sys; from gestalt_mcp_server import gestalt_search_fts as s; print(json.dumps([r['file_path'] for r in s(sys.argv[1])]))"


@pytest.fixture
def notes(tmp_path):
    root = tmp_path / "root"
    (root / "knowledge").mkdir(parents=True)
    (root / "knowledge" / "wren.md").write_text("# Wren\n\n## Nest\n\nThe wren builds a domed nest in the ivy.\n", encoding="utf-8")
    (root / "knowledge" / "gravy.md").write_text("# Gravy\n\n## Roux\n\nBrown the flour slowly for a dark gravy.\n", encoding="utf-8")
    return root


def _run(root: Path, *argv: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("GESTALT_LAYOUT", "GESTALT_SEARCH_DIR")}
    env.update(GESTALT_DIR=str(root), PYTHONPATH=str(REPO / "tools"), GESTALT_NO_VENV_REEXEC="1")
    r = subprocess.run([sys.executable, *argv], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _build(root: Path) -> str:
    return _run(root, str(BUILDER), "--fts-only")


def test_a_deleted_note_is_not_returned_after_the_next_build(notes):
    _build(notes)
    assert "wren.md" in _run(notes, "-c", SEARCH, "wren nest ivy")
    (notes / "knowledge" / "wren.md").unlink()
    out = _build(notes)
    assert "wren.md" not in _run(notes, "-c", SEARCH, "wren nest ivy"), f"the deleted note is still returned; the builder said: {out.strip()}"
    assert "gravy.md" in _run(notes, "-c", SEARCH, "dark gravy"), "the note that stayed is still found"


def test_a_renamed_note_is_returned_under_its_new_name_only(notes):
    _build(notes)
    (notes / "knowledge" / "wren.md").rename(notes / "knowledge" / "troglodytes.md")  # a rename keeps the old file time
    _build(notes)
    found = _run(notes, "-c", SEARCH, "wren nest ivy")
    assert "troglodytes.md" in found and "knowledge/wren.md" not in found, found


def test_check_reports_a_deleted_note(notes):
    _build(notes)
    assert "up to date" in _run(notes, str(BUILDER), "--fts-only", "--check")
    (notes / "knowledge" / "wren.md").unlink()
    assert "rebuild required" in _run(notes, str(BUILDER), "--fts-only", "--check")


def test_an_unchanged_folder_is_not_rebuilt(notes):
    """The other side of the check: a note with no text has no rows, and that must not read as a missing note on every run."""
    (notes / "knowledge" / "empty.md").write_text("", encoding="utf-8")
    _build(notes)
    assert "up to date" in _build(notes)


def test_no_row_of_a_deleted_note_stays_in_any_table(notes):
    _build(notes)
    (notes / "knowledge" / "wren.md").unlink()
    _build(notes)
    db = sqlite3.connect(notes / ".search" / "gestalt.db")
    try:
        assert [r[0] for r in db.execute("SELECT DISTINCT slug FROM sections_meta")] == ["gravy"]
        assert db.execute("SELECT COUNT(*) FROM sections_fts WHERE sections_fts MATCH 'wren'").fetchone()[0] == 0
    finally:
        db.close()
