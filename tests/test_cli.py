"""The gestalt-memory command, run as a user runs it: a fresh home folder, a copy of the invented notes, and no other setting."""
import json
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import package_tree
import pytest


@pytest.fixture(scope="session")
def tree(tmp_path_factory):
    return None if package_tree.installed() else package_tree.lay_out(tmp_path_factory.mktemp("package"))


@pytest.fixture
def cmd(tree, tmp_path):
    return package_tree.Command(tree, tmp_path / "home")


@pytest.fixture
def notes(tmp_path):
    root = tmp_path / "notes"
    shutil.copytree(package_tree.FIXTURE, root)
    (root / "kitchen" / "creme.md").write_bytes("# Crème\n\nWhisk the custard with a wooden spoon.\n".encode("latin-1"))
    (root / ".env").write_text("GESTALT_SEARCH_DIR=/nonexistent/from-the-notes\n", encoding="utf-8")
    return root


def _tree_state(root: Path) -> dict[str, tuple]:
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*")}


def _index(cmd, kind: str) -> list[str]:
    return [f for f in cmd.files() if f.endswith(f"/{kind}/gestalt.db")]


# --- search ----------------------------------------------------------------------------------------

def test_the_sample_search_prints_numbered_sections(cmd):
    r = cmd.run("search", "--sample", "-n", "2", "why use ranks instead of scores")
    lines = r.stdout.splitlines()
    assert r.returncode == 0, r.stderr
    assert lines[0] == "1. sample-rank-fusion.md > Why ranks and not scores"
    assert lines[1].startswith("   Keyword scores and vector distances live on different scales and drift as the corpus grows. ")
    assert lines[2] == "2. sample-rank-fusion.md > Formula"
    assert len(lines) == 4 and r.stderr == ""


def test_a_nested_note_is_found_and_the_notes_are_never_changed(cmd, notes):
    before = _tree_state(notes)
    r = cmd.run("search", "--notes", notes, "zebra crossing")
    assert r.returncode == 0 and r.stdout.startswith("1. birds/zebra-finch.md > Crossing the aviary\n"), r.stdout + r.stderr
    assert _tree_state(notes) == before


def test_the_index_goes_to_the_cache_folder_and_nothing_else_is_written(cmd, notes):
    """The query log, the relay's state and every other file of the private setup stay away."""
    assert cmd.run("search", "--notes", notes, "zebra crossing").returncode == 0
    assert len(_index(cmd, "keyword")) == 1
    assert {Path(f).name for f in cmd.files()} == {"gestalt.db", "build.lock"}
    assert not (cmd.home / ".claude").exists()


def test_the_query_log_can_be_turned_on(cmd, notes, tmp_path):
    """The command only sets defaults. A variable that the user sets wins."""
    log = tmp_path / "hits.jsonl"
    cmd.run("search", "--notes", notes, "zebra crossing", GESTALT_HITS_LOG=str(log))
    assert json.loads(log.read_text())["q"] == "zebra crossing"


def test_a_search_follows_added_changed_and_deleted_notes(cmd, notes):
    def found(query):
        r = cmd.run("search", "--notes", notes, query)
        return re.findall(r"^\d+\. (\S+) > ", r.stdout, re.M), r.returncode

    assert found("persimmon") == ([], 1)
    (notes / "garden" / "fruit.md").write_text("# Fruit\n\nPersimmon by the wall.\n", encoding="utf-8")
    assert found("persimmon") == (["garden/fruit.md"], 0)
    (notes / "garden" / "fruit.md").write_text("# Fruit\n\nMedlar by the wall, after the frost.\n", encoding="utf-8")
    assert found("persimmon") == ([], 1) and found("medlar") == (["garden/fruit.md"], 0)
    (notes / "garden" / "fruit.md").unlink()
    assert found("medlar") == ([], 1)


def test_json_output_holds_the_rows(cmd, notes):
    r = cmd.run("search", "--notes", notes, "--json", "-n", "1", "zebra crossing")
    rows = json.loads(r.stdout)
    assert [row["file_path"] for row in rows] == ["birds/zebra-finch.md"] and "aviary" in rows[0]["content"]
    r = cmd.run("search", "--notes", notes, "--json", "xylophone")
    assert (json.loads(r.stdout), r.returncode) == ([], 1)


def test_the_notes_folder_can_come_from_the_environment(cmd, notes):
    r = cmd.run("search", "zebra crossing", GESTALT_NOTES=str(notes))
    assert r.returncode == 0 and "birds/zebra-finch.md" in r.stdout, r.stderr


def test_index_dir_replaces_the_cache_folder(cmd, notes, tmp_path):
    r = cmd.run("search", "--notes", notes, "--index-dir", tmp_path / "elsewhere", "zebra crossing")
    assert r.returncode == 0 and (tmp_path / "elsewhere" / "keyword" / "gestalt.db").is_file()
    assert cmd.files() == []


@pytest.mark.parametrize("sub", [["search", "word"], ["index"], ["serve"], ["doctor"]])
def test_a_missing_folder_is_named_with_code_2(cmd, tmp_path, sub):
    missing = tmp_path / "no" / "such"
    r = cmd.run(sub[0], "--notes", missing, *sub[1:])
    assert r.returncode == 2 and str(missing) in r.stderr and "Traceback" not in r.stderr, r.stderr
    assert cmd.files() == []


@pytest.mark.parametrize("sub", [["search", "word"], ["index"], ["serve"]])
def test_no_folder_at_all_says_how_to_name_one(cmd, sub):
    r = cmd.run(*sub)
    assert r.returncode == 2 and "--notes" in r.stderr and "GESTALT_NOTES" in r.stderr


def test_a_search_without_words_is_refused(cmd, notes):
    r = cmd.run("search", "--notes", notes, "  ")
    assert r.returncode == 2 and r.stdout == "" and "empty" in r.stderr


# --- the semantic extra ----------------------------------------------------------------------------

STUBS = {
    "sqlite_vec/__init__.py": "def load(db):\n    raise RuntimeError('stub')\n",
    "sentence_transformers/__init__.py": "class SentenceTransformer:\n    def __init__(self, *a, **k):\n        raise RuntimeError('the stub was asked to load a model')\n",
}


@pytest.fixture
def extra(cmd, tmp_path):
    """Stand-ins for the packages of the extra, so the rules around the download can be tested without them."""
    for rel, text in STUBS.items():
        (tmp_path / "stubs" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "stubs" / rel).write_text(text, encoding="utf-8")
    cmd.env["PYTHONPATH"] = ":".join(filter(None, [str(tmp_path / "stubs"), cmd.env.get("PYTHONPATH")]))
    return cmd


@pytest.mark.parametrize("sub", [["search", "--semantic", "word"], ["search", "--rerank", "word"], ["index", "--semantic"], ["serve", "--semantic"], ["index", "--rerank"]])
def test_a_missing_extra_is_code_3_with_the_install_line(cmd, notes, sub):
    try:
        import sentence_transformers, sqlite_vec  # noqa: F401, E401
        pytest.skip("the extra is installed here")
    except ImportError:
        pass
    r = cmd.run(sub[0], "--notes", notes, *sub[1:])
    assert r.returncode == 3 and "gestalt-memory[semantic]" in r.stderr, r.stderr
    assert cmd.files() == []


def test_index_semantic_names_the_model_and_stops_without_download(extra, notes):
    r = extra.run("index", "--notes", notes, "--semantic")
    out = r.stdout + r.stderr
    assert r.returncode not in (0, 1) and "asked to load" not in out, out
    for word in ("NovaSearch/stella_en_400M_v5", "1.74 GB", "MIT", "--download"):
        assert word in out, out
    assert "Qwen" not in out and _index(extra, "vector") == []


def test_index_rerank_names_both_models(extra, notes):
    out = extra.run("index", "--notes", notes, "--rerank").stderr
    assert "NovaSearch/stella_en_400M_v5" in out and "Qwen/Qwen3-Reranker-0.6B" in out and "1.19 GB" in out and "Apache-2.0" in out


def test_a_semantic_search_without_a_vector_index_says_what_to_run(extra, notes):
    r = extra.run("search", "--notes", notes, "--semantic", "zebra crossing")
    assert r.returncode == 2 and "index" in r.stderr and "--semantic" in r.stderr and r.stdout == ""


def test_a_printed_command_works_for_a_folder_with_a_space(extra, notes):
    folder = notes.rename(notes.with_name("my notes; echo"))
    r = extra.run("search", "--notes", folder, "--semantic", "zebra")
    command = r.stderr[r.stderr.index("gestalt-memory index"):]
    assert shlex.split(command) == ["gestalt-memory", "index", "--notes", str(folder), "--semantic", "--download"]


def test_the_command_never_asks_another_machine(cmd, notes):
    """The server relays a semantic search to the hub of a fleet when one is configured. The command empties that address."""
    code = ("import argparse, pathlib, sys\nfrom gestalt_core import cli\n"
            "cli._configure(pathlib.Path(sys.argv[1]), argparse.Namespace(index_dir=None))\n"
            "print(repr(cli._load('gestalt_mcp_server')._impl._hub_mcp_url()))")
    env = {**cmd.env, "FLEET_HUB": "hub.example", "FLEET_HUB_NAME": "not-this-machine"}
    r = subprocess.run([sys.executable, "-c", code, str(notes)], env=env, cwd=cmd.home, capture_output=True, text=True, timeout=60)
    assert r.stdout == "''\n", r.stdout + r.stderr


WORD_MODEL = """import hashlib, os
import numpy as np


class SentenceTransformer:
    max_seq_length = 512

    def __init__(self, name, revision=None, **kwargs):
        if os.environ.get("HF_HUB_OFFLINE") != "1":
            print("ONLINE", flush=True)

    def _one(self, text):
        v = np.zeros(2560, dtype=np.float32)
        for word in text.lower().split():
            v[int(hashlib.sha1(word.strip(".,").encode()).hexdigest(), 16) % 2560] += 1
        return v / max(np.linalg.norm(v), 1e-6)

    def encode(self, texts, **kwargs):
        return self._one(texts) if isinstance(texts, str) else np.stack([self._one(t) for t in texts])
"""


def test_a_vector_index_is_built_searched_and_reported_when_it_is_old(extra, notes, tmp_path):
    """The whole path of --semantic with a word-counting stand-in for the model. The profile is one that loads no code of its own."""
    pytest.importorskip("numpy")
    vec = pytest.importorskip("sqlite_vec")
    shutil.rmtree(tmp_path / "stubs" / "sqlite_vec")
    shutil.copytree(Path(vec.__file__).parent, tmp_path / "stubs" / "sqlite_vec")
    (tmp_path / "stubs" / "sentence_transformers" / "__init__.py").write_text(WORD_MODEL, encoding="utf-8")
    extra.env["GESTALT_EMBED_PROFILE"] = "qwen3-4b"
    notes = notes.rename(notes.with_name("my notes"))
    printed = f"gestalt-memory index --notes '{notes}' --semantic"
    refused = extra.run("index", "--notes", notes, "--semantic")
    assert refused.returncode == 3 and "Qwen/Qwen3-Embedding-4B" in refused.stderr
    built = extra.run("index", "--notes", notes, "--semantic", "--download")
    assert built.returncode == 0 and "ONLINE" in built.stderr and "vector" in built.stdout.splitlines()[-1], built.stderr[-1500:]
    absent = extra.run("search", "--notes", notes, "--semantic", "zebra")
    assert absent.returncode == 3 and f"{printed} --download" in absent.stderr
    snapshot = extra.home / ".cache/huggingface/hub/models--Qwen--Qwen3-Embedding-4B/snapshots/5cf2132abc99cad020ac570b19d031efec650f2b"
    snapshot.mkdir(parents=True)
    (snapshot / "model.safetensors").write_text("weights")
    r = extra.run("search", "--notes", notes, "--semantic", "--json", "zebra finch crossing the aviary")
    rows = json.loads(r.stdout)
    assert r.returncode == 0 and rows[0]["file_path"] == "birds/zebra-finch.md" and "score" in rows[0], r.stderr
    assert not any("degraded" in row for row in rows) and "ONLINE" not in r.stdout + r.stderr and "changed" not in r.stderr
    assert extra.run("search", "--notes", notes, "zebra").returncode == 0, "a keyword search has its own index"
    (notes / "new.md").write_text("# New\n\nMore.\n", encoding="utf-8")
    (notes / "README.md").unlink()
    r = extra.run("search", "--notes", notes, "--semantic", "zebra finch")
    assert r.returncode == 0 and "2 notes changed" in r.stderr and printed in r.stderr
    assert extra.run("index", "--notes", notes, "--semantic").returncode == 0
    assert "changed" not in extra.run("search", "--notes", notes, "--semantic", "zebra finch").stderr


# --- index, hook, doctor, bench ---------------------------------------------------------------------

def test_index_prints_where_the_index_is(cmd, notes):
    r = cmd.run("index", "--notes", notes)
    assert r.returncode == 0, r.stderr
    path = Path(r.stdout.splitlines()[-1].split("Index: ", 1)[1])
    assert path.is_file() and path.parent.name == "keyword" and path.is_relative_to(cmd.home)
    assert sqlite3.connect(path).execute("SELECT count(DISTINCT file_path) FROM sections_meta").fetchone()[0] == 6
    assert "creme.md" in r.stderr, "the note that is not UTF-8 is reported"
    first = path.stat().st_mtime_ns
    cmd.run("index", "--notes", notes)
    assert path.stat().st_mtime_ns == first, "nothing changed, so nothing is rebuilt"
    cmd.run("index", "--notes", notes, "--force")
    assert path.stat().st_mtime_ns != first


def test_the_hook_adds_at_most_1500_characters_of_notes(cmd, notes):
    for i in range(6):
        (notes / f"long{i}.md").write_text(f"# Long {i}\n\n" + "zebra crossing the aviary at noon " * 60, encoding="utf-8")
    cmd.run("index", "--notes", notes)
    r = cmd.run("hook", "--notes", notes, stdin=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "where is the zebra crossing"}))
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert r.returncode == 0 and out["hookEventName"] == "UserPromptSubmit"
    text = out["additionalContext"]
    assert 200 < len(text) <= 1500 and len(re.findall(r"^\d\. ", text, re.M)) == 3 and "zebra" in text


def test_the_hook_never_builds_an_index_and_never_stops_a_prompt(cmd, notes, tmp_path):
    """Claude Code drops the prompt when a hook ends with code 2, so every failure here ends with 0 and prints nothing."""
    event = json.dumps({"prompt": "zebra crossing"})
    cases = [((notes,), event), ((notes,), "not json"), ((notes,), "[]"), ((tmp_path / "missing",), event)]
    for (folder,), stdin in cases:
        r = cmd.run("hook", "--notes", folder, stdin=stdin)
        assert (r.returncode, r.stdout) == (0, ""), (folder, stdin, r.stderr)
    assert cmd.run("hook", stdin=event).returncode == 0
    assert cmd.run("hook", "--no-such-flag", stdin=event).returncode == 0
    assert cmd.files() == []


def test_the_hook_leaves_out_restricted_and_deleted_notes(cmd, notes):
    (notes / "secret.md").write_text("---\nsensitivity: restricted\n---\n\n# Secret\n\nQuince in the cellar.\n", encoding="utf-8")
    (notes / "gone.md").write_text("# Gone\n\nQuince in the attic.\n", encoding="utf-8")
    cmd.run("index", "--notes", notes)
    (notes / "gone.md").unlink()
    r = cmd.run("hook", "--notes", notes, stdin=json.dumps({"prompt": "quince"}))
    assert (r.returncode, r.stdout) == (0, "")


def test_doctor_ends_with_ok_and_changes_nothing(cmd, notes):
    before = _tree_state(notes)
    r = cmd.run("doctor", "--notes", notes)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "OK", r.stdout + r.stderr
    assert "6 notes" in r.stdout and "not built" in r.stdout
    assert cmd.files() == [] and _tree_state(notes) == before
    cmd.run("index", "--notes", notes)
    assert "up to date" in cmd.run("doctor", "--notes", notes).stdout
    (notes / "new.md").write_text("# New\n", encoding="utf-8")
    assert "changed" in cmd.run("doctor", "--notes", notes).stdout
    checks = json.loads(cmd.run("doctor", "--notes", notes, "--json").stdout)
    assert checks["ok"] is True and {c["name"] for c in checks["checks"]} >= {"python", "sqlite", "notes", "index", "semantic"}


def test_bench_print_shows_three_commands_and_eight_matching_hashes(cmd):
    r = cmd.run("bench", "--print")
    lines = r.stdout.splitlines()
    assert r.returncode == 0, r.stderr
    assert sum("beir_bench.py" in ln for ln in lines) == 3 and "8 of 8" in r.stdout, r.stdout


def test_bench_stops_when_a_scored_file_was_changed(tree, tmp_path):
    if tree is None:
        pytest.skip("the installed package is not edited")
    copy = tmp_path / "copy"
    shutil.copytree(tree, copy)
    target = copy / "gestalt_core" / "_tree" / "tools" / "gestalt_rank.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    r = package_tree.Command(copy, tmp_path / "home").run("bench", "--print")
    assert r.returncode == 1 and "tools/gestalt_rank.py" in r.stderr and "7 of 8" in r.stdout


def test_help_lists_the_six_subcommands(cmd):
    r = cmd.run("--help")
    assert r.returncode == 0
    for sub in ("search", "index", "serve", "hook", "bench", "doctor"):
        assert re.search(rf"^\s+{sub}\s", r.stdout, re.M), sub


def test_the_version_is_the_installed_one(cmd):
    if not package_tree.installed():
        pytest.skip("the package is not installed here")
    import importlib.metadata

    assert cmd.run("--version").stdout.split() == ["gestalt-memory", importlib.metadata.version("gestalt-memory")]
