"""File helpers."""
import os
import secrets
from pathlib import Path


def atomic_write(path, text: str, encoding: str = "utf-8") -> Path:
    """Write `text` so a reader sees the old file or the new one, never a truncated one.

    The text goes to a temporary file in the same directory, is flushed and fsynced, and then replaces the target with os.replace. An existing
    target keeps its permission bits. A new file gets the umask default. A failed write removes the temporary file and leaves the target alone."""
    target = Path(path)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if target.exists():
            os.chmod(tmp, target.stat().st_mode & 0o7777)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target
