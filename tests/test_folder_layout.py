"""Any folder of Markdown notes can be indexed and searched (GESTALT_LAYOUT=folder), and the private layout keeps its rules.

Every case runs the shipped scripts as a user does: the index builder, `tools/gestalt search` and the server's read function, on a copy of
tests/fixtures/notes. The awkward files (a Latin-1 note, a .env, links) are written at run time, because a public export refuses to ship them.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "notes"
BUILDER = REPO / "tools" / "gestalt-index-builder.py"
CLI = REPO / "tools" / "gestalt"
READ = "import sys, gestalt_mcp_server as m; print(m._impl.read_entry(sys.argv[1]))"
SEARCH = "import json, sys; from gestalt_mcp_server import gestalt_search_fts as s; print(json.dumps(s(sys.argv[1])))"


class Notes:
    """A notes folder and the commands a user runs on it."""

    def __init__(self, root: Path, home: Path, layout: str | None = "folder"):
        self.root, self.home = root, home
        self.env = {k: v for k, v in os.environ.items() if k not in ("GESTALT_LAYOUT", "GESTALT_SEARCH_DIR", "GESTALT_STATE_DIR", "XDG_CACHE_HOME")}
        self.env.update(HOME=str(home), GESTALT_DIR=str(root), GESTALT_PYTHON=sys.executable, GESTALT_NO_VENV_REEXEC="1", PYTHONIOENCODING="utf-8")
        if layout:
            self.env["GESTALT_LAYOUT"] = layout

    def run(self, *argv, **env) -> subprocess.CompletedProcess:
        return subprocess.run([str(a) for a in argv], env={**self.env, **env}, capture_output=True, text=True, encoding="utf-8", timeout=60)

    def index(self, *flags, **env) -> str:
        r = self.run(sys.executable, BUILDER, "--fts-only", *flags, **env)
        assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
        return r.stdout + r.stderr

    def search(self, query: str) -> str:
        r = self.run(CLI, "search", query)
        assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
        return r.stdout

    def python(self, code: str, *args) -> str:
        r = self.run(sys.executable, "-c", code, *args, PYTHONPATH=str(REPO / "tools"))
        assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
        return r.stdout.rstrip("\n")

    def read(self, name: str) -> str:
        return self.python(READ, name)

    def rows(self, query: str) -> list[dict]:
        return json.loads(self.python(SEARCH, query))

    def files(self, query: str) -> list[str]:
        return list(dict.fromkeys(r["file_path"] for r in self.rows(query)))


@pytest.fixture
def notes(tmp_path):
    root, home = tmp_path / "my notes", tmp_path / "home"  # a space in the path, as in many real folders
    shutil.copytree(FIXTURE, root)
    home.mkdir(exist_ok=True)
    return Notes(root, home)


def _tree(root: Path) -> dict[str, tuple]:
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(root.rglob("*"))}


def test_a_nested_note_is_found_from_the_command_line(notes):
    notes.index()
    assert re.search(r"1\. .*\(birds/zebra-finch\.md\)", notes.search("zebra crossing"))


def test_search_finds_its_own_code_when_the_notes_live_elsewhere(tmp_path):
    """The private layout too: GESTALT_DIR names a root with knowledge/ and no tools/."""
    root, home = tmp_path / "root", tmp_path / "home"
    home.mkdir(exist_ok=True)
    shutil.copytree(FIXTURE / "birds", root / "knowledge")
    notes = Notes(root, home, layout=None)
    notes.index()
    assert "(knowledge/zebra-finch.md)" in notes.search("zebra crossing")


def test_two_notes_with_one_file_name_stay_apart(notes):
    notes.index()
    assert notes.rows("sourdough starter")[0]["slug"] == "kitchen/plan"
    assert notes.rows("rhubarb stalks")[0]["slug"] == "garden/plan"
    assert "Feed the sourdough" in notes.read("kitchen/plan") and "Mulch the rhubarb" in notes.read("garden/plan")
    missed = notes.read("plan")
    assert "kitchen/plan" in missed and "garden/plan" in missed, "a bare name lists the notes it could mean"


@pytest.mark.parametrize("name", ["../outside", "kitchen/../../outside", "/etc/hosts", "kitchen//plan", "", ".hidden/secret", "node_modules/pkg/readme"])
def test_the_read_tool_refuses_a_name_outside_the_notes(notes, name):
    (notes.root.parent / "outside.md").write_text("OUTSIDE\n", encoding="utf-8")
    for d in (".hidden", "node_modules/pkg"):
        (notes.root / d).mkdir(parents=True)
    (notes.root / ".hidden" / "secret.md").write_text("OUTSIDE\n", encoding="utf-8")
    (notes.root / "node_modules" / "pkg" / "readme.md").write_text("OUTSIDE\n", encoding="utf-8")
    notes.index()
    out = notes.read(name)
    assert "OUTSIDE" not in out and out.startswith("Invalid"), out


def test_an_absolute_path_to_a_note_in_the_folder_is_refused_too(notes):
    notes.index()
    assert notes.read(str(notes.root / "kitchen" / "plan")).startswith("Invalid")


def test_a_note_that_is_not_utf8_is_indexed_and_reported(notes):
    (notes.root / "kitchen" / "creme.md").write_bytes("# Crème\n\nWhisk the custard until it coats a spoon.\n".encode("latin-1"))
    out = notes.index()
    assert len([ln for ln in out.splitlines() if "creme.md" in ln]) == 1, out
    assert notes.files("whisk custard") == ["kitchen/creme.md"] and notes.files("zebra crossing") == ["birds/zebra-finch.md"]


@pytest.mark.parametrize("layout", [None, "folder"])
def test_a_note_whose_file_name_is_not_utf8_is_left_out_with_a_warning(tmp_path, layout):
    """Old archives leave Latin-1 file names behind. One of them used to stop the whole index."""
    root, home = tmp_path / "root", tmp_path / "home"
    home.mkdir()
    folder = root if layout else root / "knowledge"
    shutil.copytree(FIXTURE / "birds", folder)
    text = "# Bed\n\nPersimmon in the badly named note.\n"
    try:
        (folder / os.fsdecode(b"b\xe8d.md")).write_text(text, encoding="utf-8")
        if layout:
            (folder / os.fsdecode(b"caf\xe9")).mkdir()
            (folder / os.fsdecode(b"caf\xe9") / "menu.md").write_text(text, encoding="utf-8")
    except (OSError, UnicodeError):
        pytest.skip("this file system refuses a file name that is not UTF-8")
    notes = Notes(root, home, layout)
    out = notes.index()
    names = [r"b\xe8d.md"] + ([r"caf\xe9/menu.md"] if layout else [])
    for name in names:
        assert len([ln for ln in out.splitlines() if name in ln and "left out" in ln]) == 1, out
    assert "zebra-finch.md" in notes.search("zebra crossing") and notes.files("persimmon") == []
    assert "up to date" in notes.index(), "the left-out note does not make every run a rebuild"
    assert "not found" in notes.read("d.md"), "a name that is not there"
    hint = notes.read("d")
    assert "not found" in hint and "Persimmon" not in hint, "the list of similar names can be printed"
    assert notes.read(os.fsdecode(b"b\xe8d")).startswith("Invalid")


def test_a_deleted_note_leaves_the_index(notes):
    notes.index()
    assert notes.files("zebra crossing") == ["birds/zebra-finch.md"]
    (notes.root / "birds" / "zebra-finch.md").unlink()
    notes.index()
    assert notes.files("zebra crossing") == []


def test_a_note_that_arrives_with_an_old_file_time_is_indexed(notes):
    """A copy from another disk or an archive keeps its old time, so file times alone miss it."""
    notes.index()
    new = notes.root / "birds" / "kestrel.md"
    new.write_text("# Kestrel\n\nThe kestrel hovers over the verge.\n", encoding="utf-8")
    os.utime(new, (1_000_000_000, 1_000_000_000))
    notes.index()
    assert notes.files("kestrel hovers") == ["birds/kestrel.md"]
    assert "up to date" in notes.index()


def test_an_empty_folder_gives_no_results_and_no_error(notes):
    notes.index()
    shutil.rmtree(notes.root)
    notes.root.mkdir()
    notes.index()
    assert "No results for" in notes.search("zebra crossing"), "the last note was deleted, so nothing may be returned"


def test_a_folder_that_never_held_a_note_can_be_searched(tmp_path):
    root, home = tmp_path / "empty", tmp_path / "home"
    root.mkdir()
    home.mkdir(exist_ok=True)
    notes = Notes(root, home)
    notes.index()
    assert "No results for" in notes.search("zebra crossing")


def test_a_dotenv_in_the_notes_folder_is_not_read(notes, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    marker = tmp_path / "sourced"
    (notes.root / ".env").write_text(f"GESTALT_SEARCH_DIR={elsewhere}\ntouch {marker}\n", encoding="utf-8")
    notes.index()
    assert "birds/zebra-finch.md" in notes.search("zebra crossing")
    assert not elsewhere.exists() and not marker.exists()


def test_skipped_folders_and_links_that_leave_are_not_indexed(notes, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.md").write_text("# Leak\n\nPersimmon outside the folder.\n", encoding="utf-8")
    for d in (".obsidian", ".git", "node_modules/pkg", "kitchen/.trash"):
        (notes.root / d).mkdir(parents=True)
        (notes.root / d / "note.md").write_text("# Hidden\n\nPersimmon in a skipped folder.\n", encoding="utf-8")
    (notes.root / "linked-folder").symlink_to(outside, target_is_directory=True)
    (notes.root / "linked-note.md").symlink_to(outside / "leak.md")
    (notes.root / "broken.md").symlink_to(tmp_path / "nowhere.md")
    (notes.root / "kitchen" / "loop").symlink_to(notes.root, target_is_directory=True)
    notes.index()
    assert notes.files("persimmon") == []
    assert notes.files("zebra crossing") == ["birds/zebra-finch.md"], "a link back into the folder adds no second copy"
    assert "Persimmon" not in notes.read("linked-note") and "Persimmon" not in notes.read("linked-folder/leak")


def test_a_folder_called_rules_or_skills_holds_plain_notes(notes):
    for d in ("rules", ".claude/rules", ".claude/skills/tidy"):
        (notes.root / d).mkdir(parents=True)
    (notes.root / "rules" / "chess.md").write_text("# Zugzwang\n\n## Moves\n\nTouch a piece and you must move it.\n", encoding="utf-8")
    (notes.root / ".claude" / "rules" / "house.md").write_text("# House\n\nQuince jelly rule.\n", encoding="utf-8")
    (notes.root / ".claude" / "skills" / "tidy" / "SKILL.md").write_text("---\nname: tidy\ndescription: quince tidy\n---\n\nTidy.\n", encoding="utf-8")
    notes.index()
    assert notes.files("quince") == []
    assert [(r["slug"], r["heading"]) for r in notes.rows("zugzwang") if r["heading"] == "Moves"] == [("rules/chess", "Moves")], "the title reaches every section"
    assert notes.python("import json, gestalt_mcp_server as m; print(json.dumps(m.gestalt_route('quince tidy')))") == "[]"


def test_the_notes_folder_is_never_written_to(notes):
    before = _tree(notes.root)
    notes.index()
    notes.search("zebra crossing")
    notes.read("kitchen/plan")
    notes.run(CLI, "rebuild")
    assert _tree(notes.root) == before
    assert [p.name for p in (notes.home / ".cache" / "gestalt-memory").glob("*/gestalt.db")] == ["gestalt.db"] or sys.platform != "linux"


def test_two_notes_folders_do_not_share_an_index(notes, tmp_path):
    other = Notes(tmp_path / "other" / "my notes", notes.home)
    other.root.mkdir(parents=True)
    (other.root / "tea.md").write_text("# Tea\n\nSteep the oolong for three minutes.\n", encoding="utf-8")
    notes.index()
    other.index()
    assert other.files("oolong") == ["tea.md"] and other.files("zebra crossing") == []
    assert notes.files("zebra crossing") == ["birds/zebra-finch.md"] and notes.files("oolong") == []


def test_the_other_commands_refuse_a_plain_folder(notes):
    r = notes.run(CLI, "rebuild")
    assert r.returncode == 2 and "GESTALT_LAYOUT=folder" in r.stderr


@pytest.mark.parametrize("env, word", [({"GESTALT_DIR": "/no/such/folder"}, "GESTALT_DIR"), ({"GESTALT_DIR": ""}, "GESTALT_DIR"), ({"GESTALT_LAYOUT": "flat"}, "GESTALT_LAYOUT")])
def test_a_wrong_setting_is_named_and_never_falls_back_to_the_tools_own_checkout(notes, env, word):
    for argv in ((sys.executable, BUILDER, "--fts-only"), (CLI, "search", "zebra")):
        r = notes.run(*argv, **env)
        assert r.returncode != 0 and word in (r.stdout + r.stderr).splitlines()[-1], (argv, r.stdout, r.stderr)


def _checkout(tmp_path: Path) -> Path:
    """The tools folder of a copied checkout with one note, so that a run which falls back to it writes nothing into this repository."""
    tools = tmp_path / "checkout" / "tools"
    shutil.copytree(REPO / "tools", tools, ignore=shutil.ignore_patterns("fleet", "node_modules", "__pycache__"))
    (tools.parent / "evals" / "retrieval").mkdir(parents=True)
    shutil.copy(REPO / "evals" / "retrieval" / "fusion.py", tools.parent / "evals" / "retrieval")
    shutil.copytree(FIXTURE / "birds", tools.parent / "knowledge")
    return tools


@pytest.mark.parametrize("layout", [None, "folder"])
def test_search_names_a_missing_folder_and_returns_nothing_from_the_tools_own_checkout(tmp_path, layout):
    """A mistyped GESTALT_DIR used to be an error, then for a while it searched the checkout that holds the script."""
    tools = _checkout(tmp_path)  # it gets an index of its own, so a fallback would show as results
    home = tmp_path / "home"
    home.mkdir()
    own = Notes(tools.parent, home, layout=None)
    own.index()
    del own.env["GESTALT_DIR"]
    r = own.run(tools / "gestalt", "search", "zebra crossing")
    assert r.returncode == 0 and "(knowledge/zebra-finch.md)" in r.stdout, "an unset GESTALT_DIR still means the script's own checkout"
    missing = tmp_path / "no" / "such"
    r = Notes(missing, home, layout).run(tools / "gestalt", "search", "zebra crossing")
    assert r.returncode != 0, r.stdout
    assert str(missing) in r.stdout + r.stderr and "zebra-finch" not in r.stdout


@pytest.mark.parametrize("layout", ["folder", None])
@pytest.mark.parametrize("script", ["gestalt-index-builder.py", "gestalt-mcp-server.py"])
def test_the_builder_and_the_server_stop_on_a_missing_folder(tmp_path, script, layout):
    """Started directly, both used the checkout that holds them, so a mistyped GESTALT_DIR indexed or served the wrong notes."""
    tools, missing = _checkout(tmp_path), tmp_path / "no" / "such"
    flags = ["--fts-only"] if "builder" in script else []
    r = Notes(missing, tmp_path, layout).run(sys.executable, tools / script, *flags)
    assert r.returncode != 0, r.stdout
    assert str(missing) in r.stderr, (r.stdout + r.stderr)[-800:]
    assert not (tools.parent / ".search").exists(), "the checkout beside the script was indexed"


def test_health_does_not_report_the_tools_own_index_for_a_missing_folder(tmp_path):
    missing = tmp_path / "no" / "such"
    probe = f'set -- help; . "{CLI}" >/dev/null; resolve_db_path'  # health itself calls services, so only the path it reports is read
    r = Notes(missing, tmp_path, layout=None).run("bash", "-c", probe, CLI)
    assert r.stdout.strip() == str(missing / ".search" / "gestalt.db"), r.stderr


def test_the_server_offers_the_two_tools_a_plain_folder_supports(notes):
    pytest.importorskip("mcp")
    code = "import asyncio, gestalt_mcp_server as m; print(sorted(t.name for t in asyncio.run(m.build_mcp().list_tools())))"
    assert notes.python(code) == "['gestalt_read', 'gestalt_search']"


def test_the_default_layout_reads_what_it_read_before(tmp_path):
    """knowledge/*.md and .claude/rules/*.md, flat, with the index beside them."""
    root, home = tmp_path / "root", tmp_path / "home"
    home.mkdir(exist_ok=True)
    shutil.copytree(FIXTURE, root / "knowledge")
    (root / ".claude" / "rules").mkdir(parents=True)
    (root / ".claude" / "rules" / "zebra-rule.md").write_text("# Rule\n\nZebra rule.\n", encoding="utf-8")
    (root / "loose.md").write_text("# Loose\n\nZebra outside knowledge.\n", encoding="utf-8")
    (root / "knowledge" / "top.md").write_text("# Top\n\nZebra at the top.\n", encoding="utf-8")
    notes = Notes(root, home, layout=None)
    notes.index()
    assert sorted(notes.files("zebra")) == [".claude/rules/zebra-rule.md", "knowledge/top.md"]
    assert (root / ".search" / "gestalt.db").is_file()
    assert notes.read("birds/zebra-finch").startswith("Invalid slug")


def test_a_skill_or_a_rule_whose_name_is_not_utf8_is_left_out_with_a_warning(tmp_path):
    root, home = tmp_path / "root", tmp_path / "home"
    home.mkdir()
    shutil.copytree(FIXTURE / "birds", root / "knowledge")
    bad = os.fsdecode(b"b\xe8d")
    try:
        (root / ".claude" / "skills" / bad).mkdir(parents=True)
    except OSError:
        pytest.skip("this file system refuses a name that is not UTF-8")
    (root / ".claude" / "skills" / "plan").mkdir()
    (root / ".claude" / "rules").mkdir()
    for path in (root / ".claude" / "skills" / bad / "SKILL.md", root / ".claude" / "skills" / "plan" / "SKILL.md", root / ".claude" / "rules" / f"{bad}.md"):
        path.write_text("---\ndescription: plan a garden bed\n---\n\n# Bed\n\nZebra grass goes last.\n", encoding="utf-8")
    notes = Notes(root, home, layout=None)
    out = notes.index()
    assert sum("not valid UTF-8" in ln and "b\\xe8d" in ln for ln in out.splitlines()) == 2, out
    assert "Indexed 1 skills" in out, out
    assert notes.files("zebra") == ["knowledge/zebra-finch.md"]
