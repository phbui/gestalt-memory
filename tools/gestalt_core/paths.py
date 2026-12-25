"""The one gestalt-root, workspace and state-directory resolver.

Fallback chain for the root: $GESTALT_DIR (the name tools/gestalt and the hooks already honour), else the checkout that holds this file.
Fallback chain for the workspace: $GESTALT_WORKSPACE (the name hooks/lib.sh and the embed daemon honour), else the parent of the root.
Fallback chain for the state directory: $GESTALT_STATE_DIR, else <workspace>/.claude/gestalt.
The index directory keeps its own knob: $GESTALT_SEARCH_DIR, else <root>/.search.

$GESTALT_LAYOUT says what the root holds. `gestalt`, the default, is the layout above, with the notes in <root>/knowledge.
`folder` makes $GESTALT_DIR a plain folder of Markdown notes that belongs to the user: every .md file below it is a note, a note is named by its path
without .md, and nothing is written into it, so the index goes to the user's cache folder.

Command line: `python3 -m gestalt_core.paths root|workspace|state|knowledge|search|db` prints one path (run with tools/ on PYTHONPATH).
"""
import hashlib
import os
import sys
from pathlib import Path

LAYOUTS = ("gestalt", "folder")


def _env_path(name: str) -> Path | None:
    raw = (os.environ.get(name) or "").strip()
    return Path(raw).expanduser() if raw else None


def folder_layout() -> bool:
    """True when $GESTALT_LAYOUT is `folder`. Unset means `gestalt`, and any other value is an error, so a typo never indexes the wrong files."""
    raw = (os.environ.get("GESTALT_LAYOUT") or "").strip().lower() or "gestalt"
    if raw not in LAYOUTS:
        raise ValueError(f"GESTALT_LAYOUT must be gestalt or folder, got {raw!r}")
    return raw == "folder"


def gestalt_dir(anchor=None) -> Path:
    """The gestalt root. `anchor` is the calling script's __file__: a script under <root>/tools resolves to <root>, so a copy of a tool in a fixture
    or a second checkout finds its own tree. Without an anchor the root is the checkout that holds this package.
    The folder layout has no fallback: a missing notes folder is an error, never the tools' own checkout."""
    env = _env_path("GESTALT_DIR")
    if env is not None and env.is_dir():
        return env
    if folder_layout():
        raise NotADirectoryError(f"GESTALT_LAYOUT=folder needs GESTALT_DIR to name your notes folder, got {str(env or '')!r}")
    return Path(anchor or __file__).resolve().parents[1 if anchor else 2]


def require_gestalt_dir() -> None:
    """End the process when $GESTALT_DIR names a missing folder. gestalt_dir() falls back to the tools' own checkout, which is right for a hook
    and wrong for a build or a server that a user starts: it would index or serve other notes than the ones named."""
    env = _env_path("GESTALT_DIR")
    if env is not None and not env.is_dir():
        sys.exit(f"GESTALT_DIR names a folder that does not exist: {env}")


def workspace_dir(root: Path | None = None) -> Path:
    env = _env_path("GESTALT_WORKSPACE")
    return env if env is not None else (root or gestalt_dir()).parent


def state_dir(root: Path | None = None) -> Path:
    env = _env_path("GESTALT_STATE_DIR")
    return env if env is not None else workspace_dir(root) / ".claude" / "gestalt"


def knowledge_dir(root: Path | None = None) -> Path:
    root = root or gestalt_dir()
    return root if folder_layout() else root / "knowledge"


def tools_dir(root: Path | None = None) -> Path:
    return (root or gestalt_dir()) / "tools"


def search_dir(root: Path | None = None) -> Path:
    env = _env_path("GESTALT_SEARCH_DIR")
    if env is not None:
        return env
    root = root or gestalt_dir()
    if not folder_layout():
        return root / ".search"
    full = root.resolve()
    return _cache_home() / "gestalt-memory" / f"{full.name or 'notes'}-{hashlib.sha256(os.fsencode(full)).hexdigest()[:8]}"


def _cache_home() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches"
    if os.name == "nt":
        return _env_path("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    return _env_path("XDG_CACHE_HOME") or Path.home() / ".cache"


# --- the folder layout -----------------------------------------------------------------------------

def _skipped_dir(name: str) -> bool:
    return name.startswith(".") or name == "node_modules"


def _is_note(root: Path, path: Path) -> bool:
    """True for a file that stays inside `root` and outside the skipped folders once every link is followed."""
    try:
        rel = path.resolve(strict=True).relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):  # a broken link, a link loop, or a target outside the folder
        return False
    return path.is_file() and not any(_skipped_dir(p) for p in rel.parts[:-1])


def folder_notes(root: Path) -> list[Path]:
    """Every .md file below `root`, sorted. Folders that start with a dot, node_modules and links that leave the folder are skipped.
    A linked folder is never walked: a target inside `root` is found under its own name."""
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not _skipped_dir(d)]
        out += [p for p in (Path(base) / f for f in files if f.endswith(".md")) if _is_note(root, p)]
    return sorted(out)


def utf8_name(name: str) -> bool:
    """False for a file name whose bytes are not UTF-8. Python holds such bytes as lone surrogates, which no index, JSON or terminal output accepts."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def note_name(root: Path, path: Path) -> str:
    """`work/plan` for <root>/work/plan.md, so two files called plan.md stay apart."""
    return path.relative_to(root).as_posix().removesuffix(".md")


def note_path(root: Path, name: str) -> Path | None:
    """The file a note name points at, or None when the name is not a plain path below `root`. The file itself may be missing."""
    if not isinstance(name, str) or "\0" in name or not utf8_name(name) or Path(name).is_absolute():
        return None
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(_skipped_dir(p) for p in parts[:-1]):
        return None
    path = root / f"{name}.md"
    return path if _is_note(root, path) or not os.path.lexists(path) else None


def note_text(path: Path) -> tuple[str | None, str | None]:
    """(text, problem) of a note. A file that is not UTF-8 is read with replacement characters and `problem` says so.
    One that also holds NUL bytes is UTF-16, binary or encrypted. Its text is None, because its frontmatter, and so its sensitivity, cannot be read."""
    try:
        return path.read_text(encoding="utf-8"), None
    except UnicodeDecodeError:
        if b"\0" in path.read_bytes():
            return None, "not text in UTF-8 (UTF-16, binary or encrypted)"
        return path.read_text(encoding="utf-8", errors="replace"), "not valid UTF-8, read with replacement characters"


def artifacts_dir(topic: str) -> Path:
    """~/artifacts/<topic>, the place phone and desktop viewers can open (artifact-links rule)."""
    return Path.home() / "artifacts" / topic


def _main(argv: list[str]) -> int:
    from gestalt_core import db

    table = {"root": gestalt_dir, "workspace": workspace_dir, "state": state_dir, "knowledge": knowledge_dir,
             "search": search_dir, "db": lambda: db.resolve_db_path(search_dir() / "gestalt.db")}
    if len(argv) != 1 or argv[0] not in table:
        print("usage: python3 -m gestalt_core.paths root|workspace|state|knowledge|search|db", file=sys.stderr)
        return 2
    print(table[argv[0]]())
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
