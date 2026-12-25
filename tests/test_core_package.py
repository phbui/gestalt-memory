"""gestalt_core: paths, env, db, embed, fsutil, proc. Stdlib only, no model, no network."""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"

if not (REPO / "tools" / ("publish-" + "public.py")).exists():
    pytest.skip("the exporter is not part of the public tree", allow_module_level=True)
sys.path.insert(0, str(TOOLS))
from gestalt_core import db, embed, env, fsutil, markdown, paths, proc  # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("GESTALT_DIR", "GESTALT_WORKSPACE", "GESTALT_STATE_DIR", "GESTALT_SEARCH_DIR"):
        monkeypatch.delenv(k, raising=False)


# --- paths -------------------------------------------------------------------------------------

def test_root_falls_back_to_the_checkout_that_holds_the_package():
    assert paths.gestalt_dir() == REPO


def test_root_follows_the_calling_script_when_given_an_anchor(tmp_path):
    (tmp_path / "tools").mkdir()
    assert paths.gestalt_dir(tmp_path / "tools" / "x.py") == tmp_path.resolve()


def test_gestalt_dir_env_wins_when_it_is_a_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("GESTALT_DIR", str(tmp_path))
    assert paths.gestalt_dir() == tmp_path
    monkeypatch.setenv("GESTALT_DIR", str(tmp_path / "missing"))
    assert paths.gestalt_dir() == REPO


def test_workspace_state_and_search_chain(tmp_path, monkeypatch):
    root = tmp_path / "ws" / "gestalt"
    assert paths.workspace_dir(root) == tmp_path / "ws"
    assert paths.state_dir(root) == tmp_path / "ws" / ".claude" / "gestalt"
    assert paths.search_dir(root) == root / ".search"
    monkeypatch.setenv("GESTALT_WORKSPACE", str(tmp_path / "other"))
    monkeypatch.setenv("GESTALT_SEARCH_DIR", str(tmp_path / "side"))
    assert paths.state_dir(root) == tmp_path / "other" / ".claude" / "gestalt"
    assert paths.search_dir(root) == tmp_path / "side"
    monkeypatch.setenv("GESTALT_STATE_DIR", str(tmp_path / "state"))
    assert paths.state_dir(root) == tmp_path / "state"


def test_paths_cli_prints_one_path(tmp_path):
    r = subprocess.run([sys.executable, "-m", "gestalt_core.paths", "knowledge"], cwd=TOOLS, capture_output=True, text=True,
                       env={**os.environ, "GESTALT_DIR": str(tmp_path)})
    assert r.stdout.strip() == str(tmp_path / "knowledge")
    bad = subprocess.run([sys.executable, "-m", "gestalt_core.paths", "nope"], cwd=TOOLS, capture_output=True, text=True)
    assert bad.returncode == 2


def test_no_tool_hardcodes_the_home_directory():
    """AUD-4 finding 19. The exporter names /home/user in its rewrite rules on purpose, and the embed config only in a comment."""
    offenders = []
    for f in [*TOOLS.glob("*.py"), TOOLS / "gestalt", *(TOOLS / "gestalt_core").glob("*.py")]:
        if f.name in ("publish-" + "public.py", "gestalt_embed_config.py"):
            continue
        if "/home/user" in f.read_text(encoding="utf-8"):
            offenders.append(f.name)
    assert offenders == []


# --- env ---------------------------------------------------------------------------------------

def test_env_parse_handles_export_quotes_and_comments():
    text = "# c\nA=1\nexport B='two words'\nC=\"x\"\nbad line\n=nokey\nD=\n"
    assert env.parse(text) == {"A": "1", "B": "two words", "C": "x", "D": ""}


def test_env_load_never_overrides_and_reports_what_it_set(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("CORE_T_NEW=fresh\nCORE_T_OLD=file\n")
    monkeypatch.setenv("CORE_T_OLD", "shell")
    monkeypatch.delenv("CORE_T_NEW", raising=False)
    assert env.load(tmp_path) == {"CORE_T_NEW": "fresh"}
    assert os.environ["CORE_T_NEW"] == "fresh" and os.environ["CORE_T_OLD"] == "shell"
    monkeypatch.delenv("CORE_T_NEW")


def test_env_load_without_a_file_sets_nothing(tmp_path):
    assert env.load(tmp_path) == {}


# --- db ----------------------------------------------------------------------------------------

def test_resolve_db_path_rule(tmp_path, monkeypatch):
    default = tmp_path / ".search" / "gestalt.db"
    assert db.resolve_db_path(default) == default
    assert db.resolve_db_path() == REPO / ".search" / "gestalt.db"
    monkeypatch.setenv("GESTALT_SEARCH_DIR", str(tmp_path / "side"))
    assert db.resolve_db_path(default) == tmp_path / "side" / "gestalt.db"


def test_connect_sets_busy_timeout_and_row_factory(tmp_path):
    con = db.connect(tmp_path / "a.db", row_factory=sqlite3.Row)
    assert con.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    con.execute("CREATE TABLE t(x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    assert con.execute("SELECT x FROM t").fetchone()["x"] == 1
    con.close()


def test_connect_readonly_refuses_writes_and_wal_is_opt_in(tmp_path):
    path = tmp_path / "a.db"
    rw = db.connect(path)
    assert rw.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
    rw.execute("CREATE TABLE t(x)")
    rw.commit()
    rw.close()
    ro = db.connect(path, readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO t VALUES (1)")
    ro.close()
    wal = db.connect(tmp_path / "w.db", wal=True)
    assert wal.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    wal.close()


def test_connect_loads_the_vec_module_it_is_given(tmp_path):
    seen = []
    vec = types.SimpleNamespace(load=lambda con: seen.append(con))

    class Con:
        def __init__(self):
            self.ext = None

        def execute(self, *_):
            return self

        def enable_load_extension(self, on):
            self.ext = on

    real = sqlite3.connect
    sqlite3.connect = lambda *a, **k: Con()
    try:
        con = db.connect(tmp_path / "v.db", vec=vec)
    finally:
        sqlite3.connect = real
    assert con.ext is True and seen == [con]


def test_db_cli_prints_the_resolved_path(tmp_path):
    r = subprocess.run([sys.executable, "-m", "gestalt_core.db"], cwd=TOOLS, capture_output=True, text=True,
                       env={**os.environ, "GESTALT_SEARCH_DIR": str(tmp_path)})
    assert r.stdout.strip() == str(tmp_path / "gestalt.db")


def test_bash_cli_asks_the_package_for_the_index_path(tmp_path):
    """tools/gestalt must call gestalt_core.db instead of hardcoding .search/gestalt.db (AUD-4 finding 4)."""
    text = (TOOLS / "gestalt").read_text()
    assert '$GESTALT_DIR/.search/gestalt.db"\n    local python' not in text and "gestalt_core.db" in text
    side = tmp_path / "side"
    side.mkdir()
    r = subprocess.run(["bash", "-c", f'. <(sed -n "/^resolve_db_path()/,/^}}/p" {TOOLS / "gestalt"}); resolve_db_path'],
                       capture_output=True, text=True, env={**os.environ, "GESTALT_DIR": str(REPO), "GESTALT_SEARCH_DIR": str(side)})
    assert r.stdout.strip() == str(side / "gestalt.db"), r.stderr


# --- embed -------------------------------------------------------------------------------------

class Cfg:
    MODEL_NAME = "org/model"
    MODEL_REVISION = "abc123"
    TRUST_REMOTE_CODE = True
    MODEL_KWARGS = {"torch_dtype": "bfloat16"}
    TOKENIZER_KWARGS = {}
    CONFIG_KWARGS = {"unpad_inputs": False}


def test_init_kwargs_passes_only_what_is_set():
    kw = embed.init_kwargs(Cfg, None)
    assert kw == {"revision": "abc123", "trust_remote_code": True, "model_kwargs": {"torch_dtype": "bfloat16"}, "config_kwargs": {"unpad_inputs": False}}
    assert embed.init_kwargs(Cfg, "cpu")["device"] == "cpu"
    bare = types.SimpleNamespace(MODEL_NAME="m", MODEL_REVISION="r")
    assert embed.init_kwargs(bare) == {"revision": "r", "trust_remote_code": True}


def test_load_model_runs_the_hooks_around_the_constructor():
    calls = []

    class Model:
        def __init__(self, name, **kw):
            calls.append(("init", name, kw))

    class Hooked(Cfg):
        @staticmethod
        def before_load():
            calls.append("before")

        @staticmethod
        def after_load(model):
            calls.append("after")

    m = embed.load_model(Hooked, "cuda", sentence_transformer=Model)
    assert isinstance(m, Model)
    assert calls[0] == "before" and calls[1][0] == "init" and calls[1][1] == "org/model" and calls[1][2]["device"] == "cuda" and calls[2] == "after"


def test_importing_the_package_loads_no_model_library():
    code = ("import sys\nsys.path.insert(0, %r)\n"
            "from gestalt_core import db, embed, env, fsutil, markdown, paths, proc\n"
            "bad = [m for m in ('torch', 'sentence_transformers', 'transformers') if m in sys.modules]\n"
            "assert not bad, bad\nprint('CLEAN')\n" % str(TOOLS))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert "CLEAN" in r.stdout, r.stderr


def test_all_three_loaders_call_the_one_function():
    for name in ("embedding-shim.py", "gestalt-mcp-server.py", "gestalt-index-builder.py"):
        text = (TOOLS / name).read_text()
        assert "load_model(" in text and not re.search(r"=\s*SentenceTransformer\(", text), name


# --- fsutil ------------------------------------------------------------------------------------

def test_atomic_write_replaces_and_keeps_mode(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("old")
    f.chmod(0o640)
    fsutil.atomic_write(f, "new é\n")
    assert f.read_text(encoding="utf-8") == "new é\n" and (f.stat().st_mode & 0o777) == 0o640
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]


def test_atomic_write_creates_a_new_file_with_the_umask_default(tmp_path):
    old = os.umask(0o022)
    try:
        fsutil.atomic_write(tmp_path / "n.txt", "x")
    finally:
        os.umask(old)
    assert ((tmp_path / "n.txt").stat().st_mode & 0o777) == 0o644


def test_a_failed_atomic_write_leaves_the_target_and_no_temp_file(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("keep")
    with pytest.raises(TypeError):
        fsutil.atomic_write(f, 123)  # type: ignore[arg-type]
    assert f.read_text() == "keep" and [p.name for p in tmp_path.iterdir()] == ["a.txt"]


def test_the_four_audited_sites_use_atomic_write():
    for name, needle in (("gestalt-index-builder.py", "atomic_write(STAMP_PATH"), ("sync-cursor-tree.py", "atomic_write(dst"),
                         ("capture-skill-run.py", "atomic_write(target"), ("enable-phase2.py", "atomic_write(compose_file")):
        assert needle in (TOOLS / name).read_text(), name


# --- proc --------------------------------------------------------------------------------------

def test_run_captures_output_and_exit_code():
    r = proc.run([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"], timeout=10)
    assert (r.returncode, r.stdout.strip(), r.stderr.strip(), r.ok, r.timed_out) == (3, "out", "err", False, False)


def test_run_rejects_a_shell_string_and_a_missing_timeout():
    with pytest.raises(TypeError):
        proc.run("echo hi", timeout=1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        proc.run(["true"])  # type: ignore[call-arg]


def test_a_timeout_kills_the_child_and_its_children(tmp_path):
    marker = tmp_path / "grandchild-alive"
    script = f"sleep 300 & echo $! > {marker}.tmp; mv {marker}.tmp {marker}; wait"
    r = proc.run(["sh", "-c", script], timeout=3)
    assert r.timed_out and r.returncode is None and not r.ok
    from settle import gone
    gone(int(marker.read_text()), "the grandchild that must not survive the timeout")


HOLDER_S = 120  # how long the stub's grandchild holds the pipes: `released` exists only when a read waited that long


def _holder(pids, released) -> str:
    """Shell text: a grandchild in its own session, so the group kill misses it. It puts its pid in the folder pids and keeps stdout open."""
    pids.mkdir()
    return f"F={pids}/$$; export F; setsid sh -c 'echo $$ > $F; sleep {HOLDER_S}; : > {released}' & while [ ! -s $F ]; do sleep 0.05; done; exec sleep {HOLDER_S}"


def _end_holders(pids) -> int:
    held = [f.read_text().strip() for f in pids.iterdir()]
    for p in held:
        try:
            os.killpg(int(p), 9)
        except ProcessLookupError:
            pass
    return len(held)


def test_a_setsid_grandchild_that_holds_the_pipes_cannot_outlast_the_timeout(tmp_path):
    """It survives the group kill and keeps stdout open. run() waited for it to exit, whatever the timeout said."""
    pids, released = tmp_path / "pids", tmp_path / "released"
    try:
        r = proc.run(["sh", "-c", "echo before; " + _holder(pids, released)], timeout=10)
        waited = released.exists()
    finally:
        held = _end_holders(pids)
    assert held == 1 and not waited, "run() returned only after the grandchild let go of the pipes"
    assert r.timed_out and r.returncode is None and r.stdout == "before\n"


@__import__("pytest").mark.skip(reason="needs a file that the public tree does not hold")
def test_the_two_other_pipe_readers_have_the_same_limit(tmp_path, monkeypatch):
    """fleet_lib.bus_session_rows and the artifact ship() read a child's pipes themselves."""
    monkeypatch.syspath_prepend(str(TOOLS / "fleet" / "lib"))
    import fleet_lib
    from artifacts import transport
    pids, released = tmp_path / "pids", tmp_path / "released"
    stub = tmp_path / "bin" / "ssh"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\n" + _holder(pids, released) + "\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("FLEET_MQTT_SUB", str(stub))
    try:
        rows = fleet_lib.bus_session_rows(["hub"], budget_s=5, cfg_hosts={"hub": {}})
        waited = [released.exists()]
        rc, _, err = transport.ship({}, "hub", ["x"], [], timeout=5)
        waited.append(released.exists())
    finally:
        held = _end_holders(pids)
    assert held == 2 and waited == [False, False], "a read returned only after the grandchild let go of the pipes"
    assert rows == {"hub": (None, None)} and (rc, err) == (124, "timed out")


def test_check_raises_and_a_missing_program_is_127():
    with pytest.raises(subprocess.CalledProcessError):
        proc.run(["false"], timeout=5, check=True)
    with pytest.raises(subprocess.TimeoutExpired):
        proc.run(["sleep", "5"], timeout=0.2, check=True)
    assert proc.run(["no-such-program-xyz"], timeout=5).returncode == 127


def test_git_helper(tmp_path):
    assert proc.git("init", "-q", cwd=tmp_path).ok
    assert proc.git("rev-parse", "--git-dir", cwd=tmp_path).stdout.strip() == ".git"


# --- markdown ----------------------------------------------------------------------------------

def test_split_frontmatter_and_fields():
    text = "---\ntitle: 'Quoted: yes'\ntags: [a, b]\nsummary: >\n  folded\nsensitivity: Restricted\n---\n# Body\n"
    front, body = markdown.split_frontmatter(text)
    assert body == "\n# Body\n"
    f = markdown.frontmatter_fields(front)
    assert f["title"] == "Quoted: yes" and f["summary"] == "" and f["tags"] == "[a, b]"
    assert markdown.frontmatter_value(text, "sensitivity").lower() == "restricted"
    assert markdown.frontmatter_value(text, "absent", "dflt") == "dflt"
    assert markdown.split_frontmatter("no front") == ("", "no front")
    assert markdown.split_frontmatter("---\nunclosed: 1\n") == ("", "---\nunclosed: 1\n")


def test_a_nested_key_is_not_a_field():
    assert markdown.frontmatter_fields("meta:\n  title: nested\ntitle: flat") == {"meta": "", "title": "flat"}


def test_wikilink_helpers():
    t = "[[a]] [[b#^x|alias]] [[a]] [[]] [[two words]]"
    assert markdown.wikilinks(t) == [("a", "", ""), ("b", "^x", "alias"), ("a", "", "")]
    assert markdown.wikilink_slugs(t) == ["a", "b"]
    assert markdown.strip_wikilinks("x [[a|b]] y [[]]") == "x  y [[]]"
