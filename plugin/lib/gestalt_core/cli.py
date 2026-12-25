"""The gestalt-memory command: search a folder of Markdown notes from the terminal, or serve it to an agent.

The package carries the search tools unedited under gestalt_core/_tree, in the same places as in the repository, because they find each other
by relative path and eight of them are tied to the published scores by hash. This file sets their environment, then loads them.

Exit codes: 0 for results or success, 1 for no result or a failed check, 2 for a wrong folder, flag or setting, 3 for a missing extra or model.
"""
import argparse
import contextlib
import functools
import hashlib
import importlib
import importlib.metadata
import importlib.util
import io
import json
import os
import shlex
import sqlite3
import sys
from pathlib import Path

from gestalt_core import paths

HERE = Path(__file__).resolve().parent
TREE = HERE / "_tree"
SAMPLE = HERE / "_sample"
EXTRA_INSTALL = "uv tool install 'gestalt-memory[semantic]'"
MODELS = {  # download size and licence, read from each model's page on Hugging Face
    "NovaSearch/stella_en_400M_v5": "1.74 GB, MIT licence",
    "Qwen/Qwen3-Reranker-0.6B": "1.19 GB, Apache-2.0 licence",
}


class Stop(Exception):
    """A message for the user and the exit code that goes with it."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# --- setup -----------------------------------------------------------------------------------------

def _notes(args, required: bool = True) -> Path | None:
    if getattr(args, "sample", False):
        return SAMPLE
    raw = args.notes or os.environ.get("GESTALT_NOTES", "").strip()
    if not raw:
        if required:
            raise Stop(2, "Name your notes folder with --notes FOLDER, or set GESTALT_NOTES.")
        return None
    root = Path(raw).expanduser().absolute()
    if not root.is_dir():
        raise Stop(2, f"There is no folder at {root}")
    return root


def _configure(root: Path, args) -> None:
    """Set the environment the search tools read when they load. Every setdefault below gives way to a variable that the user set."""
    semantic = _semantic(args)
    env = os.environ
    env["GESTALT_DIR"], env["GESTALT_LAYOUT"] = str(root), "folder"
    base = Path(args.index_dir).expanduser().absolute() if args.index_dir else paths.search_dir(root)
    env["GESTALT_SEARCH_DIR"] = str(base / ("vector" if semantic else "keyword"))  # apart, so a keyword refresh never removes the vectors
    env.setdefault("GESTALT_HITS_LOG", "off")
    env.setdefault("GESTALT_HUB_MCP_URL", "")
    env.setdefault("GESTALT_SERVER_USE_DAEMON", "0")
    env.setdefault("GESTALT_NO_VENV_REEXEC", "1")
    env.setdefault("GESTALT_GPU_FORCE", "1")  # never wait for another program to leave the GPU
    if semantic:
        env["GESTALT_SEARCH_MODE"] = "hybrid"
        env.setdefault("GESTALT_LEAF_LOCAL_MODEL", "1")
    else:
        env.setdefault("GESTALT_SEARCH_MODE", "fts")
    if getattr(args, "rerank", False):
        env["GESTALT_RERANK"] = "on"
    else:
        env.setdefault("GESTALT_RERANK", "off")
    if not getattr(args, "download", False):
        env["HF_HUB_OFFLINE"] = env["TRANSFORMERS_OFFLINE"] = "1"


def _semantic(args) -> bool:
    """The reranker reorders the vector results, so --rerank includes --semantic."""
    return bool(getattr(args, "semantic", False) or getattr(args, "rerank", False))


def _load(module: str):
    """One of the modules in the carried tree. The index builder has a hyphen in its name, so it is loaded by path."""
    tools = str(TREE / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    if module != "builder":
        return importlib.import_module(module)
    if "gestalt_index_builder" not in sys.modules:
        spec = importlib.util.spec_from_file_location("gestalt_index_builder", TREE / "tools" / "gestalt-index-builder.py")
        sys.modules["gestalt_index_builder"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["gestalt_index_builder"])
    return sys.modules["gestalt_index_builder"]


def _refresh(force: bool = False, vectors: bool = False, out=None) -> bool:
    """Build the index when the notes changed. True when it was built. The builder's own lines go to `out`, never to standard output."""
    builder = _load("builder")
    with contextlib.redirect_stdout(out or io.StringIO()):
        if not force and not builder.needs_rebuild(expect_vectors=vectors)[0]:
            return False
        builder.build_index(force_fts_only=not vectors)
    return True


# --- the semantic extra ----------------------------------------------------------------------------

def _missing(*modules: str) -> list[str]:
    return [m for m in modules if importlib.util.find_spec(m) is None]


def _require_semantic() -> None:
    if _missing("sentence_transformers", "sqlite_vec"):
        raise Stop(3, f"Search by meaning needs the semantic extra. Install it with: {EXTRA_INSTALL}")


def _models(rerank: bool) -> list[tuple[str, str | None]]:
    """(name, revision) of each model this run loads."""
    config = _load("gestalt_embed_config")
    models = [(config.MODEL_NAME, config.MODEL_REVISION)]
    if rerank:
        rank = _load("gestalt_rank")
        models.append(rank.pinned_model(rank.canonical_alias(rank.rerank_alias())))
    return models


def _downloaded(name: str, revision: str | None) -> bool:
    """True when the Hugging Face cache holds the weights. A snapshot's files are links that appear once their download is complete."""
    hub = os.environ.get("HF_HUB_CACHE") or os.path.join(os.environ.get("HF_HOME") or "~/.cache/huggingface", "hub")
    snapshots = Path(hub).expanduser() / f"models--{name.replace('/', '--')}" / "snapshots"
    return any(p.exists() for kind in ("*.safetensors", "pytorch_model*.bin") for p in snapshots.glob(f"{revision or '*'}/{kind}"))


def _require_models(rerank: bool, how: str) -> None:
    absent = [(n, r) for n, r in _models(rerank) if not _downloaded(n, r)]
    if absent:
        lines = [f"  {name} ({MODELS.get(name, 'see its page on huggingface.co for its size and licence')})" for name, _ in absent]
        raise Stop(3, "\n".join(["This needs a model that is not on this machine:", *lines, how]))


def _require_vectors(args) -> None:
    """A search or a server never builds vectors and never downloads. It says what to run instead."""
    _require_semantic()
    builder = _load("builder")
    flag = "--rerank" if args.rerank else "--semantic"
    folder = shlex.quote(str(builder.GESTALT_DIR))  # the printed command is meant to be pasted
    if not builder.DB_PATH.exists() or builder._vector_leg_missing():
        raise Stop(2, f"There is no vector index for these notes. Build it with: gestalt-memory index --notes {folder} {flag} --download")
    _require_models(args.rerank, f"Fetch it with: gestalt-memory index --notes {folder} {flag} --download")
    changed = _changed_notes(builder)
    if changed:
        print(f"{changed} notes changed since the vector index was built. Refresh it with: gestalt-memory index --notes {folder} --semantic", file=sys.stderr)


def _changed_notes(builder) -> int:
    """How many notes were added, changed or deleted since the index was built."""
    with contextlib.closing(sqlite3.connect(builder.DB_PATH)) as db:
        row = db.execute("SELECT value FROM index_meta WHERE key = 'file_list'").fetchone()
    then, now = json.loads(row[0]) if row else {}, json.loads(builder._file_list(builder.all_source_entries()))
    return sum(then.get(f) != now.get(f) for f in then.keys() | now.keys())


# --- subcommands -----------------------------------------------------------------------------------

def _preview(text: str, width: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width].rsplit(" ", 1)[0] + " ..."


def search(args) -> int:
    query = " ".join(args.query).strip()
    if not query:
        raise Stop(2, "The search is empty.")
    semantic = _semantic(args)
    if semantic:
        _require_semantic()
    _configure(_notes(args), args)
    if semantic:
        _require_vectors(args)
    else:
        _refresh()
    server = _load("gestalt_mcp_server")
    rows = server.gestalt_search(query, args.n, semantic=semantic)
    degraded = next((r["degraded"] for r in rows if "degraded" in r), None)
    if degraded:
        print(f"These results come from keyword search only ({degraded}).", file=sys.stderr)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for i, row in enumerate(rows, 1):
            print(f"{i}. {row['file_path']} > {row['heading']}\n   {_preview(row['content'])}")
        if not rows:
            print(f"No results for: {query}", file=sys.stderr)
    return 0 if rows else 1


def index(args) -> int:
    semantic = _semantic(args)
    if semantic:
        _require_semantic()
    _configure(_notes(args), args)
    if semantic and not args.download:
        _require_models(args.rerank, "Add --download to fetch it.")
    built = _refresh(args.force, vectors=semantic, out=sys.stderr)
    if args.rerank and args.download:
        from huggingface_hub import snapshot_download

        name, revision = _models(True)[1]
        snapshot_download(name, revision=revision)
    builder = _load("builder")
    print(f"{'Built' if built else 'Up to date'}: {len(builder.all_source_entries())} notes\nIndex: {builder.DB_PATH}")
    return 0


def serve(args) -> int:
    semantic = _semantic(args)
    if semantic:
        _require_semantic()
    _configure(_notes(args), args)
    if semantic:
        _require_vectors(args)
    else:
        _refresh()
    impl = _load("gestalt_mcp_server")._impl
    if not semantic:  # each search sees the notes as they are now, as the search subcommand does
        plain = impl.gestalt_search

        @functools.wraps(plain)
        def fresh(*a, **k):
            _refresh()
            return plain(*a, **k)

        impl.gestalt_search = fresh
    impl.build_mcp().run()
    return 0


def hook(args) -> int:
    from gestalt_core import hook as prompt_hook

    _configure(_notes(args), args)
    if not (Path(os.environ["GESTALT_SEARCH_DIR"]) / "gestalt.db").is_file():
        raise Stop(0, "There is no index yet. Build it with: gestalt-memory index")
    text = prompt_hook.answer(sys.stdin.read(), _load("gestalt_mcp_server").gestalt_search_fts, Path(os.environ["GESTALT_DIR"]))
    if text:
        print(text)
    return 0


def _scored_files() -> tuple[int, list[str]]:
    """(how many files the stored scores name, the ones whose bytes differ from the scored ones)."""
    summary = json.loads((TREE / "evals" / "retrieval" / "results" / "summary.json").read_text(encoding="utf-8"))
    stored = summary["environment"]["code_sha256"]
    return len(stored), [rel for rel, sha in stored.items() if hashlib.sha256((TREE / rel).read_bytes()).hexdigest() != sha]


def bench(args) -> int:
    count, changed = _scored_files()
    print(f"{count - len(changed)} of {count} scored files match the hashes stored with the published scores.", flush=True)
    if changed:
        raise Stop(1, "These files differ from the scored ones: " + ", ".join(changed))
    if not args.print and _missing("torch", "ir_datasets", "sentence_transformers", "sqlite_vec"):
        raise Stop(3, "The benchmark needs its own extra. Run: uvx --from 'gestalt-memory[bench]' gestalt-memory bench")
    sys.path.insert(0, str(TREE / "evals" / "retrieval"))
    argv = [flag for flag, on in (("--print", args.print), ("--smoke", args.smoke), ("--fast", args.fast)) if on]
    return importlib.import_module("reproduce").main(argv + (["--out", args.out] if args.out else []))


def doctor(args) -> int:
    root = _notes(args, required=False)
    checks = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    check("python", sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}, 3.11 or newer is needed")
    try:
        sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        check("sqlite", True, f"SQLite {sqlite3.sqlite_version} with full-text search")
    except sqlite3.Error as e:
        check("sqlite", False, f"SQLite {sqlite3.sqlite_version} has no full-text search ({e})")
    if root is None:
        check("notes", True, "no folder named, so the notes and the index were not checked")
    else:
        _configure(root, args)
        builder = _load("builder")
        check("notes", True, f"{len(builder.all_source_entries())} notes in {root}")
        if not builder.DB_PATH.exists():
            state = "not built yet, the first search builds it"
        else:
            state = "the notes changed, the next search refreshes it" if builder.needs_rebuild()[0] else "up to date"
        check("index", True, f"{state} ({builder.DB_PATH})")
    absent = _missing("sentence_transformers", "sqlite_vec")
    loadable = hasattr(sqlite3.Connection, "enable_load_extension")
    if absent:
        check("semantic", True, f"not installed, only --semantic needs it. Install it with: {EXTRA_INSTALL}")
    else:
        check("semantic", loadable, "installed" if loadable else "installed, but this Python cannot load the sqlite-vec extension")
    ok = all(c["ok"] for c in checks)
    if args.json:
        print(json.dumps({"ok": ok, "checks": checks}, indent=2))
    else:
        for c in checks:
            print(f"{c['name']}: {'' if c['ok'] else 'PROBLEM, '}{c['detail']}")
        print("OK" if ok else "There is a problem above.")
    return 0 if ok else 1


# --- entry -----------------------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="gestalt-memory", description="Search a folder of Markdown notes on your own machine.")
    try:
        version = importlib.metadata.version("gestalt-memory")
    except importlib.metadata.PackageNotFoundError:
        version = "(not installed as a package)"
    ap.add_argument("--version", action="version", version=f"gestalt-memory {version}")
    subs = ap.add_subparsers(dest="command", required=True, metavar="command")

    def sub(name: str, run, text: str) -> argparse.ArgumentParser:
        p = subs.add_parser(name, help=text, description=text)
        p.set_defaults(run=run)
        if run is not bench:
            p.add_argument("--notes", metavar="FOLDER", help="your notes folder, subfolders included (default: $GESTALT_NOTES)")
            p.add_argument("--index-dir", metavar="FOLDER", help="where the index goes instead of your cache folder")
        return p

    p = sub("search", search, "Print the sections of your notes that match.")
    p.add_argument("query", nargs="+")
    p.add_argument("-n", type=int, default=5, metavar="N", help="how many sections, up to 100 (default: 5)")
    p.add_argument("--json", action="store_true", help="print the results as JSON")
    p.add_argument("--sample", action="store_true", help="search the five sample notes that come with the package")
    p.add_argument("--semantic", action="store_true", help="search by meaning, with the vector index")
    p.add_argument("--rerank", action="store_true", help="also reorder the results with the reranker model")
    p = sub("index", index, "Build the index and print where it is.")
    p.add_argument("--semantic", action="store_true", help="build the vector index")
    p.add_argument("--rerank", action="store_true", help="build the vector index and check for the reranker model too")
    p.add_argument("--download", action="store_true", help="allow the download of a missing model")
    p.add_argument("--force", action="store_true", help="build again when nothing changed")
    p = sub("serve", serve, "Run the MCP server for an agent, over standard input and output.")
    p.add_argument("--semantic", action="store_true", help="search by meaning, with the vector index")
    p.set_defaults(rerank=False)
    sub("hook", hook, "Read a prompt event and print up to three matching sections for Claude Code.")
    p = sub("bench", bench, "Rerun the published benchmark and compare each score.")
    p.add_argument("--print", action="store_true", help="print the commands and run nothing")
    p.add_argument("--smoke", action="store_true", help="run on 200 documents to see that it works")
    p.add_argument("--fast", action="store_true", help="embed in half precision")
    p.add_argument("--out", metavar="FOLDER", help="where the runs go (default: ./beir-repro)")
    p = sub("doctor", doctor, "Check Python, SQLite, the folder, the index and the extras. Changes nothing.")
    p.add_argument("--json", action="store_true", help="print the checks as JSON")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    in_hook = argv[:1] == ["hook"]
    try:
        args = _parser().parse_args(argv)
        return args.run(args)
    except Stop as e:
        print(f"gestalt-memory: {e}", file=sys.stderr)
        code = e.code
    except (OSError, ValueError, sqlite3.Error) as e:  # a folder that cannot be read or written, or a setting with a bad value
        print(f"gestalt-memory: {type(e).__name__}: {e}", file=sys.stderr)
        code = 2
    except SystemExit as e:
        if not in_hook:
            raise
        code = e.code
    return 0 if in_hook else code  # code 2 from a prompt hook makes Claude Code drop the prompt


if __name__ == "__main__":
    sys.exit(main())
