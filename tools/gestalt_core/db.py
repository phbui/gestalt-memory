"""The index database: where it lives and how every tool opens it.

resolve_db_path owns the location rule: gestalt.db under $GESTALT_SEARCH_DIR when that is set, else the default (<root>/.search/gestalt.db).
connect owns the connection setup: a busy timeout so a reader waits for a builder instead of failing, an optional read-only URI, an optional row factory
and an optional sqlite-vec load. The caller passes the sqlite_vec module so a test can pass a stand-in.

WAL is opt-in (wal=True). The index build swaps a finished file onto the live path with os.replace and nodes copy that one file, so a -wal sidecar must not appear next to it by default.

Command line: `python3 -m gestalt_core.db` prints the resolved path, for the bash CLI.
"""
import os
import sqlite3
import sys
from pathlib import Path

from gestalt_core import paths

BUSY_TIMEOUT_S = 30.0


def resolve_db_path(default: Path | None = None) -> Path:
    raw = (os.environ.get("GESTALT_SEARCH_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser() / "gestalt.db"
    return default if default is not None else paths.gestalt_dir() / ".search" / "gestalt.db"


def connect(path, *, readonly: bool = False, wal: bool = False, row_factory=None, vec=None,
            timeout_s: float = BUSY_TIMEOUT_S) -> sqlite3.Connection:
    """Open `path` with the shared settings. `vec` is the sqlite_vec module to load, or None for a connection that needs no vec0 table."""
    if readonly:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=timeout_s)
    else:
        db = sqlite3.connect(str(path), timeout=timeout_s)
    db.execute(f"PRAGMA busy_timeout = {int(timeout_s * 1000)}")
    if wal and not readonly:
        db.execute("PRAGMA journal_mode = WAL")
    if row_factory is not None:
        db.row_factory = row_factory
    if vec is not None:
        db.enable_load_extension(True)
        vec.load(db)
    return db


if __name__ == "__main__":
    sys.stdout.write(f"{resolve_db_path()}\n")
